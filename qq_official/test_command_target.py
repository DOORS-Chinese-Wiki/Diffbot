import unittest
from types import SimpleNamespace
from unittest.mock import patch

from command_target import should_ignore_command


class CommandTargetTests(unittest.TestCase):
    def setUp(self):
        groups = patch('command_target.BOUND_GROUPS', frozenset(('123',)))
        official = patch('command_target.OFFICIAL_QQ', '10001')
        groups.start()
        official.start()
        self.addCleanup(groups.stop)
        self.addCleanup(official.stop)

    def data(self, mentions, group="123"):
        return {"group_id":group, "self_id":"10000", "message":[{"type":"at","data":{"qq":qq}} for qq in mentions]}

    def test_only_official_bot_mentioned_is_ignored_before_parsing(self):
        self.assertTrue(should_ignore_command(self.data(["10001"])))

    def test_framework_message_array_uses_typed_at_user_id(self):
        message = SimpleNamespace(filter_at=lambda:[SimpleNamespace(user_id="10001")])
        data = SimpleNamespace(group_id=123,self_id=10000,message=message)
        self.assertTrue(should_ignore_command(data))

    def test_original_bot_or_both_bots_can_still_be_addressed(self):
        self.assertFalse(should_ignore_command(self.data(["10000"])))
        self.assertFalse(should_ignore_command(self.data(["10001","10000"])))

    def test_other_groups_private_and_unmentioned_commands_are_unchanged(self):
        self.assertFalse(should_ignore_command(self.data(["10001"],"other")))
        self.assertFalse(should_ignore_command(self.data(["10001"],"")))
        self.assertFalse(should_ignore_command(self.data([])))

    def test_quoted_mention_does_not_hide_unmentioned_command(self):
        data = self.data([])
        data["message"] = [{"type":"reply","data":{"id":"quoted-official-mention"}},{"type":"text","data":{"text":"/help"}}]
        self.assertFalse(should_ignore_command(data))

    def test_empty_official_identity_does_not_claim_any_mention(self):
        with patch('command_target.OFFICIAL_QQ', ''):
            self.assertFalse(should_ignore_command(self.data([''])))
