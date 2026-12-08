"""Keep DDBOT connected independently; NapCat is an optional legacy transport."""
import asyncio
import json
import logging
import os
import time

from aiohttp import ClientSession, ClientTimeout, UnixConnector, WSMsgType, web
from subscription_snapshot import records

LOG = logging.getLogger('independent-backend')


class IndependentBackend:
    def __init__(self, bridge):
        self.bridge = bridge
        self.task = None
        self.actions = set()

    def start(self):
        self.task = asyncio.create_task(self.run())

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def groups(self):
        # Include persisted legacy subscriptions, so the backend cannot mistake
        # missing NapCat metadata for removed groups and clean their subscriptions.
        from pathlib import Path
        state = records(Path(os.environ.get('QQ_DDBOT_DATABASE', '/opt/ddbot-wsa/.lsp.db')).read_bytes())
        gids = set(self.bridge.bindings)
        for key in state:
            bits = key.split(':')
            if len(bits) >= 3 and (bits[0] == 'ConcernState' or bits[0].endswith('ConcernState')):
                if bits[1].isdecimal():
                    gids.add(bits[1])
        return [{'group_id': int(g), 'group_name': g} for g in sorted(gids)]

    def members(self, gid):
        result = []
        for qq, scope in self.bridge.db.execute('SELECT qq,groups_json FROM identities'):
            if str(gid) in json.loads(scope):
                result.append({'group_id': int(gid), 'user_id': int(qq),
                               'nickname': '群成员', 'card': '', 'role': 'member'})
        return result

    async def action(self, action, backend):
        bridge = self.bridge
        name, params = action.get('action'), action.get('params') or {}
        gid = str(params.get('group_id', ''))
        async def respond(data=None, failed=False):
            await backend.send_json({'status': 'failed' if failed else 'ok',
                'retcode': 1501 if failed else 0, 'data': data, 'echo': action.get('echo')})
        if name in ('send_group_msg', 'send_msg') and gid in bridge.bindings:
            class Legacy:
                async def send_json(self, value):
                    result = await bridge.call_napcat(value, timeout=20)
                    await backend.send_json({**result, 'echo': value.get('echo')})
            await bridge.primary.dispatch(action, backend, Legacy(), {})
        elif name == 'get_status':
            await respond({'online': True, 'good': True})
        elif name == 'get_version_info':
            await respond({'app_name': 'OfficialQQBridge', 'app_version': '1', 'protocol_version': 'v11'})
        elif name == 'get_login_info':
            await respond({'user_id': bridge.self_id, 'nickname': '订阅服务'})
        elif name == 'get_group_list':
            persisted = await asyncio.to_thread(self.groups)
            if bridge.napcat and not bridge.napcat.closed:
                try:
                    live = await bridge.call_napcat(action)
                    if live.get('status') == 'ok' and isinstance(live.get('data'), list):
                        combined = {str(g['group_id']): g for g in persisted}
                        combined.update({str(g['group_id']): g for g in live['data']})
                        persisted = list(combined.values())
                except (TimeoutError, ConnectionError):
                    pass
            await respond(persisted)
        elif name in ('get_group_member_list', 'get_group_member_info', 'get_group_info') and gid in bridge.bindings:
            if name == 'get_group_info':
                await respond({'group_id': int(gid), 'group_name': gid})
            elif name == 'get_group_member_list':
                await respond(self.members(gid))
            else:
                uid = str(params.get('user_id', ''))
                member = next((m for m in self.members(gid) if str(m['user_id']) == uid), None)
                await respond(member, member is None)
        elif bridge.napcat and not bridge.napcat.closed:
            result = await bridge.call_napcat(action)
            await backend.send_json({**result, 'echo': action.get('echo')})
        elif name == 'get_friend_list' or name == 'get_group_member_list':
            await respond([])
        else:
            await respond(failed=True)

    async def safe_action(self, action, backend):
        try:
            await self.action(action, backend)
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception('Backend action failed: %s', action.get('action'))
            if not backend.closed:
                await backend.send_json({'status':'failed', 'retcode':1501, 'data':None, 'echo':action.get('echo')})

    async def heartbeat(self, backend):
        while True:
            await backend.send_json({'time':int(time.time()), 'self_id':self.bridge.self_id,
                'post_type':'meta_event', 'meta_event_type':'heartbeat',
                'status':{'online':True, 'good':True}, 'interval':10000})
            await asyncio.sleep(10)

    async def run(self):
        bridge = self.bridge
        bridge.self_id = int(os.environ.get('QQ_DDBOT_SELF_ID', '0') or '0')
        while True:
            backend = pulse = None
            try:
                backend = await bridge.client.ws_connect(os.environ.get('QQ_DDBOT_BACKEND', 'ws://127.0.0.1:15632/ws'),
                    max_msg_size=32*1024*1024, heartbeat=20)
                bridge.backend = backend
                bridge.connected = True
                await backend.send_json({'time':int(time.time()), 'self_id':bridge.self_id,
                    'post_type':'meta_event', 'meta_event_type':'lifecycle', 'sub_type':'connect'})
                pulse = asyncio.create_task(self.heartbeat(backend))
                LOG.info('Subscription backend connected independently of legacy QQ login')
                async for frame in backend:
                    if frame.type == WSMsgType.TEXT:
                        action = json.loads(frame.data)
                        task = asyncio.create_task(self.safe_action(action, backend))
                        self.actions.add(task)
                        task.add_done_callback(self.actions.discard)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                LOG.warning('Subscription backend reconnecting: %s', type(error).__name__)
            finally:
                bridge.connected = False
                bridge.backend = None
                tasks = list(self.actions)
                if pulse:
                    tasks.append(pulse)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                if backend:
                    await backend.close()
            await asyncio.sleep(3)

    async def legacy_event(self, event):
        bridge = self.bridge
        if event.get('post_type') == 'meta_event':
            return
        gid = str(event.get('group_id', ''))
        if bridge.bindings.get(gid, {}).get('official_only'):
            return
        if bridge.addressed_to_official(event):
            return
        if bridge.backend and not bridge.backend.closed:
            await bridge.backend.send_json(event)
        if event.get('post_type') == 'message' and event.get('message_type') == 'group':
            try:
                async with ClientSession(connector=UnixConnector(path=str(bridge.directory/'diffbot-command.sock')),
                                         timeout=ClientTimeout(total=130)) as client:
                    async with client.post('http://localhost/legacy-command', json=event) as response:
                        if response.status not in (200, 204):
                            LOG.warning('Legacy wiki command returned %s', response.status)
            except (OSError, TimeoutError):
                LOG.warning('Legacy wiki command service is unavailable')

    async def proxy(self, request):
        bridge = self.bridge
        if bridge.napcat and not bridge.napcat.closed:
            raise web.HTTPServiceUnavailable(text='Legacy transport already connected')
        socket = web.WebSocketResponse(max_msg_size=32*1024*1024, autoping=True)
        await socket.prepare(request)
        bridge.napcat = socket
        tasks = set()
        LOG.info('Optional legacy QQ transport attached')
        try:
            async for frame in socket:
                if frame.type != WSMsgType.TEXT:
                    continue
                event = json.loads(frame.data)
                internal = bridge.internal.pop(str(event.get('echo', '')), None)
                if internal is not None:
                    if not internal.done():
                        internal.set_result(event)
                    continue
                task = asyncio.create_task(self.legacy_event(event))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        finally:
            bridge.napcat = None
            for future in bridge.internal.values():
                if not future.done():
                    future.set_exception(ConnectionError('Legacy QQ transport disconnected'))
            bridge.internal.clear()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return socket
