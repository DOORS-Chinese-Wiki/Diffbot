"""Private local ingress for the wiki monitor's messages and commands."""
import json
import uuid
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, UnixConnector, web

WIKI_COMMANDS = frozenset(("wiki", "page", "filter", "diff", "check", "recent", "bot", "bridge", "help"))


def require_unix(request):
    if not isinstance(request.transport.get_extra_info("sockname"), str):
        raise web.HTTPForbidden()


class SharedIngress:
    def __init__(self, bridge):
        self.bridge = bridge

    async def legacy_action(self, request):
        require_unix(request)
        action = await request.json()
        params = action.get('params') or {}
        gid = str(params.get('group_id', ''))
        if (action.get('action') != 'send_group_msg' or not gid.isdecimal()
                or self.bridge.bindings.get(gid, {}).get('official_only')):
            raise web.HTTPForbidden()
        result = await self.bridge.call_napcat(action, timeout=25)
        return web.json_response(result)

    async def notification(self, request):
        require_unix(request)
        value = await request.json()
        gid = str(value.get("gid", ""))
        if gid not in self.bridge.bindings:
            raise web.HTTPNotFound()
        if not self.bridge.primary:
            raise web.HTTPServiceUnavailable()
        message = value.get("message")
        if not isinstance(message, list) or not message:
            raise web.HTTPBadRequest()
        presentation = value.get("presentation",{})
        message = [s for s in message if s.get("type")!="wiki_presentation"]
        message.append({"type":"wiki_presentation","data":presentation if isinstance(presentation,dict) else {}})
        bridge = self.bridge
        pending = {}
        class Response:
            result = None
            async def send_json(self, result):
                self.result = result
        response = Response()
        class NapCat:
            async def send_json(self, action):
                action = {**action,"params":{**action["params"],"message":[s for s in action["params"]["message"] if s.get("type")!="wiki_presentation"]}}
                result = await bridge.call_napcat(action, timeout=20)
                job = pending.pop(str(action.get("echo")), None)
                if job:
                    bridge.primary.fallback_result(job, result)
                await response.send_json(result)
        action = {"action":"send_group_msg", "params":{"group_id":int(gid), "message":message}, "echo":"wiki-push-"+uuid.uuid4().hex}
        try:
            await bridge.primary.dispatch(action, response, NapCat(), pending)
        except Exception as error:
            # The request may have reached either sender; the caller must not retry.
            return web.json_response({"status":"uncertain", "error":type(error).__name__}, status=409)
        result = response.result
        if not result:
            return web.json_response({"status":"uncertain"}, status=409)
        if result.get("retcode") == 1500:
            return web.json_response({"status":"uncertain"}, status=409)
        return web.json_response(result)

    async def wiki_command(self, request):
        require_unix(request)
        value = await request.json()
        gid = str(value.get("gid", ""))
        command = str(value.get("command", "")).strip()
        root = command.split(maxsplit=1)[0].lstrip("/").lower() if command else ""
        event_id = str(value.get("event_id", ""))
        if gid not in self.bridge.bindings or root not in WIKI_COMMANDS or not event_id or len(event_id)>256 or len(command)>2048:
            raise web.HTTPForbidden()
        key = "wiki-"+event_id
        if self.bridge.db.execute("SELECT 1 FROM commands WHERE id=?",(key,)).fetchone():
            return web.json_response({"accepted":True,"duplicate":True})
        uid = self.bridge.identities.lookup(str(value.get("user_id", "")), gid)
        if not uid:
            return web.json_response({"error":"binding_required"}, status=403)
        member = await self.bridge.member_info(gid,uid)
        payload = {"gid":gid,"uid":str(uid),"role":member.get("role","member"),"nickname":member.get("nickname","群成员"),
                   "command":command,"event_id":event_id,"self_id":str(self.bridge.self_id)}
        connector = UnixConnector(path=str(self.bridge.directory/"diffbot-command.sock"))
        async with ClientSession(connector=connector,timeout=ClientTimeout(total=120)) as client:
            async with client.post("http://localhost/command",json=payload) as result:
                result.raise_for_status()
                self.bridge.db.execute("INSERT OR IGNORE INTO commands VALUES(?)",(key,));self.bridge.db.commit()
                return web.json_response(await result.json())
