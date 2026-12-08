import asyncio
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

from ddbot_bridge import DDBotBridge
from routing import OfficialFirst
from delivery import APIRejection, Delivery


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bridge = DDBotBridge(None,self.temp.name,{"bound":{"group_openid":"openid"}})
        self.router = OfficialFirst(self.bridge)
        self.router.available = Mock(return_value=True)
        self.backend, self.napcat = Mock(),Mock()
        self.backend.send_json, self.napcat.send_json = AsyncMock(),AsyncMock()
        self.action = {"action":"send_group_msg","params":{"group_id":"bound","message":[{"type":"text","data":{"text":"test"}}]},"echo":"unchanged"}
        self.pending = {}
        self.api = Mock();self.api.request = AsyncMock(return_value={"id":"real-official-id"})
        self.api.next_msg_seq.return_value = 1
        self.delivery = Delivery(self.api,Mock(),self.temp.name,self.bridge.bindings)

    async def asyncTearDown(self):
        self.delivery.close();self.bridge.db.close();self.temp.cleanup()

    async def run_send(self):
        task = asyncio.create_task(self.bridge.worker())
        self.bridge.delivery = self.delivery
        try:
            await self.router.dispatch(self.action,self.backend,self.napcat,self.pending,timeout=3)
        finally:
            task.cancel();await asyncio.gather(task,return_exceptions=True)

    async def test_unavailable_goes_directly_to_napcat_without_queued_official_send(self):
        self.router.available.return_value = False
        await self.router.dispatch(self.action,self.backend,self.napcat,self.pending)
        self.napcat.send_json.assert_awaited_once_with(self.action)
        self.backend.send_json.assert_not_awaited()
        self.assertEqual(self.bridge.db.execute("select count(*) from jobs").fetchone()[0],0)

    async def test_success_acks_only_after_real_receipt_and_never_uses_napcat(self):
        await self.run_send()
        self.napcat.send_json.assert_not_awaited()
        response = self.backend.send_json.call_args.args[0]
        self.assertEqual((response["status"],response["echo"]),("ok","unchanged"))
        self.assertLess(response["data"]["message_id"],-100000000)
        self.assertEqual(self.delivery.db.execute("select receipt from parts").fetchone()[0],"real-official-id")

    async def test_official_only_group_does_not_fallback_when_disconnected(self):
        self.bridge.bindings['bound']['official_only'] = True
        self.router.available.return_value = False
        await self.router.dispatch(self.action,self.backend,self.napcat,self.pending)
        self.napcat.send_json.assert_not_awaited()
        self.assertEqual(self.backend.send_json.call_args.args[0]['retcode'],1501)

    async def test_official_only_group_does_not_fallback_on_rejection(self):
        self.bridge.bindings['bound']['official_only'] = True
        self.api.request.side_effect = APIRejection(400,40034105)
        await self.run_send()
        self.napcat.send_json.assert_not_awaited()
        self.assertEqual(self.backend.send_json.call_args.args[0]['retcode'],1501)

    async def test_official_only_worker_loss_cancels_queued_job(self):
        self.bridge.bindings['bound']['official_only'] = True
        self.router.available.side_effect = [True,False]
        await self.router.dispatch(self.action,self.backend,self.napcat,self.pending)
        self.napcat.send_json.assert_not_awaited()
        self.assertEqual(self.bridge.db.execute('select state from jobs').fetchone()[0],'failed')

    async def test_explicit_rejection_falls_back_once_with_original_message(self):
        self.api.request.side_effect = APIRejection(400,40034105)
        await self.run_send()
        self.napcat.send_json.assert_awaited_once_with(self.action)
        self.backend.send_json.assert_not_awaited()
        job = self.pending["unchanged"]
        self.router.fallback_result(job,{"status":"ok","retcode":0})
        self.assertEqual(self.bridge.db.execute("select state,body from jobs where id=?",(job,)).fetchone(),("napcat-sent","[]"))

    async def test_timeout_never_sends_a_potential_duplicate(self):
        self.api.request.side_effect = TimeoutError()
        await self.run_send()
        self.napcat.send_json.assert_not_awaited()
        self.assertEqual(self.backend.send_json.call_args.args[0]["status"],"failed")

    async def test_server_error_is_uncertain_instead_of_definitive_rejection(self):
        self.api.request.side_effect = APIRejection(503,"server-error")
        await self.run_send()
        self.napcat.send_json.assert_not_awaited()
        self.assertEqual(self.delivery.db.execute("select state from parts").fetchone()[0],"uncertain")

    async def test_preflight_failure_before_send_can_fallback(self):
        self.action["params"]["message"] = [{"type":"unsupported","data":{}}]
        await self.run_send()
        self.api.request.assert_not_awaited()
        self.napcat.send_json.assert_awaited_once_with(self.action)

    async def test_worker_loss_cancels_queued_job_before_napcat_fallback(self):
        self.router.available.side_effect = [True,False]
        await self.router.dispatch(self.action,self.backend,self.napcat,self.pending)
        self.napcat.send_json.assert_awaited_once()
        self.assertEqual(self.bridge.db.execute("select state from jobs").fetchone()[0],"fallback-sending")

    async def test_partial_success_never_repeats_whole_message_on_napcat(self):
        self.delivery.last_send = -100
        async def partial(job,gid,message):
            self.delivery.db.execute("insert into parts values(?,?,?,?,?,?)",(job,0,"sent","first","2026-11-12",gid));self.delivery.db.commit()
            raise APIRejection(400,"second-part-rejected")
        self.bridge.delivery = Mock();self.bridge.delivery.deliver = partial
        worker = asyncio.create_task(self.bridge.worker())
        try:
            await self.router.dispatch(self.action,self.backend,self.napcat,self.pending,timeout=3)
            self.napcat.send_json.assert_not_awaited()
        finally:
            worker.cancel();await asyncio.gather(worker,return_exceptions=True)
