"""QQ Markdown delivery, local image material upload and durable part receipts."""
import asyncio
import base64
import hashlib
import json
import os
import sqlite3
import struct
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit
from qqbot_agent_sdk import MediaUploader, MEDIA_TYPE_FILE, MEDIA_TYPE_IMAGE, MEDIA_TYPE_VIDEO, MEDIA_TYPE_VOICE

from formatting import friendly_text, keyboard, normalize, prose, public_link, reject_inline_media, segments, split_blocks, twitter_card, subscription_card

NATIVE_MEDIA = {"video": (MEDIA_TYPE_VIDEO, "video.mp4"),
                "record": (MEDIA_TYPE_VOICE, "voice.silk"),
                "file": (MEDIA_TYPE_FILE, "attachment.bin")}
MAX_MEDIA_BYTES = 20 * 1024 * 1024
MAX_PARTS = 8


def local_media_roots():
    root = Path(os.environ.get('DIFFBOT_ROOT', '/opt/diffbot')).resolve()
    data = Path(os.environ.get('DIFFBOT_DATA_DIR', str(root / 'data'))).resolve()
    legacy = Path(os.environ.get('QQ_DDBOT_ROOT', '/opt/ddbot-wsa')).resolve()
    return (data / 'visual', data / 'repost', root / 'qq_official', legacy)


def image_dimensions(path):
    with path.open('rb') as source:
        header = source.read(24)
        if header.startswith(b'\x89PNG\r\n\x1a\n') and len(header)==24:
            return struct.unpack('>II',header[16:24])
        if header[:6] in (b'GIF87a',b'GIF89a'):
            return struct.unpack('<HH',header[6:10])
        if header[:2] == b'\xff\xd8':
            source.seek(2)
            while source.tell() < 1024*1024:
                marker = source.read(1)
                if marker != b'\xff':
                    break
                marker = source.read(1)
                while marker == b'\xff':
                    marker = source.read(1)
                if not marker or marker in (b'\xd9',b'\xda'):
                    break
                length = source.read(2)
                if len(length)!=2:
                    break
                size = int.from_bytes(length,'big')
                if size<2:
                    break
                if marker[0] in (0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf):
                    frame = source.read(5)
                    if len(frame)==5:
                        height,width = struct.unpack('>HH',frame[1:5])
                        return width,height
                    break
                source.seek(size-2,1)
    return None


