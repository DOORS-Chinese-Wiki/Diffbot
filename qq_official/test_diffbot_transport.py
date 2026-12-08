import asyncio
import ast
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import ClientConnectorError, web
from diffbot_transport import DiffBotTransport, DeliveryUncertain


class DiffBotTransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.plugin = SimpleNamespace(api=SimpleNamespace(qq=SimpleNamespace(send_group_text=AsyncMock(),send_group_image=AsyncMock())),_dispatch=AsyncMock())
        self.transport = DiffBotTransport(self.plugin,self.temp.name)
        (Path(self.temp.name)/'group-bindings.json').write_text(json.dumps({'123':{'group_openid':'id'}}))
        self.transport.db = sqlite3.connect(Path(self.temp.name)/'commands.db')
        self.transport.db.execute('create table commands(id text primary key,state text)')
        self.response = SimpleNamespace(status=200,json=AsyncMock(return_value={'status':'ok'}))
        self.context = Mock();self.context.__aenter__ = AsyncMock(return_value=self.response);self.context.__aexit__ = AsyncMock(return_value=False)
        self.transport.client = Mock(post=Mock(return_value=self.context))

    async def asyncTearDown(self):
        self.transport.db.close();self.temp.cleanup()

    async def test_mapped_text_and_image_use_shared_sender_only(self):
        await self.transport.send('123','text',image_path='/render/test.png')
        body=self.transport.client.post.call_args.kwargs['json']
        self.assertEqual([s['type'] for s in body['message']],['text','image'])
        self.plugin.api.qq.send_group_text.assert_not_awaited();self.plugin.api.qq.send_group_image.assert_not_awaited()

    async def test_other_groups_keep_their_original_sender(self):
        await self.transport.send('999','text')
        self.transport.client.post.assert_not_called()
        self.plugin.api.qq.send_group_text.assert_awaited_once_with(999,'text')

    async def test_mapped_query_does_not_send_extra_progress_card(self):
        await self.transport.send('123','⏳ 正在查询页面差异…')
        self.transport.client.post.assert_not_called()
        self.plugin.api.qq.send_group_text.assert_not_awaited()

    async def test_socket_connect_failure_can_use_original_sender(self):
        self.transport.client.post.side_effect=ClientConnectorError(None,OSError('socket unavailable'))
        await self.transport.send('123','text')
        self.plugin.api.qq.send_group_text.assert_awaited_once()

    async def test_lost_response_does_not_resend_through_original_sender(self):
        self.context.__aenter__.side_effect=TimeoutError()
        with self.assertRaises(DeliveryUncertain):await self.transport.send('123','text')
        self.plugin.api.qq.send_group_text.assert_not_awaited()

    async def test_uncertain_server_result_does_not_resend(self):
        self.response.status=409
        with self.assertRaises(DeliveryUncertain):await self.transport.send('123','text')
        self.plugin.api.qq.send_group_text.assert_not_awaited()

    def request(self, **changes):
        value={'gid':'123','uid':'456','event_id':'event','role':'admin','command':'/wiki list','self_id':'10'};value.update(changes)
        return SimpleNamespace(transport=SimpleNamespace(get_extra_info=lambda key:'/tmp/command.sock'),json=AsyncMock(return_value=value))

    async def test_verified_identity_and_role_reach_original_dispatch_once(self):
        await self.transport.command(self.request())
        await self.transport.command(self.request())
        self.plugin._dispatch.assert_awaited_once()
        root,event=self.plugin._dispatch.call_args.args
        self.assertEqual((root,event.data.user_id,event.data.sender.role,event.data.raw_message),('wiki','456','admin','wiki list'))

    async def test_command_rejects_unmapped_group_and_non_qq_identity(self):
        for changes in ({'gid':'999'},{'uid':'anonymous'}):
            with self.assertRaises(web.HTTPForbidden):await self.transport.command(self.request(**changes))
        self.plugin._dispatch.assert_not_awaited()

    async def test_command_result_keeps_real_event_id_and_context_is_reset(self):
        async def dispatch(root,event):
            await self.transport.send('123','result')
        self.plugin._dispatch.side_effect = dispatch
        await self.transport.command(self.request(event_id='real-qq-event'))
        body = self.transport.client.post.call_args.kwargs['json']
        self.assertEqual(body['presentation']['reply_to'],'real-qq-event')
        await self.transport.send('123','scheduled notification')
        self.assertNotIn('reply_to',self.transport.client.post.call_args.kwargs['json']['presentation'])

    async def test_command_rejects_tcp_even_with_valid_payload(self):
        request=self.request();request.transport.get_extra_info=lambda key:('127.0.0.1',1234)
        with self.assertRaises(web.HTTPForbidden):await self.transport.command(request)


class PusherRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_uncertain_image_send_does_not_trigger_plain_text_retry(self):
        path=Path(__file__).resolve().parents[1] / 'diffbot_core' / 'pusher.py'
        source=ast.parse(path.read_text(encoding='utf8'))
        cls=next(n for n in source.body if isinstance(n,ast.ClassDef) and n.name=='Pusher')
        method=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='_worker')
        namespace={'asyncio':asyncio,'LOG':Mock(),'split_message':lambda text,limit:[text]}
        exec(compile(ast.Module(body=[method],type_ignores=[]),'pusher-worker','exec'),namespace)
        sender=AsyncMock(side_effect=DeliveryUncertain())
        pusher=SimpleNamespace(_buckets={},_cfg=SimpleNamespace(visual=True,max_message_chars=3000),_sender=sender)
        queue=asyncio.Queue();await queue.put(SimpleNamespace(visual=True,image_path='image.png',text='same content'))
        worker=asyncio.create_task(namespace['_worker'](pusher,'123',queue))
        await asyncio.wait_for(queue.join(),2)
        worker.cancel();await asyncio.gather(worker,return_exceptions=True)
        sender.assert_awaited_once()
