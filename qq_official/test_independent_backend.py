import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from ddbot_bridge import DDBotBridge
from independent_backend import IndependentBackend
from bindings import load_bindings
from test_subscription_snapshot import command


class IndependentBackendTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bridge = DDBotBridge(None, self.temp.name, {'123':{'group_openid':'official','official_only':True}})
        self.adapter = IndependentBackend(self.bridge)
        self.reply = SimpleNamespace(send_json=AsyncMock(), closed=False)

    async def asyncTearDown(self):
        self.bridge.db.close()
        self.temp.cleanup()

    async def test_official_only_metadata_never_calls_napcat_or_grants_admin(self):
        self.bridge.call_napcat = AsyncMock(side_effect=AssertionError('must not use NapCat'))
        code = self.bridge.identities.create('456',['123'])
        self.bridge.identities.claim(code,'user','123')
        await self.adapter.action({'action':'get_group_member_info','params':{'group_id':123,'user_id':456},'echo':'e'},self.reply)
        self.assertEqual(self.reply.send_json.call_args.args[0]['data']['role'],'member')
        self.bridge.call_napcat.assert_not_awaited()

    async def test_unknown_member_does_not_gain_membership(self):
        await self.adapter.action({'action':'get_group_member_info','params':{'group_id':123,'user_id':999}},self.reply)
        self.assertEqual(self.reply.send_json.call_args.args[0]['status'],'failed')

    async def test_other_groups_keep_legacy_delivery_and_original_echo(self):
        self.bridge.napcat = SimpleNamespace(closed=False)
        self.bridge.call_napcat = AsyncMock(return_value={'status':'ok','retcode':0,
            'data':{'message_id':42},'echo':'internal-bridge-echo'})
        action = {'action':'send_group_msg','params':{'group_id':999,'message':'legacy'},'echo':'original'}
        await self.adapter.action(action,self.reply)
        self.bridge.call_napcat.assert_awaited_once_with(action)
        result = self.reply.send_json.call_args.args[0]
        self.assertEqual(result['echo'],'original')
        self.assertEqual(result['data']['message_id'],42)

    async def test_persisted_legacy_groups_are_kept_when_napcat_is_offline(self):
        path = Path(self.temp.name)/'subscriptions.db'
        path.write_bytes(command('set','ConcernState:999:42','news'))
        with patch.dict(os.environ,{'QQ_DDBOT_DATABASE':str(path)}):
            groups = self.adapter.groups()
        self.assertEqual({r['group_id'] for r in groups},{123,999})

    async def test_official_group_events_from_legacy_are_not_duplicated(self):
        self.bridge.backend = SimpleNamespace(send_json=AsyncMock(),closed=False)
        await self.adapter.legacy_event({'post_type':'message','message_type':'group','group_id':123})
        await self.adapter.legacy_event({'post_type':'meta_event','meta_event_type':'heartbeat','status':{'online':False}})
        self.bridge.backend.send_json.assert_not_awaited()

    async def test_online_metadata_does_not_depend_on_legacy_login(self):
        await self.adapter.action({'action':'get_status','echo':'e'},self.reply)
        result = self.reply.send_json.call_args.args[0]
        self.assertEqual(result['echo'],'e')
        self.assertTrue(result['data']['online'])

    async def test_backend_starts_and_answers_without_any_napcat_connection(self):
        got = asyncio.Event()
        async def backend(request):
            socket = web.WebSocketResponse();await socket.prepare(request)
            await socket.send_json({'action':'get_status','echo':'standalone'})
            async for frame in socket:
                data = json.loads(frame.data)
                if data.get('echo')=='standalone':
                    self.assertTrue(data['data']['online']);got.set();break
            await socket.close();return socket
        app=web.Application();app.router.add_get('/ws',backend)
        runner=web.AppRunner(app);await runner.setup()
        site=web.TCPSite(runner,'127.0.0.1',0);await site.start()
        port=site._server.sockets[0].getsockname()[1]
        with patch.dict(os.environ,{'QQ_DDBOT_INDEPENDENT':'1','QQ_DDBOT_PROXY_PORT':'0',
                                   'QQ_DDBOT_BACKEND':f'ws://127.0.0.1:{port}/ws'}):
            bridge=DDBotBridge(None,self.temp.name,{'123':{'group_openid':'official','official_only':True}})
            try:
                await bridge.start(proxy=True,worker=False)
                await asyncio.wait_for(got.wait(),4)
                self.assertIsNone(bridge.napcat)
            finally:
                await bridge.stop();await runner.cleanup()

    async def test_policy_official_only_reaches_routing(self):
        root=Path(self.temp.name)
        (root/'group-bindings.json').write_text(json.dumps({'123':{'group_openid':'official'}}))
        (root/'group-allowlist.json').write_text(json.dumps({'123':{'allowed':True,'state':'active','official_only':True}}))
        self.assertTrue(load_bindings(root)['123']['official_only'])
