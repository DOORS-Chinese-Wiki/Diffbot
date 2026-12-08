import tempfile
import unittest
from unittest.mock import AsyncMock,Mock

from delivery import Delivery
from formatting import subscription_card,keyboard


LIST = '订阅列表\n\nbilibili订阅：\nDOORS中文维基 3706993330096130 live/news\n\ntwitter订阅：\nDoorsRoblox DoorsRoblox news\nDoorsWikiZH DoorsWikiZH news\n'


class SubscriptionCardTests(unittest.TestCase):
    def test_platforms_and_types_are_readable_without_duplicate_names(self):
        text,profile=subscription_card(LIST)
        self.assertTrue(text.startswith('## 本群订阅'))
        self.assertIn('共 3 个账号',text)
        self.assertIn('### B站',text)
        self.assertIn('### X（Twitter）',text)
        self.assertIn('UID：3706993330096130',text)
        self.assertIn('直播、动态',text)
        self.assertEqual(text.count('@DoorsRoblox'),1)
        self.assertNotIn('live/news',text)
        self.assertNotIn('DoorsRoblox DoorsRoblox',text)
        rows=keyboard(text,profile)['content']['rows']
        self.assertEqual(len(rows),1)
        self.assertEqual([b['action']['data'] for b in rows[0]['buttons']],['/list','/help','/status'])

    def test_names_with_spaces_and_extra_platforms_are_preserved(self):
        text,_=subscription_card('订阅列表\nyoutube订阅：\nDOORS Wiki abc123 video\n')
        self.assertIn('DOORS Wiki',text)
        self.assertIn('abc123',text)
        self.assertIn('视频',text)

    def test_empty_list_is_explicit(self):
        text,_=subscription_card('订阅列表\n暂无订阅。\n')
        self.assertIn('共 0 个账号',text)
        self.assertIn('暂无订阅。',text)

    def test_unknown_lines_do_not_disappear(self):
        self.assertIsNone(subscription_card('订阅列表\n无法识别的记录'))
        self.assertIsNone(subscription_card('普通聊天'))


class SubscriptionDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_list_has_one_markdown_message_and_one_keyboard(self):
        with tempfile.TemporaryDirectory() as directory:
            api=Mock();api.request=AsyncMock(return_value={'id':'receipt'});api.next_msg_seq.return_value=1
            delivery=Delivery(api,Mock(),directory,{'123':{'group_openid':'group'}})
            try:
                await delivery.deliver('subscriptions','123',message=[{'type':'text','data':{'text':LIST}}])
                api.request.assert_awaited_once()
                payload=api.request.call_args.args[2]
                self.assertEqual(payload['msg_type'],2)
                self.assertIn('共 3 个账号',payload['markdown']['content'])
                self.assertEqual(len(payload['keyboard']['content']['rows']),1)
            finally:delivery.close()
