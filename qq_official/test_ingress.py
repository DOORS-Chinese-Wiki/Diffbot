import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import web
from ddbot_bridge import DDBotBridge
from ingress import SharedIngress
from routing import OfficialFirst


class IngressTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.bridge=DDBotBridge(None,self.temp.name,{'123':{'group_openid':'id'}})
        self.bridge.primary=OfficialFirst(self.bridge);self.bridge.primary.available=Mock(return_value=False)
        self.bridge.call_napcat=AsyncMock(return_value={'status':'ok','retcode':0,'data':{'message_id':987}})
        self.ingress=SharedIngress(self.bridge)

    async def asyncTearDown(self):
        self.bridge.db.close();self.temp.cleanup()

    def request(self,value):
        return SimpleNamespace(transport=SimpleNamespace(get_extra_info=lambda key:'/tmp/private.sock'),json=AsyncMock(return_value=value))

    async def test_notification_returns_actual_napcat_fallback_receipt(self):
        response=await self.ingress.notification(self.request({'gid':'123','message':[{'type':'text','data':{'text':'content'}}]}))
        self.assertEqual(json.loads(response.body)['data']['message_id'],987)
        self.bridge.call_napcat.assert_awaited_once()

    async def test_notification_rejects_unmapped_target_before_sending(self):
        with self.assertRaises(web.HTTPNotFound):await self.ingress.notification(self.request({'gid':'other','message':[{}]}))
        self.bridge.call_napcat.assert_not_awaited()

    async def test_notification_marks_uncertainty_without_additional_send(self):
        async def uncertain(action,response,napcat,pending):await response.send_json({'status':'failed','retcode':1500})
        self.bridge.primary.dispatch=uncertain
        response=await self.ingress.notification(self.request({'gid':'123','message':[{}]}))
        self.assertEqual(response.status,409);self.bridge.call_napcat.assert_not_awaited()

    async def test_command_requires_bound_original_identity(self):
        self.bridge.member_info=AsyncMock()
        response=await self.ingress.wiki_command(self.request({'gid':'123','command':'/wiki list','event_id':'event','user_id':'unknown'}))
        self.assertEqual(response.status,403);self.bridge.member_info.assert_not_awaited()

    async def test_notification_cannot_be_called_over_tcp(self):
        request=self.request({});request.transport.get_extra_info=lambda key:('127.0.0.1',1234)
        with self.assertRaises(web.HTTPForbidden):await self.ingress.notification(request)

    async def test_official_only_membership_does_not_query_removed_napcat(self):
        self.bridge.bindings['123']['official_only'] = True
        member = await self.bridge.member_info('123','456')
        self.assertEqual(member['role'],'member')
        self.assertEqual(member['user_id'],456)
        self.bridge.call_napcat.assert_not_awaited()

    async def test_official_only_bare_status_is_handled_without_legacy_bot(self):
        self.bridge.bindings['123']['official_only'] = True
        self.bridge.delivery = Mock(deliver=AsyncMock())
        event = SimpleNamespace(chat_scope='group',chat_id='id',content='/status',
            message_id='official-event',raw={'_addressed_to_bot':False})
        self.assertTrue(await self.bridge.inbound(event))
        self.assertEqual(self.bridge.delivery.deliver.call_args.kwargs['reply_to'],'official-event')
