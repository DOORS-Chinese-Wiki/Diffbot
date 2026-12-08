import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bindings import load_bindings
from diffbot_transport import DiffBotTransport


class GroupAllowlistTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.bindings={'123':{'group_openid':'verified-existing'},'456':{'group_openid':'verified-new'}}
        (self.root/'group-bindings.json').write_text(json.dumps(self.bindings))
        self.policy={'123':{'allowed':True,'state':'active'},
            '456':{'allowed':True,'state':'pending-owner-confirmation-and-binding'}}
        self.write_policy()

    def tearDown(self):self.temp.cleanup()

    def write_policy(self):
        (self.root/'group-allowlist.json').write_text(json.dumps(self.policy))

    def test_pending_group_does_not_enable_delivery_even_with_a_binding(self):
        self.assertEqual(list(load_bindings(self.root)),['123'])
        transport=DiffBotTransport(SimpleNamespace(),self.root)
        self.assertFalse(transport.mapped('456'))
        self.assertTrue(transport.mapped('123'))

    def test_approved_verified_group_can_activate(self):
        self.policy['456']['state']='active';self.write_policy()
        self.assertEqual(len(load_bindings(self.root)),2)
        self.assertTrue(DiffBotTransport(SimpleNamespace(),self.root).mapped('456'))

    def test_active_allowlist_does_not_invent_missing_group_openid(self):
        (self.root/'group-bindings.json').write_text(json.dumps({'123':self.bindings['123']}))
        self.policy['456']['state']='active';self.write_policy()
        self.assertNotIn('456',load_bindings(self.root))

    def test_unlisted_group_cannot_activate(self):
        self.policy.pop('456');self.write_policy()
        self.assertNotIn('456',load_bindings(self.root))

    def test_duplicate_openid_is_rejected(self):
        self.policy['456']['state']='active';self.write_policy()
        self.bindings['456']['group_openid']='verified-existing'
        (self.root/'group-bindings.json').write_text(json.dumps(self.bindings))
        with self.assertRaises(ValueError):load_bindings(self.root)
