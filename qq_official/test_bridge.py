import asyncio
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import ClientSession, web

from ddbot_bridge import DDBotBridge
from delivery import APIRejection, Delivery
from formatting import keyboard, normalize, split_blocks
from identity import Identity
import sqlite3


class FormatTests(unittest.TestCase):
    def test_actual_ddbot_field_capitalization(self):
        self.assertEqual(normalize([{"type":"image","data":{"Url":"https://example.com/a.png"}},
            {"type":"text","data":{"text":"标题👀"}}]),[("image","https://example.com/a.png"),("text","标题👀")])

    def test_cq_image_and_text_preserve_order(self):
        self.assertEqual(normalize("a[CQ:image,file=base64://YWJj]b"),[("text","a"),("image","base64://YWJj"),("text","b")])

    def test_native_markdown_is_preserved(self):
        source = "# 标题\n**加粗** _斜体_ ~~删除线~~\n> 引用\n- 列表\n[链接](https://example.com)"
        self.assertEqual(normalize([{"type":"markdown","data":{"content":source}}]),[("markdown",source)])

    def test_buttons_are_explicit_user_commands_or_safe_links(self):
        rows = keyboard("https://example.com/source")["content"]["rows"]
        self.assertEqual(rows[0]["buttons"][0]["action"]["type"],0)
        self.assertEqual([b["action"]["data"] for b in rows[-1]["buttons"]],["/list","/help","/status"])
        self.assertTrue(all(b["action"]["enter"] is False for b in rows[-1]["buttons"]))

    def test_image_markdown_reference_is_not_split(self):
        image = "![图片](qqbot-media://image/v1/test)"
        parts = split_blocks(["a"*3300,image,"b"*3300])
        self.assertTrue(any(image in part for part in parts))
        self.assertTrue(all(len(part)<=3500 for part in parts))


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.identity = Identity(self.db)

    def tearDown(self):
        self.db.close()

    def test_pairing_requires_valid_group_and_is_single_use(self):
        code = self.identity.create("123",["bound"])
        with self.assertRaises(ValueError):
            self.identity.claim(code,"official-user","other")
        self.assertIsNone(self.identity.lookup("official-user","bound"))
        self.identity.claim(code,"official-user","bound")
        self.assertEqual(self.identity.lookup("official-user","bound"),"123")
        self.assertIsNone(self.identity.lookup("official-user","other"))
        with self.assertRaises(ValueError):
            self.identity.claim(code,"attacker","bound")

    def test_expired_pairing_cannot_create_identity(self):
        code = self.identity.create("123",["bound"],minutes=-1)
        with self.assertRaises(ValueError):
            self.identity.claim(code,"official-user","bound")
        self.assertIsNone(self.identity.lookup("official-user","bound"))


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.api = Mock()
        self.api.next_msg_seq.return_value = 1
        self.api.request = AsyncMock(return_value={"id":"receipt"})
        self.delivery = Delivery(self.api,Mock(),self.directory.name,{"123":{"group_openid":"openid"}})

    async def asyncTearDown(self):
        self.delivery.close()
        self.directory.cleanup()

    async def test_same_job_does_not_send_twice(self):
        await self.delivery.deliver("job","123",markdown="👀")
        await self.delivery.deliver("job","123",markdown="👀")
        self.assertEqual(self.api.request.await_count,1)
        payload = self.api.request.call_args.args[2]
        self.assertEqual(payload["markdown"],{"content":"👀"})
        self.assertIn("keyboard",payload)
        self.assertNotIn("content",payload)

    async def test_permission_rejection_is_not_retried_as_plain_text(self):
        self.api.request.side_effect = APIRejection(400,40034105)
        with self.assertRaises(APIRejection):
            await self.delivery.deliver("job","123",markdown="👀")
        with self.assertRaises(RuntimeError):
            await self.delivery.deliver("job","123",markdown="👀")
        self.assertEqual(self.api.request.await_count,1)

    async def test_send_timeout_is_not_automatically_repeated(self):
        self.api.request.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await self.delivery.deliver("job","123",markdown="👀")
        with self.assertRaises(RuntimeError):
            await self.delivery.deliver("job","123",markdown="👀")
        self.assertEqual(self.api.request.await_count,1)

    async def test_unmapped_group_never_calls_official_api(self):
        with self.assertRaises(ValueError):
            await self.delivery.deliver("job","other",markdown="👀")
        self.api.request.assert_not_awaited()


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_request_response_unchanged_and_unbound_group_not_mirrored(self):
        await self.transport_case("unbound","ok",0,0)

    async def test_original_success_is_mirrored_for_bound_group(self):
        await self.transport_case("bound","ok",0,1)

    async def test_original_rejection_does_not_create_false_success_mirror(self):
        await self.transport_case("bound","failed",100,0)

    async def transport_case(self,group,status,retcode,expected):
        received = []
        action = {"action":"send_group_msg","params":{"group_id":group,"message":[{"type":"text","data":{"text":"original"}}]},"echo":"same-echo"}
        reply = {"status":status,"retcode":retcode,"data":{"message_id":7},"echo":"same-echo"}
        done = asyncio.Event()

        async def backend(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_json(action)
            frame = await ws.receive()
            received.append(json.loads(frame.data))
            done.set()
            await ws.close()
            return ws

        app = web.Application();app.router.add_get("/ws",backend)
        runner = web.AppRunner(app);await runner.setup()
        server = web.TCPSite(runner,"127.0.0.1",0);await server.start()
        port = server._server.sockets[0].getsockname()[1]
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,{"QQ_DDBOT_PROXY_PORT":"0","QQ_DDBOT_BACKEND":f"ws://127.0.0.1:{port}/ws"}):
            mirror = Mock();mirror.deliver = AsyncMock()
            bridge = DDBotBridge(mirror,directory,{"bound":{"group_openid":"id"}})
            await bridge.start()
            proxy_port = next(site for site in bridge.runner.sites if isinstance(site,web.TCPSite))._server.sockets[0].getsockname()[1]
            try:
                async with ClientSession() as client:
                    async with client.ws_connect(f"http://127.0.0.1:{proxy_port}/ws") as ws:
                        self.assertEqual(json.loads((await ws.receive()).data),action)
                        await ws.send_json(reply)
                        await asyncio.wait_for(done.wait(),3)
                self.assertEqual(received,[reply])
                self.assertEqual(bridge.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],expected)
                if not expected:
                    mirror.deliver.assert_not_awaited()
            finally:
                await bridge.stop()
                await runner.cleanup()

    async def test_pending_mirror_survives_reopen_without_original_subscription_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            bridge = DDBotBridge(Mock(),directory,{"bound":{"group_openid":"id"}})
            bridge.enqueue("bound",[{"type":"text","data":{"text":"👀"}}])
            bridge.db.close()
            reopened = DDBotBridge(Mock(),directory,{"bound":{"group_openid":"id"}})
            self.assertEqual(reopened.state()["official_outbox"],{"queued":1})
            reopened.db.close()

    @patch.dict(os.environ, {'QQ_OFFICIAL_PUBLIC_QQ': '10001'})
    async def test_official_mention_is_not_executed_twice_and_other_groups_are_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            bridge = DDBotBridge(Mock(),directory,{"bound":{"group_openid":"id"}})
            bridge.self_id = 10
            event = {"post_type":"message","group_id":"bound","message":[{"type":"at","data":{"qq":"10001"}}]}
            self.assertTrue(bridge.addressed_to_official(event))
            event["group_id"] = "other"
            self.assertFalse(bridge.addressed_to_official(event))
            event["group_id"] = "bound"
            event["message"].append({"type":"at","data":{"qq":"10"}})
            self.assertFalse(bridge.addressed_to_official(event))
            bridge.db.close()


if __name__ == "__main__":
    unittest.main()
