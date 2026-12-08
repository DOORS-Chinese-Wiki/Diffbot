import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from ddbot_bridge import DDBotBridge


class OfflineListTests(unittest.IsolatedAsyncioTestCase):
    async def test_official_list_works_without_legacy_transport(self):
        with tempfile.TemporaryDirectory() as root:
            delivery = SimpleNamespace(deliver=AsyncMock())
            bridge = DDBotBridge(delivery, root, {'123': {'group_openid': 'openid'}})
            event = SimpleNamespace(chat_scope='group', chat_id='openid',
                raw={'_addressed_to_bot': True}, content='/list', message_id='event', user_id='user')
            try:
                with patch('ddbot_bridge.subscription_list', return_value='订阅列表\n\n暂无订阅。') as read:
                    self.assertTrue(await bridge.inbound(event))
                read.assert_called_once_with('123')
                kwargs = delivery.deliver.call_args.kwargs
                self.assertEqual(kwargs['reply_to'], 'event')
                self.assertIn('订阅列表', kwargs['message'][0]['data']['text'])
                self.assertEqual(delivery.deliver.await_count, 1)
            finally:
                bridge.db.close()

    async def test_unbound_group_cannot_read_subscriptions(self):
        with tempfile.TemporaryDirectory() as root:
            delivery = SimpleNamespace(deliver=AsyncMock())
            bridge = DDBotBridge(delivery, root, {})
            event = SimpleNamespace(chat_scope='group', chat_id='other')
            try:
                with patch('ddbot_bridge.subscription_list') as read:
                    self.assertFalse(await bridge.inbound(event))
                read.assert_not_called()
                delivery.deliver.assert_not_called()
            finally:
                bridge.db.close()
