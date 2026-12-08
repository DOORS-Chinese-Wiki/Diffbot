import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

from delivery import Delivery
from formatting import friendly_text, keyboard, normalize


class ReplyPresentationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.api = Mock()
        self.api.next_msg_seq.return_value = 1
        self.api.request = AsyncMock(return_value={'id': 'receipt'})
        self.delivery = Delivery(self.api, Mock(), self.temp.name, {'123': {'group_openid': 'group'}})

    async def asyncTearDown(self):
        self.delivery.close()
        self.temp.cleanup()

    def test_reply_segment_does_not_turn_into_placeholder_text(self):
        self.assertEqual(normalize('[CQ:reply,id=42]9'), [('text', '9')])

    async def test_short_reply_preserves_body_without_title_or_unrelated_buttons(self):
        await self.delivery.deliver('reply', '123', message=[
            {'type': 'reply', 'data': {'id': '42'}}, {'type': 'text', 'data': {'text': '9'}}])
        payload = self.api.request.call_args.args[2]
        self.assertEqual(payload['markdown']['content'], '9')
        self.assertNotIn('keyboard', payload)
        self.assertNotIn('msg_id', payload)
        self.assertNotIn('message_reference', payload)

    async def test_string_cq_reply_also_has_no_placeholder(self):
        await self.delivery.deliver('reply', '123', message='[CQ:reply,id=42]原回复')
        payload = self.api.request.call_args.args[2]
        self.assertEqual(payload['markdown']['content'], '原回复')
        self.assertNotIn('keyboard', payload)

    async def test_wiki_command_uses_verified_original_event_for_passive_reply(self):
        await self.delivery.deliver('wiki-reply','123',message=[
            {'type':'text','data':{'text':'查询结果'}},
            {'type':'wiki_presentation','data':{'reply_to':'real-qq-event'}}])
        self.assertEqual(self.api.request.call_args.args[2]['msg_id'],'real-qq-event')

    async def test_explicit_reply_id_takes_precedence_over_profile(self):
        await self.delivery.deliver('wiki-reply','123',reply_to='explicit-event',message=[
            {'type':'text','data':{'text':'查询结果'}},
            {'type':'wiki_presentation','data':{'reply_to':'profile-event'}}])
        self.assertEqual(self.api.request.call_args.args[2]['msg_id'],'explicit-event')

    async def test_known_twitter_error_is_clear_without_implementation_details(self):
        await self.delivery.deliver('reply', '123', message='[CQ:reply,id=42]watch失败 - Twitter API 未配置有效 Cookie')
        payload = self.api.request.call_args.args[2]
        self.assertEqual(payload['markdown']['content'], '暂时无法添加 X（Twitter）订阅，请管理员检查登录状态。')
        self.assertNotIn('keyboard', payload)

    def test_reply_links_keep_their_source_button_only(self):
        rows = keyboard('https://example.com/post', reply=True)['content']['rows']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['buttons'][0]['action']['data'], 'https://example.com/post')

    def test_subscription_notifications_keep_navigation_buttons(self):
        buttons = keyboard('新动态')['content']['rows'][-1]['buttons']
        self.assertEqual([b['action']['data'] for b in buttons], ['/list', '/help', '/status'])

    def test_wiki_buttons_still_use_actual_page_for_replies(self):
        rows = keyboard('', {'page_url': 'https://zh.doorsgame.wiki/wiki/Lighter'}, reply=True)['content']['rows']
        self.assertEqual(rows[0]['buttons'][0]['action']['data'], 'https://zh.doorsgame.wiki/wiki/Lighter')

    def test_unknown_error_details_and_ordinary_text_are_preserved(self):
        self.assertEqual(friendly_text('未知错误：连接被重置'), '未知错误：连接被重置')
        self.assertEqual(friendly_text('9'), '9')
