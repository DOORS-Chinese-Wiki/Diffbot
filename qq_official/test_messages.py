import json
import unittest
from formatting import keyboard
from messages import BIND_OK, BIND_INVALID, BIND_REQUIRED, TEMPORARILY_UNAVAILABLE, HELP, service_status


class MessageTests(unittest.TestCase):
    def test_user_messages_and_buttons_do_not_explain_implementation(self):
        texts = [BIND_OK,BIND_INVALID,BIND_REQUIRED,TEMPORARILY_UNAVAILABLE,HELP,service_status(True),service_status(False),json.dumps(keyboard(),ensure_ascii=False)]
        for text in texts:
            for word in ("ddbot","napcat","官方","框架","链路","架构"):
                self.assertNotIn(word,text.lower())
        self.assertIn('/list',HELP)
        self.assertIn('/绑定',HELP)

    def test_service_status_does_not_claim_recovering_service_is_healthy(self):
        self.assertIn('正常',service_status(True))
        self.assertNotIn('正常',service_status(False))
