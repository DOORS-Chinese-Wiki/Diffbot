"""Translate OneBot segments to QQ Markdown without discarding message text."""
import html
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

URL = re.compile(r"https?://[^\s<>]+")
CQ = re.compile(r"\[CQ:([^,\]]+)((?:,[^\]]*)?)\]")
INLINE_MEDIA = re.compile(r"base64://|data:[^\s,]{0,128};base64,|[A-Za-z0-9+/_-]{2048,}={0,2}", re.I)


def reject_inline_media(text):
    if INLINE_MEDIA.search(text):
        raise ValueError("Inline media is not allowed in QQ message text")


def public_link(value):
    parsed = urlsplit(str(value))
    return parsed.scheme in ("http", "https") and bool(parsed.hostname) and not parsed.username


def segments(message):
    if isinstance(message, list):
        return message
    if not isinstance(message, str):
        raise ValueError("Unsupported OneBot message payload")
    output, start = [], 0
    for match in CQ.finditer(message):
        if match.start() > start:
            output.append({"type": "text", "data": {"text": html.unescape(message[start:match.start()])}})
        data = dict(part.split("=", 1) for part in match[2].lstrip(",").split(",") if "=" in part)
        output.append({"type": match[1], "data": {k:html.unescape(v) for k,v in data.items()}})
        start = match.end()
    if start < len(message):
        output.append({"type": "text", "data": {"text": html.unescape(message[start:])}})
    return output


def normalize(message):
    output = []
    for segment in segments(message):
        kind = str(segment.get("type", ""))
        if kind == "wiki_presentation":
            continue
        data = {str(k).lower():v for k,v in (segment.get("data") or {}).items()}
        if kind == "text":
            output.append(("text", str(data.get("text", data.get("content", "")))))
        elif kind == "image":
            source = data.get("url") or data.get("file")
            if not source:
                raise ValueError("OneBot image has no source")
            output.append(("image", str(source)))
        elif kind == "markdown":
            content = data.get("content",data.get("data", ""))
            if isinstance(content,dict):
                content = content.get("content","")
            if not isinstance(content,str) or not content:
                raise ValueError("Native Markdown has no content")
            output.append(("markdown",content))
        elif kind == "node":
            output.extend(normalize(data.get("content", [])))
        elif kind == "at":
            who = str(data.get("qq", data.get("target", "")))
            output.append(("text", "@全体成员" if who in ("0", "all") else "@" + who))
        elif kind == "reply":
            # A OneBot message ID is not a QQ official reply reference.
            # Keep the reply body without inventing visible quote text.
            continue
        elif kind == "face":
            output.append(("text", "[表情 " + str(data.get("id", "")) + "]"))
        elif kind in ("json", "xml"):
            output.append(("text", str(data.get("data", data.get("content", "[分享卡片]")))))
        elif kind in ("video", "record", "file"):
            source = data.get("url") or data.get("file")
            if not isinstance(source, str) or not source:
                raise ValueError("OneBot media has no source")
            output.append((kind, source))
        else:
            # Fail explicitly instead of publishing an incomplete notification.
            raise ValueError("Unsupported OneBot segment: " + kind)
    return output


def escape_text(text):
    return re.sub(r"([\\`*_{}\[\]<>#|~])", r"\\\1", text)


def prose(text):
    """Format plain DDBOT text; native Markdown is handled separately."""
    lines = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.startswith(("- ", "* ", "• ")):
            lines.append("- " + escape_text(line[2:]))
        else:
            lines.append(escape_text(line))
    return "\n".join(lines)


def friendly_text(text):
    known = {
        'watch失败 - Twitter API 未配置有效 Cookie': '暂时无法添加 X（Twitter）订阅，请管理员检查登录状态。',
        'watch失败 - 已经watch过了': '这个账号已经订阅过了。',
        'unwatch失败 - 未找到该用户': '没有找到这个账号的订阅。',
    }
    return known.get(text.strip(), text)