class APIRejection(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(f"QQ API rejected request: HTTP {status}, code {code}")


async def safe_response(response):
    if response.status_code >= 400:
        await response.aread()
        try:
            code = response.json().get("code")
        except ValueError:
            code = None
        raise APIRejection(response.status_code, code)


class Delivery:
    def __init__(self, api, http, directory, bindings):
        self.api, self.http = api, http
        self.directory = Path(directory)
        self.bindings = bindings
        self.db = sqlite3.connect(self.directory / "delivery.db")
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS parts(job TEXT, part INTEGER, state TEXT, receipt TEXT, day TEXT, gid TEXT, PRIMARY KEY(job,part));
            CREATE TABLE IF NOT EXISTS images(hash TEXT PRIMARY KEY, image_id TEXT, reference TEXT, used_at REAL);
        """)
        self.lock = asyncio.Lock()
        self.last_send = 0

    def close(self):
        self.db.close()

    async def native_media(self, kind, source, gid):
        media_type, name = NATIVE_MEDIA[kind]
        uploader = MediaUploader(self.api, self.http)
        group = self.bindings[gid]['group_openid']
        if source.startswith('base64://'):
            if len(source) > 9 + 4 * ((MAX_MEDIA_BYTES + 2) // 3):
                raise ValueError('Encoded media exceeds the delivery size limit')
            blob = base64.b64decode(source[9:], validate=True)
            if not blob or len(blob) > MAX_MEDIA_BYTES:
                raise ValueError('Invalid media size')
            with tempfile.TemporaryDirectory(prefix='qq-media-') as staging:
                path = Path(staging) / name
                await asyncio.to_thread(path.write_bytes, blob)
                info = await uploader.upload('group', group, str(path), media_type)
        elif public_link(source):
            info = await uploader.upload('group', group, source, media_type)
        else:
            parsed = urlsplit(source)
            path = Path(unquote(parsed.path) if parsed.scheme == 'file' and not parsed.netloc else source).resolve()
            roots = local_media_roots()
            if (parsed.scheme not in ('', 'file') or parsed.netloc or
                    not any(path.is_relative_to(root) for root in roots) or
                    not path.is_file() or not 0 < path.stat().st_size <= MAX_MEDIA_BYTES):
                raise ValueError('Invalid or unapproved local media file')
            info = await uploader.upload('group', group, str(path), media_type)
        if not isinstance(info, str) or not info:
            raise RuntimeError('Media upload returned no file_info')
        return info

    async def native_image(self, source, gid):
        if not public_link(source):
            parsed = urlsplit(source)
            path = Path(unquote(parsed.path) if parsed.scheme == 'file' else source).resolve()
            roots = local_media_roots()
            if not any(path.is_relative_to(root) for root in roots):
                raise ValueError('Image path is outside allowed directories')
            if not path.is_file() or path.stat().st_size > 10*1024*1024:
                raise ValueError('Image is missing or exceeds size limit')
            source = str(path)
            # The API's file_data limit applies to the direct request. Leave room
            # for Base64's expansion and JSON overhead below the documented 5M.
            if path.stat().st_size < 3_500_000:
                blob = await asyncio.to_thread(path.read_bytes)
                if len(blob) < 3_500_000:
                    result = await self.api.request('POST','/v2/groups/'+self.bindings[gid]['group_openid']+'/files',{
                        'file_type':MEDIA_TYPE_IMAGE,'file_name':path.name,
                        'file_data':base64.b64encode(blob).decode('ascii'),'srv_send_msg':False})
                    info = result.get('file_info')
                    if not isinstance(info,str) or not info:
                        raise RuntimeError('Base64 image upload returned no file_info')
                    return info
        info = await MediaUploader(self.api,self.http).upload('group',self.bindings[gid]['group_openid'],source,MEDIA_TYPE_IMAGE)
        if not info:
            raise RuntimeError('Image upload returned no file_info')
        return info

    async def image(self, source):
        if public_link(source):
            # QQ downloads and transcodes public image URLs itself.
            return source
        if source.startswith("base64://"):
            if len(source) > 14_000_000:
                raise ValueError("Image exceeds QQ material size limit")
            blob = base64.b64decode(source[9:], validate=True)
        else:
            parsed = urlsplit(source)
            value = unquote(parsed.path) if parsed.scheme == "file" else source
            path = Path(value).resolve()
            roots = local_media_roots()
            if not any(path.is_relative_to(root) for root in roots):
                raise ValueError("DDBOT local image path is outside allowed directories")
            if path.stat().st_size > 10 * 1024 * 1024:
                raise ValueError("Image exceeds QQ material size limit")
            blob = path.read_bytes()
        if len(blob) > 10 * 1024 * 1024:
            raise ValueError("Image exceeds QQ material size limit")
        if blob.startswith(b"\x89PNG\r\n\x1a\n"):
            extension, mime = "png", "image/png"
        elif blob.startswith(b"\xff\xd8\xff"):
            extension, mime = "jpg", "image/jpeg"
        elif blob[:6] in (b"GIF87a", b"GIF89a"):
            extension, mime = "gif", "image/gif"
        elif blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
            extension, mime = "webp", "image/webp"
        else:
            raise ValueError("Unsupported image format")
        digest = hashlib.sha256(blob).hexdigest()
        row = self.db.execute("SELECT reference FROM images WHERE hash=? AND used_at>?",(digest,time.time()-85*86400)).fetchone()
        if row:
            return row[0]
        if self.db.execute("SELECT COUNT(*) FROM images").fetchone()[0] >= 80:
            # Delete only a material created and recorded by this bridge.
            # QQ has already copied images in previously sent messages.
            oldest = self.db.execute("SELECT hash,image_id FROM images ORDER BY used_at LIMIT 1").fetchone()
            await self.api.request("DELETE", "/v2/media-images/"+oldest[1]+"/delete")
            self.db.execute("DELETE FROM images WHERE hash=?",(oldest[0],));self.db.commit()
        md5 = hashlib.md5(blob).hexdigest()
        prepared = await self.api.request("POST", "/v2/media-images/prepare", {
            "file_name":digest+"."+extension, "file_size":len(blob),
            "content_type":mime, "md5":md5, "sha1":hashlib.sha1(blob).hexdigest(),
        })
        target = prepared["presigned_url"]
        if urlsplit(target).scheme != "https":
            raise ValueError("Official material service returned a non-HTTPS upload URL")
        uploaded = await self.http.put(target, content=blob, headers={"Content-Type":mime})
        uploaded.raise_for_status()
        complete = await self.api.request("POST", "/v2/media-images/complete", {"upload_id":prepared["upload_id"], "md5":md5})
        reference = complete.get("url", "")
        if not reference.startswith("qqbot-media://"):
            raise ValueError("Official material service returned no Markdown reference")
        self.db.execute("INSERT OR REPLACE INTO images VALUES(?,?,?,?)",(digest,complete["image_id"],reference,time.time()))
        self.db.commit()
        return reference

    async def deliver(self, job, gid, message=None, markdown=None, reply_to=None):
        if gid not in self.bindings:
            raise ValueError("Group is not in verified official bindings")
        async with self.lock:
            completed = self.db.execute(
                "SELECT part,receipt,state FROM parts WHERE job=? ORDER BY part", (job,)
            ).fetchall()
            if completed:
                if completed[-1][0] == len(completed) - 1 and all(
                        state == 'sent' for _, _, state in completed):
                    return [receipt for _, receipt, _ in completed]
                raise RuntimeError("Prior send outcome requires operator review")
            blocks = []
            used_references = set()
            text = ""
            media = []
            profile = next((s.get("data",{}) for s in message if s.get("type")=="wiki_presentation"),None) if isinstance(message,list) else None
            if reply_to is None and isinstance(profile,dict):
                reply_to = profile.get('reply_to')
            is_reply = markdown is None and any(s.get('type')=='reply' for s in segments(message))
            normalized = normalize(message) if markdown is None else []
            if markdown is not None:
                reject_inline_media(markdown)
            for kind, value in normalized:
                if kind in ('text', 'markdown'):
                    reject_inline_media(value)
            if sum(kind in NATIVE_MEDIA for kind, _ in normalized) > MAX_PARTS:
                raise ValueError('Too many QQ media attachments')
            plain_text = ''.join(value for kind,value in normalized if kind=='text')
            tweet = twitter_card(plain_text) or subscription_card(plain_text)
            if tweet:
                markdown_text,profile = tweet
                normalized = [('markdown',markdown_text)] + [(kind,value) for kind,value in normalized if kind!='text']
            if markdown is not None:
                blocks = [markdown]
                text = markdown
            else:
                for kind, value in normalized:
                    if kind == "image":
                        wiki_card = profile is not None and any(
                            public_link(profile.get(key, '')) for key in ('diff_url', 'page_url', 'recent_url'))
                        if public_link(value) or wiki_card:
                            ref = await self.image(value)
                            used_references.add(ref)
                            dimensions = ''
                            if wiki_card and not public_link(value) and not value.startswith('base64://'):
                                parsed = urlsplit(value)
                                path = Path(unquote(parsed.path) if parsed.scheme == 'file' else value).resolve()
                                size = image_dimensions(path)
                                if size and all(size):
                                    dimensions = f' #{size[0]}px #{size[1]}px'
                            blocks.append("![图片" + dimensions + "](" + ref.replace(")", "%29") + ")")
                        else:
                            media.append(("image", value))
                    elif kind in NATIVE_MEDIA:
                        media.append((kind, value))
                    elif kind == "markdown":
                        text += value
                        blocks.append(value)
                    else:
                        value = friendly_text(value)
                        text += value
                        if value.strip():
                            lines = value.strip().splitlines()
                            if profile is None and not is_reply and not blocks and len(lines[0]) <= 100:
                                blocks.append("## " + prose(lines[0]))
                                lines = lines[1:]
                            if lines:
                                blocks.append(prose("\n".join(lines)))
            buttons = keyboard(text,profile,reply=is_reply)
            if not blocks and buttons and any(kind == 'image' for kind, _ in media):
                blocks.append('查看详情')
            chunks = split_blocks(blocks)
            if len(chunks) + len(media) > MAX_PARTS:
                raise ValueError('Too many QQ message parts')
            image_media = [(kind, source) for kind, source in media if kind == 'image']
            other_media = [(kind, source) for kind, source in media if kind != 'image']
            pieces = []
            for kind, source in image_media:
                info = await self.native_image(source, gid)
                pieces.append({'msg_type':7, 'media':{'file_info':info}})
            pieces.extend({"msg_type":2,"markdown":{"content":chunk}} for chunk in chunks)
            if profile is not None and used_references:
                for part in pieces:
                    if 'markdown' in part:
                        part['markdown']['force_verify_image_resource'] = True
            if chunks and buttons:
                pieces[-1]['keyboard'] = buttons
            for kind, source in other_media:
                info = await self.native_media(kind, source, gid)
                pieces.append({'msg_type':7, 'media':{'file_info':info}})
            if not pieces:
                raise ValueError("No supported notification content")
            receipts = []
            for index, part in enumerate(pieces):
                previous = self.db.execute("SELECT state,receipt FROM parts WHERE job=? AND part=?",(job,index)).fetchone()
                if previous:
                    if previous[0] == "sent":
                        receipts.append(previous[1]);continue
                    raise RuntimeError("Prior send outcome requires operator review")
                day = time.strftime("%Y-%m-%d",time.gmtime(time.time()+8*3600))
                count = self.db.execute("SELECT COUNT(*) FROM parts WHERE gid=? AND day=?",(gid,day)).fetchone()[0]
                if count >= 950:
                    raise ValueError("Official daily group delivery budget exhausted")
                await asyncio.sleep(max(0,4-(time.monotonic()-self.last_send)))
                payload = {**part, "msg_seq":self.api.next_msg_seq()}
                if reply_to:
                    payload["msg_id"] = reply_to
                self.db.execute("INSERT INTO parts VALUES(?,?,?,?,?,?)",(job,index,"sending","",day,gid));self.db.commit()
                try:
                    result = await self.api.request("POST", "/v2/groups/"+self.bindings[gid]["group_openid"]+"/messages",payload)
                    receipt = str(result.get("id", ""))
                    if not receipt:
                        raise RuntimeError("Official QQ returned no message receipt")
                except APIRejection as error:
                    state = "rejected" if 400 <= error.status < 500 and error.status != 408 else "uncertain"
                    self.db.execute("UPDATE parts SET state=?,receipt=? WHERE job=? AND part=?",(state,str(error.code),job,index));self.db.commit();raise
                finally:
                    self.last_send = time.monotonic()
                self.db.execute("UPDATE parts SET state='sent',receipt=? WHERE job=? AND part=?",(receipt,job,index));self.db.commit()
                receipts.append(receipt)
            # Refresh asset sliding validity only after successful sends.
            for reference in used_references:
                self.db.execute("UPDATE images SET used_at=? WHERE reference=?",(time.time(),reference))
            self.db.commit()
            return receipts
