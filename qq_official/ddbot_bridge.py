"""Transparent DDBOT/NapCat WebSocket relay with a separate official outbox."""
import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path

from aiohttp import ClientSession, UnixConnector, WSMsgType, web

from delivery import APIRejection
from identity import Identity
from routing import OfficialFirst
from messages import BIND_OK, BIND_INVALID, BIND_REQUIRED, TEMPORARILY_UNAVAILABLE, HELP, service_status
from ingress import SharedIngress, WIKI_COMMANDS
from formatting import segments
from status_report import read_status
from subscription_snapshot import subscription_list

LOG = logging.getLogger("ddbot-bridge")


class DDBotBridge:
    def __init__(self, delivery, directory, bindings, recover=True):
        self.delivery, self.bindings = delivery, bindings
        self.directory = Path(directory)
        self.db = sqlite3.connect(self.directory / "ddbot-outbox.db")
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, gid TEXT, body TEXT, state TEXT, created REAL, error TEXT);
            CREATE TABLE IF NOT EXISTS bridge_meta(key TEXT PRIMARY KEY,value TEXT,updated REAL);
            CREATE TABLE IF NOT EXISTS commands(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS command_replies(gid TEXT,mid TEXT,event_id TEXT,created REAL,PRIMARY KEY(gid,mid));
        """)
        if recover:
            self.db.execute("UPDATE jobs SET state='uncertain',error='process restarted during delivery' WHERE state='sending'")
        self.db.commit()
        self.identities = Identity(self.db)
        self.backend = self.napcat = None
        self.self_id = 0
        self.task = self.runner = self.client = None
        self.maintenance = None
        self.connected = False
        self.internal = {}
        self.primary = OfficialFirst(self) if os.environ.get("QQ_DDBOT_ROUTING") == "official-first" else None
        self.independent = None
        if os.environ.get('QQ_DDBOT_INDEPENDENT') == '1':
            from independent_backend import IndependentBackend
            self.independent = IndependentBackend(self)

    def state(self):
        counts = dict(self.db.execute("SELECT state,COUNT(*) FROM jobs GROUP BY state").fetchall())
        return {"onebot_connected": self.connected, "official_outbox": counts, "mode":"official-first" if self.primary else "mirror", "bound_groups":len(self.bindings)}

    def transport_state(self):
        row = self.db.execute("SELECT value,updated FROM bridge_meta WHERE key='transport'").fetchone()
        return json.loads(row[0]) if row and row[1]>time.time()-35 else {"connected":False}

    async def heartbeat(self):
        while True:
            value = json.dumps({"connected":self.connected,"self_id":self.self_id})
            self.db.execute("INSERT OR REPLACE INTO bridge_meta VALUES('transport',?,?)",(value,time.time()));self.db.commit()
            await asyncio.sleep(10)

    async def health(self,_request):
        return web.json_response(self.state())

    async def start(self, proxy=True, worker=True):
        self.client = ClientSession()
        if proxy:
            app = web.Application(client_max_size=32*1024*1024)
            app.router.add_get("/ws",self.proxy)
            app.router.add_get("/health",self.health)
            app.router.add_post("/command",self.inject_command)
            ingress = SharedIngress(self)
            app.router.add_post("/notification",ingress.notification)
            app.router.add_post("/wiki-command",ingress.wiki_command)
            app.router.add_post('/legacy-action', ingress.legacy_action)
            self.runner = web.AppRunner(app)
            await self.runner.setup()
            await web.TCPSite(self.runner,"127.0.0.1",int(os.environ.get("QQ_DDBOT_PROXY_PORT","15630"))).start()
            if os.name != "nt":
                await web.UnixSite(self.runner,str(self.directory/"ddbot-proxy.sock")).start()
                (self.directory/"ddbot-proxy.sock").chmod(0o600)
            self.maintenance = asyncio.create_task(self.heartbeat())
            if self.independent:
                self.independent.start()
            LOG.info("DDBOT transport ready; NapCat does not depend on official authentication")
        if worker:
            self.task = asyncio.create_task(self.worker())

    async def stop(self):
        if self.independent:
            await self.independent.stop()
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
        if self.maintenance:
            self.maintenance.cancel()
            await asyncio.gather(self.maintenance,return_exceptions=True)
        if self.napcat:
            await self.napcat.close()
        if self.backend:
            await self.backend.close()
        if self.runner:
            await self.runner.cleanup()
        if self.client:
            await self.client.close()
        self.db.close()

    def enqueue(self,gid,body):
        if isinstance(body,(str,list)):
            parts = segments(body)
            for part in parts:
                if part.get('type') != 'reply':
                    continue
                mid = str((part.get('data') or {}).get('id',''))
                row = self.db.execute('SELECT event_id FROM command_replies WHERE gid=? AND mid=? AND created>?',
                    (str(gid),mid,time.time()-300)).fetchone()
                if row:
                    parts = [dict(p) for p in parts]
                    profile = next((p for p in parts if p.get('type')=='wiki_presentation'),None)
                    if profile is None:
                        profile = {'type':'wiki_presentation','data':{'kind':'command_reply'}}
                        parts.append(profile)
                    profile['data'] = {**profile.get('data',{}),'reply_to':row[0]}
                    body = parts
                    break
        job = uuid.uuid4().hex
        self.db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?)",(job,gid,json.dumps(body,ensure_ascii=False),"queued",time.time(),""))
        self.db.commit()
        return job

    def addressed_to_official(self,event):
        if event.get("post_type") != "message" or str(event.get("group_id","")) not in self.bindings:
            return False
        message = event.get("message")
        if not isinstance(message,list):
            return False
        mentions = {str((segment.get("data") or {}).get("qq","")) for segment in message if segment.get("type")=="at"}
        official = os.environ.get("QQ_OFFICIAL_PUBLIC_QQ","").strip()
        return bool(official) and official in mentions and str(self.self_id) not in mentions

    async def worker(self):
        while True:
            row = self.db.execute("SELECT id,gid,body FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if not row:
                await asyncio.sleep(1);continue
            job,gid,body = row
            claimed = self.db.execute("UPDATE jobs SET state='sending' WHERE id=? AND state='queued'",(job,)).rowcount;self.db.commit()
            if not claimed:
                continue
            try:
                await self.delivery.deliver(job,gid,message=json.loads(body))
            except asyncio.CancelledError:
                raise
            except Exception as error:
                code = str(error.code) if isinstance(error,APIRejection) else type(error).__name__
                self.db.execute("UPDATE jobs SET state='failed',error=? WHERE id=?",(code,job));self.db.commit()
                LOG.error("Official DDBOT delivery failed; job=%s code=%s",job,code)
            else:
                self.db.execute("UPDATE jobs SET state='sent',body='[]' WHERE id=?",(job,));self.db.commit()
                LOG.info("Official DDBOT notification delivered; job=%s",job)

    async def proxy(self,request):
        if self.independent:
            return await self.independent.proxy(request)
        if self.connected:
            raise web.HTTPServiceUnavailable(text="An existing NapCat transport is active")
        headers = {k:v for k,v in request.headers.items() if k.lower() in ("authorization","x-self-id","x-client-role","user-agent")}
        try:
            backend = await self.client.ws_connect(os.environ.get("QQ_DDBOT_BACKEND","ws://127.0.0.1:15632/ws"),headers=headers,max_msg_size=32*1024*1024)
        except Exception:
            raise web.HTTPServiceUnavailable(text="DDBOT backend unavailable") from None
        napcat = web.WebSocketResponse(max_msg_size=32*1024*1024,autoping=True)
        await napcat.prepare(request)
        self.backend,self.napcat = backend,napcat
        self.connected = True
        pending = {}
        fallbacks = {}
        sends = set()

        async def route(action):
            try:
                await self.primary.dispatch(action, backend, napcat, fallbacks)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                LOG.error("Primary routing failed: %s", type(error).__name__)
                await backend.send_json({"status":"failed","retcode":1500,"data":None,
                    "message":"Delivery routing failed; check delivery state before retry", "echo":action.get("echo")})

        async def requests():
            async for frame in backend:
                if frame.type == WSMsgType.TEXT:
                    try:
                        action = json.loads(frame.data)
                        params = action.get("params") or {}
                        gid = str(params.get("group_id",""))
                        if action.get("action") in ("send_group_msg","send_msg") and gid in self.bindings:
                            if self.primary:
                                task = asyncio.create_task(route(action))
                                sends.add(task)
                                task.add_done_callback(sends.discard)
                                continue
                            pending[str(action.get("echo"))] = (gid,params.get("message",[]))
                    except (ValueError,TypeError):
                        pass
                    await napcat.send_str(frame.data)
                elif frame.type == WSMsgType.BINARY:
                    await napcat.send_bytes(frame.data)

        async def responses():
            async for frame in napcat:
                if frame.type == WSMsgType.TEXT:
                    try:
                        event = json.loads(frame.data)
                        self.self_id = int(event.get("self_id") or self.self_id)
                        internal = self.internal.pop(str(event.get("echo","")),None)
                        if internal is not None:
                            if not internal.done():
                                internal.set_result(event)
                            continue
                        if "echo" in event:
                            fallback = fallbacks.pop(str(event["echo"]),None)
                            if fallback:
                                self.primary.fallback_result(fallback,event)
                            item = pending.pop(str(event["echo"]),None)
                            if item and event.get("status") == "ok" and event.get("retcode",0) == 0:
                                try:
                                    self.enqueue(*item)
                                except Exception as error:
                                    # A mirror failure must never interrupt original delivery.
                                    LOG.error("Official mirror enqueue failed: %s",type(error).__name__)
                        if self.addressed_to_official(event):
                            # The official gateway receives this command itself.
                            # Avoid executing the same user command twice in DDBOT.
                            continue
                    except (ValueError,TypeError):
                        pass
                    await backend.send_str(frame.data)
                elif frame.type == WSMsgType.BINARY:
                    await backend.send_bytes(frame.data)

        tasks = [asyncio.create_task(requests()),asyncio.create_task(responses())]
        LOG.info("NapCat to DDBOT transport connected through bridge")
        try:
            done,_ = await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if not task.cancelled() and task.exception():
                    LOG.warning("OneBot transport ended: %s",type(task.exception()).__name__)
        finally:
            tasks.extend(sends)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            await backend.close()
            await napcat.close()
            self.connected = False
            self.backend = self.napcat = None
            for future in self.internal.values():
                if not future.done():
                    future.set_exception(ConnectionError("NapCat transport disconnected"))
            self.internal.clear()
        return napcat

    async def call_napcat(self,action,timeout=8):
        if not self.napcat or self.napcat.closed:
            raise ConnectionError("NapCat transport disconnected")
        echo = "official-bridge-"+uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.internal[echo] = future
        try:
            await self.napcat.send_json({**action,"echo":echo})
            return await asyncio.wait_for(future,timeout)
        finally:
            self.internal.pop(echo,None)

    async def member_info(self,gid,uid):
        if self.bindings.get(str(gid),{}).get('official_only') is True or self.independent:
            # The official event and scoped identity establish membership.
            # QQ does not provide a verified group role here; never grant admin.
            return {'user_id':int(uid),'role':'member','nickname':'群成员'}
        result = await self.call_napcat({"action":"get_group_member_info","params":{"group_id":int(gid),"user_id":int(uid),"no_cache":True}})
        if result.get("status") != "ok" or result.get("retcode",0) != 0:
            raise ValueError("Unable to verify existing QQ group membership")
        member = result.get("data") or {}
        if str(member.get("user_id","")) != str(uid):
            raise ValueError("Group membership response does not match the linked identity")
        return member

    async def inject_command(self,request):
        if not isinstance(request.transport.get_extra_info("sockname"),str):
            raise web.HTTPForbidden(text="Command injection requires the private Unix socket")
        value = await request.json()
        gid = str(value.get("gid", ""))
        command = str(value.get("command", ""))
        root = command.split(maxsplit=1)[0].lstrip("/") if command.strip() else ""
        allowed = ("list","watch","unwatch","config","silence","enable","disable","admin")
        if gid not in self.bindings or root not in allowed or len(command)>2048:
            raise web.HTTPForbidden()
        if not self.connected or not self.self_id:
            raise web.HTTPServiceUnavailable()
        event_id = str(value.get("event_id", ""))
        if not event_id or len(event_id)>256:
            raise web.HTTPBadRequest()
        if self.db.execute("SELECT 1 FROM commands WHERE id=?",(event_id,)).fetchone():
            return web.json_response({"accepted":True,"duplicate":True})
        openid = str(value.get("user_id",""))
        linked = self.identities.lookup(openid,gid)
        if root != "list" and not linked:
            raise web.HTTPForbidden(text="Official user identity is not linked")
        uid = int(linked) if linked else (1<<61) + int(hashlib.sha256(openid.encode()).hexdigest()[:12],16)
        member = await self.member_info(gid,uid) if linked else {}
        mid = int(hashlib.sha256(event_id.encode()).hexdigest()[:7],16)
        self.db.execute('DELETE FROM command_replies WHERE created<?',(time.time()-300,))
        existing = self.db.execute('SELECT event_id FROM command_replies WHERE gid=? AND mid=?',(gid,str(mid))).fetchone()
        if existing and existing[0] != event_id:
            raise web.HTTPConflict(text='Command message ID collision')
        self.db.execute('INSERT OR IGNORE INTO command_replies VALUES(?,?,?,?)',(gid,str(mid),event_id,time.time()))
        body = {"time":int(time.time()),"self_id":self.self_id,"post_type":"message","message_type":"group","sub_type":"normal",
            "group_id":int(gid),"user_id":uid,"message_id":mid,"raw_message":command,"font":0,
            "message":[{"type":"text","data":{"text":command}}],
            "sender":{"user_id":uid,"nickname":member.get("nickname","群成员"),"card":member.get("card",""),"role":member.get("role","member")}}
        self.db.execute("INSERT INTO commands VALUES(?)",(event_id,));self.db.commit()
        await self.backend.send_json(body)
        return web.json_response({"accepted":True})

    async def inbound(self,event):
        if event.chat_scope != "group":
            return False
        gid = next((key for key,value in self.bindings.items() if value["group_openid"]==event.chat_id),None)
        if gid is None:
            return False
        if event.raw.get("_addressed_to_bot") is False and not self.bindings[gid].get('official_only'):
            # Bare commands already reach the legacy handlers through NapCat.
            # Their replies use the same official-first sender; do not execute twice.
            return False
        command = event.content.strip()
        root = command.split(maxsplit=1)[0].lstrip("/").lower() if command else ""
        management = ("watch","unwatch","config","silence","enable","disable","admin")
        wiki = root in WIKI_COMMANDS and (root != "help" or len(command.split(maxsplit=1)) == 2)
        if root not in ("help","list","status","ddbot","帮助","订阅列表","绑定") + management + tuple(WIKI_COMMANDS):
            return False
        if wiki:
            if not self.identities.lookup(event.user_id,gid):
                await self.delivery.deliver("command-"+event.message_id,gid,markdown=BIND_REQUIRED,reply_to=event.message_id)
                return True
            try:
                async with ClientSession(connector=UnixConnector(path=str(self.directory/"ddbot-proxy.sock"))) as client:
                    async with client.post("http://localhost/wiki-command",json={"gid":gid,"command":command,"event_id":event.message_id,"user_id":event.user_id}) as result:
                        result.raise_for_status()
            except Exception:
                LOG.error("Wiki command failed; event=%s",event.message_id)
                await self.delivery.deliver("command-error-"+event.message_id,gid,markdown=TEMPORARILY_UNAVAILABLE,reply_to=event.message_id)
        elif root == "绑定":
            parts = command.split(maxsplit=1)
            try:
                if len(parts)!=2:
                    raise ValueError()
                self.identities.claim(parts[1].strip(),event.user_id,gid)
                text = BIND_OK
            except ValueError:
                text = BIND_INVALID
            await self.delivery.deliver("command-"+event.message_id,gid,markdown=text,reply_to=event.message_id)
        elif root in ("help","ddbot","帮助"):
            text = HELP
            await self.delivery.deliver("command-"+event.message_id,gid,markdown=text,reply_to=event.message_id)
        elif root == "status":
            text = service_status(read_status(self.directory,self.db,gid))
            await self.delivery.deliver("command-"+event.message_id,gid,markdown=text,reply_to=event.message_id)
        else:
            if root in management and not self.identities.lookup(event.user_id,gid):
                await self.delivery.deliver("command-"+event.message_id,gid,markdown=BIND_REQUIRED,reply_to=event.message_id)
                return True
            if not self.transport_state()["connected"]:
                if root in ('list', '订阅列表'):
                    try:
                        text = await asyncio.to_thread(subscription_list, gid)
                        await self.delivery.deliver('command-'+event.message_id, gid,
                            message=[{'type':'text','data':{'text':text}}], reply_to=event.message_id)
                    except (OSError, ValueError, TypeError):
                        LOG.exception('Unable to read persisted subscriptions; group=%s', gid)
                        await self.delivery.deliver('command-'+event.message_id, gid,
                            markdown=TEMPORARILY_UNAVAILABLE, reply_to=event.message_id)
                    return True
                await self.delivery.deliver("command-"+event.message_id,gid,markdown=TEMPORARILY_UNAVAILABLE,reply_to=event.message_id)
                return True
            async with ClientSession(connector=UnixConnector(path=str(self.directory/"ddbot-proxy.sock"))) as client:
                async with client.post("http://localhost/command",json={"gid":gid,"command":"/list" if root in ("list","订阅列表") else command,"event_id":event.message_id,"user_id":event.user_id}) as result:
                    result.raise_for_status()
        return True