def twitter_card(text):
    """Recognize the existing repost envelope without rewriting the tweet itself."""
    header = re.match(r'^\s*[🔁🔄]\s*\[Twitter\]\s*@([A-Za-z0-9_]{1,15})\s*\n', text)
    if not header:
        return None
    link = re.search(r'(?:^|\n)\s*🔗\s*(https://(?:x\.com|twitter\.com)/[A-Za-z0-9_]+/status/\d+)\s*$', text)
    stamp = re.search(r'^\s*🕐\s*时间:\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC\s*$', text, re.M)
    # Some deployed translations use the clock-face emoji.
    if not stamp:
        stamp = re.search(r'^\s*🕒\s*时间:\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC\s*$', text, re.M)
    if not stamp or not link:
        return None
    try:
        date = datetime.strptime(stamp[1], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).astimezone(timezone(timedelta(hours=8)))
    except ValueError:
        return None
    body = text[stamp.end():link.start()]
    body = re.sub(r'^\s*📝\s*内容:\s*', '', body, count=1)
    # These lines describe the old message attachment, not tweet content.
    body = re.sub(r'\n[^\n]*图片\s+\d+/\d+\s*$', '', body)
    body = re.sub(r'\n\s*📎\s*含图片（未下载或非图片类型）\s*$', '', body)
    body = body.strip().replace('\\n', '\n')
    handle = header[1]
    markdown = '## @' + escape_text(handle) + '\n\n> X · ' + f'{date.year}年{date.month}月{date.day}日 {date:%H:%M}（北京时间）'
    if body:
        markdown += '\n\n' + prose(body)
    return markdown, {'kind': 'twitter', 'source_url': link[1]}


def subscription_card(text):
    if not text.startswith('订阅列表\n'):
        return None
    platforms = {'bilibili':'B站', 'twitter':'X（Twitter）', 'youtube':'YouTube',
        'weibo':'微博', 'acfun':'AcFun', 'douyin':'抖音'}
    kinds = {'live':'直播', 'news':'动态', 'video':'视频', 'article':'专栏'}
    sections = []
    current = None
    count = 0
    for line in text.splitlines()[1:]:
        if not line.strip():
            continue
        heading = re.fullmatch(r'([A-Za-z0-9_-]+)订阅：',line.strip())
        if heading:
            current = [heading[1].lower(),[]]
            sections.append(current)
            continue
        if line.strip() == '暂无订阅。':
            continue
        row = re.fullmatch(r'(.+)\s+(\S+)\s+(\S+)',line.strip())
        if not row or current is None:
            return None
        name,uid,raw_kinds = row.groups()
        labels = '、'.join(kinds.get(k,k) for k in raw_kinds.split('/'))
        platform = current[0]
        if platform=='twitter' and re.fullmatch(r'[A-Za-z0-9_]{1,15}',uid):
            account = '[**@'+escape_text(uid)+'**](https://x.com/'+uid+')'
            if name.lower()!=uid.lower():
                account += ' '+escape_text(name)
        elif platform=='bilibili' and uid.isdigit():
            account = '[**'+escape_text(name)+'**](https://space.bilibili.com/'+uid+')'
            account += '\n  UID：'+uid
        else:
            account = '**'+escape_text(name)+'**'
            if name!=uid:
                account += '（'+escape_text(uid)+'）'
        current[1].append('- '+account+' · '+escape_text(labels))
        count += 1
    blocks = ['## 本群订阅', '> 共 '+str(count)+' 个账号']
    for platform,rows in sections:
        if rows:
            blocks.extend(['### '+platforms.get(platform,escape_text(platform)), '\n'.join(rows)])
    if not count:
        blocks.append('暂无订阅。')
    return '\n\n'.join(blocks), {'kind':'subscriptions'}


