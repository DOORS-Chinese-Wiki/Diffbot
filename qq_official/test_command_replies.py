import json
import tempfile
import time
import unittest
from ddbot_bridge import DDBotBridge
from formatting import keyboard


class CommandReplyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bridge = DDBotBridge(None,self.temp.name,{'123':{'group_openid':'group'}})
        self.bridge.db.execute('INSERT INTO command_replies VALUES(?,?,?,?)',('123','42','real-official-event',time.time()))
        self.bridge.db.commit()

    def tearDown(self):
        self.bridge.db.close()
        self.temp.cleanup()

    def body(self,gid,message):
        job = self.bridge.enqueue(gid,message)
        return json.loads(self.bridge.db.execute('SELECT body FROM jobs WHERE id=?',(job,)).fetchone()[0])

    def test_known_reply_uses_original_official_event(self):
        body = self.body('123','[CQ:reply,id=42]查询结果')
        self.assertEqual(body[-1]['data']['reply_to'],'real-official-event')
        self.assertIsNone(keyboard('查询结果',body[-1]['data']))

    def test_notifications_are_never_converted_to_passive_replies(self):
        source = [{'type':'text','data':{'text':'new edit'}}]
        self.assertEqual(self.body('123',source),source)

    def test_reply_from_another_group_cannot_reuse_event(self):
        body = self.body('999','[CQ:reply,id=42]查询结果')
        self.assertIsInstance(body,str)

    def test_expired_event_cannot_be_reused(self):
        self.bridge.db.execute('UPDATE command_replies SET created=?',(time.time()-301,))
        body = self.body('123','[CQ:reply,id=42]查询结果')
        self.assertIsInstance(body,str)

    def test_existing_wiki_button_destinations_are_preserved(self):
        source = [{'type':'reply','data':{'id':'42'}},
            {'type':'wiki_presentation','data':{'page_url':'https://thebrokenscript.wiki.gg/wiki/GhostlyAspect'}}]
        body = self.body('123',source)
        self.assertEqual(body[1]['data']['reply_to'],'real-official-event')
        self.assertEqual(body[1]['data']['page_url'],source[1]['data']['page_url'])
        self.assertNotIn('reply_to',source[1]['data'])
