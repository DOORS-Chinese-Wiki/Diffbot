import tempfile
import unittest
from unittest.mock import AsyncMock,Mock

from delivery import Delivery
from formatting import keyboard,normalize
from ddbot_bridge import DDBotBridge
from types import SimpleNamespace


class WikiPresentationTests(unittest.IsolatedAsyncioTestCase):
    async def test_bare_commands_do_not_enter_official_command_handler_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            delivery=Mock();delivery.deliver=AsyncMock()
            bridge=DDBotBridge(delivery,directory,{'123':{'group_openid':'group'}})
            try:
                event=SimpleNamespace(chat_scope='group',chat_id='group',content='/check',raw={'_addressed_to_bot':False})
                self.assertFalse(await bridge.inbound(event))
                delivery.deliver.assert_not_awaited()
                self.assertEqual(bridge.db.execute('select count(*) from commands').fetchone()[0],0)
            finally:bridge.db.close()
    async def test_query_notice_has_neither_heading_nor_keyboard(self):
        with tempfile.TemporaryDirectory() as directory:
            api=Mock();api.request=AsyncMock(return_value={'id':'receipt'});api.next_msg_seq.return_value=1
            delivery=Delivery(api,Mock(),directory,{'123':{'group_openid':'id'}})
            try:
                await delivery.deliver('job','123',message=[{'type':'wiki_presentation','data':{'pending':True}}, {'type':'text','data':{'text':'正在查询，请稍候。'}}])
                payload=api.request.call_args.args[2]
                self.assertNotIn('keyboard',payload)
                self.assertFalse(payload['markdown']['content'].startswith('#'))
            finally:delivery.close()

    def test_result_buttons_target_the_actual_page_and_diff(self):
        result=keyboard('',{'diff_url':'https://zh.doorsgame.wiki/w/index.php?diff=123','page_url':'https://zh.doorsgame.wiki/wiki/Floor_3','recent_url':'https://zh.doorsgame.wiki/wiki/Special:RecentChanges'})
        buttons=result['content']['rows'][0]['buttons']
        self.assertEqual([b['render_data']['label'] for b in buttons],['查看差异','打开页面','最近编辑'])
        self.assertTrue(all(b['action']['type']==0 for b in buttons))

    def test_wiki_generic_commands_are_not_subscription_bot_commands(self):
        buttons=keyboard('',{})['content']['rows'][0]['buttons']
        self.assertEqual([b['action']['data'] for b in buttons],['/recent','/wiki list','/help wiki'])
        self.assertEqual(normalize([{'type':'wiki_presentation','data':{}}]),[])

    def test_wikigg_buttons_keep_the_subscribed_wiki_destinations(self):
        profile = {
            'diff_url': 'https://thebrokenscript.wiki.gg/wiki/Special:Diff/7256',
            'page_url': 'https://thebrokenscript.wiki.gg/wiki/GhostlyAspect',
            'recent_url': 'https://thebrokenscript.wiki.gg/wiki/Special:RecentChanges',
        }
        buttons = keyboard('', profile)['content']['rows'][0]['buttons']
        self.assertEqual([b['action']['data'] for b in buttons], list(profile.values()))
        self.assertTrue(all(b['action']['type'] == 0 for b in buttons))