def keyboard(text="", profile=None, reply=False):
    if profile is not None:
        if profile.get('kind') == 'command_reply':
            return keyboard(text,None,reply=True)
        if profile.get('kind') == 'subscriptions':
            return keyboard('', None)
        if profile.get('kind') == 'twitter':
            url = profile.get('source_url', '')
            if not public_link(url):
                return None
            return {'content': {'rows': [{'buttons': [{
                'id': 'tweet_source', 'render_data': {'label': '查看原文', 'style': 1},
                'action': {'type': 0, 'permission': {'type': 2}, 'data': url}
            }]}]}}
        if profile.get("pending"):
            return None
        links = []
        for key,label in (("diff_url","查看差异"),("page_url","打开页面"),("recent_url","最近编辑")):
            url = profile.get(key, "")
            if public_link(url):
                links.append({"id":key,"render_data":{"label":label,"style":1 if key=="diff_url" else 0},
                    "action":{"type":0,"permission":{"type":2},"data":url}})
        commands = [{"id":key,"render_data":{"label":label,"style":0},
            "action":{"type":2,"permission":{"type":2},"data":command,"enter":False,"unsupport_tips":"请在群里 @我，发送 "+command}}
            for key,label,command in (("recent","最近编辑","/recent"),("wikis","站点订阅","/wiki list"),("wikihelp","维基帮助","/help wiki"))]
        return {"content":{"rows":[{"buttons":links if links else commands}]}}
    buttons = []
    seen = set()
    # Image URLs are assets, not destinations for a related-link button.
    link_text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    for match in URL.finditer(link_text):
        url = match.group().rstrip("，。；）)]")
        if public_link(url) and url not in seen:
            seen.add(url)
            buttons.append({"id": "source" + str(len(buttons)),
                "render_data": {"label": "查看原文" if not buttons else "相关链接", "style": 1},
                "action": {"type": 0, "permission": {"type": 2}, "data": url}})
        if len(buttons) == 2:
            break
    commands = [
        {"id": name, "render_data": {"label": label, "style": 0},
         "action": {"type": 2, "permission": {"type": 2}, "data": command,
                    "enter": False, "unsupport_tips": "请在群里 @我，发送 " + command}}
        for name,label,command in [("subscriptions","订阅列表","/list"), ("help","帮助","/help"), ("status","服务状态","/status")]
    ]
    # Short replies and command errors should not acquire a navigation panel.
    rows = ([{"buttons": buttons}] if buttons else []) + ([] if reply else [{"buttons": commands}])
    if not rows:
        return None
    return {"content": {"rows": rows}}


def bilibili_card(item, now=None):
    """Format an opus dynamic without a bare URL or full-size stacked images."""
    author = item["modules"]["module_author"]
    opus = item["modules"]["module_dynamic"]["major"]["opus"]
    if not opus or opus["summary"].get("has_more"):
        raise ValueError("The dynamic must contain its complete opus text")
    local_zone = timezone(timedelta(hours=8))
    current = (now or datetime.now(local_zone)).astimezone(local_zone)
    published = datetime.fromtimestamp(int(author["pub_ts"]), local_zone)
    days = (current.date() - published.date()).days
    if days in (0, 1):
        date = ("今天" if days == 0 else "昨天") + published.strftime(" %H:%M")
    else:
        date = (str(published.year) + "年" if current.year != published.year else "")
        date += f"{published.month}月{published.day}日 " + published.strftime("%H:%M")
    source = "https://t.bilibili.com/" + str(item["id_str"])
    title = escape_text(opus.get("title") or "B站动态")
    blocks = [f"## [{title}]({source})", f"> {escape_text(author['name'])} · {date}", prose(opus["summary"]["text"].strip())]
    pictures = []
    for picture in opus.get("pics", []):
        url = picture["url"].replace("http://", "https://", 1)
        if not public_link(url):
            raise ValueError("Invalid dynamic image URL")
        width, height = int(picture["width"]), int(picture["height"])
        scale = min(180 / width, 180 / height, 1)
        pictures.append(f"![图片 #{max(1,round(width*scale))}px #{max(1,round(height*scale))}px]({url.replace(')', '%29')})")
    if pictures:
        blocks.append("\n".join(pictures))
    return [{"type": "markdown", "data": {"content": "\n\n".join(blocks)}}]


def split_blocks(blocks, limit=3500):
    """Only split between Markdown blocks; never cut an image/link reference."""
    result, current = [], ""
    for block in blocks:
        if len(block) > limit:
            # Keep an exceptionally long source line as plain chunks.
            if block.startswith("!["):
                raise ValueError("Image reference exceeds QQ message limit")
            parts = [escape_text(block[i:i+limit//2]) for i in range(0,len(block),limit//2)]
        else:
            parts = [block]
        for part in parts:
            if current and len(current) + len(part) + 2 > limit:
                result.append(current)
                current = ""
            current = (current + "\n\n" + part).strip()
    if current:
        result.append(current)
    return result
