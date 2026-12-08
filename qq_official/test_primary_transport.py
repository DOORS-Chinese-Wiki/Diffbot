import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import ClientSession, web
from ddbot_bridge import DDBotBridge
from delivery import APIRejection


class PrimaryTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_success_never_forwards_original_to_napcat(self):
        await self.transport(False)

    async def test_official_rejection_forwards_exact_original_once_and_relays_real_ack(self):
        await self.transport(True)

    async def transport(self, rejected):
        action = {"action":"send_group_msg","params":{"group_id":"bound","message":[{"type":"text","data":{"text":"test"}}]},"echo":"original-echo"}
        received = [];done = asyncio.Event()
        async def upstream(request):
            ws = web.WebSocketResponse();await ws.prepare(request);await ws.send_json(action)
            received.append(json.loads((await ws.receive()).data));done.set()
            await ws.close();return ws
        app = web.Application();app.router.add_get('/ws',upstream)
        runner = web.AppRunner(app);await runner.setup()
        site = web.TCPSite(runner,'127.0.0.1',0);await site.start()
        port = site._server.sockets[0].getsockname()[1]
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,{"QQ_DDBOT_PROXY_PORT":"0","QQ_DDBOT_BACKEND":f"ws://127.0.0.1:{port}/ws","QQ_DDBOT_ROUTING":"official-first"}):
            delivery = Mock();delivery.deliver = AsyncMock(return_value=['real-id'])
            if rejected:delivery.deliver.side_effect = APIRejection(400,40034105)
            bridge = DDBotBridge(delivery,directory,{"bound":{"group_openid":"openid"}})
            bridge.primary.available = Mock(return_value=True)
            await bridge.start()
            proxy_port = next(s for s in bridge.runner.sites if isinstance(s,web.TCPSite))._server.sockets[0].getsockname()[1]
            try:
                async with ClientSession() as client:
                    async with client.ws_connect(f'http://127.0.0.1:{proxy_port}/ws') as napcat:
                        if rejected:
                            self.assertEqual(json.loads((await asyncio.wait_for(napcat.receive(),3)).data),action)
                            await napcat.send_json({"status":"ok","retcode":0,"data":{"message_id":987},"echo":"original-echo"})
                        await asyncio.wait_for(done.wait(),4)
                        self.assertEqual(received[0]['status'],'ok')
                        self.assertEqual(received[0]['echo'],'original-echo')
                        if rejected:self.assertEqual(received[0]['data']['message_id'],987)
                        else:self.assertLess(received[0]['data']['message_id'],-100000000)
                        self.assertEqual(bridge.db.execute('select count(*) from jobs').fetchone()[0],1)
                        delivery.deliver.assert_awaited_once()
            finally:
                await bridge.stop();await runner.cleanup()
