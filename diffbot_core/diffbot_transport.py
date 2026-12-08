"""DiffBot output adapter and private command entry point."""
import json
import logging
import os
import sqlite3
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace

from aiohttp import ClientConnectorError, ClientSession, ClientTimeout, UnixConnector, web

LOG = logging.getLogger("diffbot.transport")
COMMANDS = frozenset(("wiki","page","filter","diff","check","recent","bot","bridge","help"))
COMMAND_REPLY = ContextVar('diffbot_official_command_reply',default=None)


class DeliveryUncertain(RuntimeError):
    delivery_uncertain = True


class DiffBotTransport:
    def __init__(self, plugin, directory=None):
        self.plugin = plugin
        self.directory = Path(directory or os.environ.get('QQ_OFFICIAL_DATA', '/var/lib/diffbot-qq-official'))
        self.client = self.runner = self.db = None

    def mapped(self, gid):
        try:
            policy_path = self.directory/'group-allowlist.json'
            if policy_path.exists():
                policy = json.loads(policy_path.read_text()).get(str(gid),{})
                if policy.get('allowed') is not True or policy.get('state')!='active':
                    return False
            return str(gid) in json.loads((self.directory/"group-bindings.json").read_text())
        except (OSError, ValueError):
            return False

    async def start(self):
        self.directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.db = sqlite3.connect(self.directory/"diffbot-commands.db")
        self.db.execute("CREATE TABLE IF NOT EXISTS commands(id TEXT PRIMARY KEY,state TEXT)");self.db.commit()
        self.client = ClientSession(connector=UnixConnector(path=str(self.directory/"ddbot-proxy.sock")),timeout=ClientTimeout(total=130))
        app = web.Application(client_max_size=16384)
        app.router.add_post('/command',self.command)
        app.router.add_post('/legacy-command',self.legacy_command)
        self.runner = web.AppRunner(app);await self.runner.setup()
        path = self.directory/"diffbot-command.sock"
        await web.UnixSite(self.runner,str(path)).start();path.chmod(0o600)

    async def close(self):
        if self.runner:await self.runner.cleanup()
        if self.client:await self.client.close()
        if self.db:self.db.close()

    async def legacy(self, gid, text, image_path=None):
        if image_path:
            await self.plugin.api.qq.send_group_image(int(gid),str(image_path))
        if text:
            await self.plugin.api.qq.send_group_text(int(gid),text)

    async def send(self, gid, text, image_path=None):
        if not self.mapped(gid):
            return await self.legacy(gid,text,image_path)
        message = []
        presentation = {}
        if text and (text.startswith("⏳") or text.startswith("正在")):
            # A lookup returns its result directly, without a second progress card.
            return
        if image_path:
            try:
                from PIL import Image
                with Image.open(image_path) as image:
                    presentation.update(json.loads(image.info.get("wiki_presentation","{}")))
            except (OSError, ValueError, ImportError):
                LOG.warning("Image has no usable wiki presentation metadata")
        if text:message.append({"type":"text","data":{"text":text}})
        if image_path:message.append({"type":"image","data":{"file":str(Path(image_path).resolve())}})
        if not message:return
        reply = COMMAND_REPLY.get()
        if reply and reply[0] == str(gid):
            presentation['reply_to'] = reply[1]
        try:
            async with self.client.post('http://localhost/notification',json={"gid":str(gid),"message":message,"presentation":presentation}) as response:
                result = await response.json()
                if response.status == 409 or result.get("status") == "uncertain":
                    raise DeliveryUncertain("Message outcome requires review")
                if response.status != 200 or result.get("status") != "ok":
                    raise RuntimeError("Message rejected by both senders")
        except ClientConnectorError:
            # The local socket could not be opened, so neither sender was called.
            policy_path = self.directory/'group-allowlist.json'
            if policy_path.exists() and json.loads(policy_path.read_text()).get(str(gid),{}).get('official_only') is True:
                raise RuntimeError("Official sender unavailable") from None
            return await self.legacy(gid,text,image_path)
        except (DeliveryUncertain, RuntimeError):
            raise
        except Exception as error:
            # A response may have been lost after either sender accepted the message.
            raise DeliveryUncertain(type(error).__name__) from None

    async def command(self, request):
        if not isinstance(request.transport.get_extra_info('sockname'),str):raise web.HTTPForbidden()
        value = await request.json()
        gid,uid,event_id = (str(value.get(key,'')) for key in ('gid','uid','event_id'))
        raw = str(value.get('command','')).strip()
        root = raw.split(maxsplit=1)[0].lstrip('/').lower() if raw else ''
        if not self.mapped(gid) or not uid.isdigit() or not event_id or len(event_id)>256 or root not in COMMANDS or len(raw)>2048:
            raise web.HTTPForbidden()
        if self.db.execute('SELECT 1 FROM commands WHERE id=?',(event_id,)).fetchone():
            return web.json_response({'accepted':True,'duplicate':True})
        self.db.execute("INSERT INTO commands VALUES(?,'running')",(event_id,));self.db.commit()
        # The proxy verified this role against the original QQ group membership.
        sender = SimpleNamespace(role=value.get('role','member'),nickname=value.get('nickname','群成员'))
        event = SimpleNamespace(data=SimpleNamespace(group_id=gid,user_id=uid,self_id=value.get('self_id',''),
            raw_message=raw.lstrip('/'),message=[],sender=sender))
        token = COMMAND_REPLY.set((gid,event_id))
        try:
            await self.plugin._dispatch(root,event)
        except Exception:
            self.db.execute("UPDATE commands SET state='failed' WHERE id=?",(event_id,));self.db.commit()
            raise
        finally:
            COMMAND_REPLY.reset(token)
        self.db.execute("UPDATE commands SET state='done' WHERE id=?",(event_id,));self.db.commit()
        return web.json_response({'accepted':True})

    async def legacy_command(self, request):
        if not isinstance(request.transport.get_extra_info('sockname'), str):
            raise web.HTTPForbidden()
        value = await request.json()
        gid = str(value.get('group_id', ''))
        uid = str(value.get('user_id', ''))
        if not gid.isdecimal() or not uid.isdecimal():
            raise web.HTTPForbidden()
        policy_path = self.directory/'group-allowlist.json'
        if policy_path.exists() and json.loads(policy_path.read_text()).get(gid, {}).get('official_only'):
            raise web.HTTPForbidden()
        message = value.get('message')
        if isinstance(message, list):
            raw = ''.join(str((part.get('data') or {}).get('text', '')) for part in message if part.get('type') == 'text').strip()
        else:
            raw = str(value.get('raw_message', '')).strip()
        root = raw.split(maxsplit=1)[0].lstrip('/').lower() if raw else ''
        if root not in COMMANDS:
            return web.Response(status=204)
        key = 'legacy:' + gid + ':' + str(value.get('message_id', ''))
        if self.db.execute('SELECT 1 FROM commands WHERE id=?', (key,)).fetchone():
            return web.json_response({'accepted':True, 'duplicate':True})
        self.db.execute("INSERT INTO commands VALUES(?,'running')", (key,));self.db.commit()
        async def reply(text=None, image=None):
            await self.send(gid, text or '', image)
        sender_data = value.get('sender') or {}
        sender = SimpleNamespace(role=sender_data.get('role','member'), nickname=sender_data.get('nickname','群成员'))
        event = SimpleNamespace(data=SimpleNamespace(group_id=gid,user_id=uid,self_id=str(value.get('self_id','')),
            raw_message=raw.lstrip('/'),message=message or [],sender=sender),reply=reply)
        try:
            await self.plugin._dispatch(root,event)
        except Exception:
            self.db.execute("UPDATE commands SET state='failed' WHERE id=?",(key,));self.db.commit()
            raise
        self.db.execute("UPDATE commands SET state='done' WHERE id=?",(key,));self.db.commit()
        return web.json_response({'accepted':True})
