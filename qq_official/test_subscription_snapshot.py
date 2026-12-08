import json
import tempfile
import unittest
from pathlib import Path
from subscription_snapshot import records, subscription_list


def command(*args):
    parts = [str(x).encode() for x in args]
    return b'*' + str(len(parts)).encode() + b'\r\n' + b''.join(
        b'$' + str(len(x)).encode() + b'\r\n' + x + b'\r\n' for x in parts)


class SnapshotTests(unittest.TestCase):
    def listing(self, data, gid='123'):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'db'
            path.write_bytes(data)
            result = subscription_list(gid, path)
            self.assertEqual(path.read_bytes(), data)
            return result

    def test_read_only_group_isolation_and_utf8(self):
        data = command('set','ConcernState:123:42','live/news')
        data += command('set','UserInfo:42',json.dumps({'name':'中文维基'}))
        data += command('set','ConcernState:999:77','news')
        data += command('set','twitterGroupConcernState:123:DoorsWikiZH','news')
        result = self.listing(data)
        self.assertIn('中文维基 42 live/news',result)
        self.assertIn('DoorsWikiZH DoorsWikiZH news',result)
        self.assertNotIn('77',result)

    def test_deleted_and_updated_records(self):
        data = command('set','ConcernState:123:42','live')
        data += command('set','ConcernState:123:42','news')
        self.assertIn('42 42 news',self.listing(data))
        self.assertIn('暂无订阅',self.listing(data+command('del','ConcernState:123:42')))

    def test_partial_record_fails_instead_of_empty_list(self):
        with self.assertRaises(ValueError):
            records(command('set','ConcernState:123:42','news')[:-3])

    def test_disabled_list_is_not_bypassed(self):
        for key in ['GlobalEnable:list','GroupEnable:123:list']:
            with self.assertRaises(ValueError):
                self.listing(command('set',key,'disable'))

    def test_expiring_subscription_is_not_silently_shown(self):
        with self.assertRaises(ValueError):
            self.listing(command('set','ConcernState:123:42','news','ex','1'))

    def test_invalid_database_rejected(self):
        for data in [b'garbage',b'*1000\r\n',command('unknown','test')]:
            with self.assertRaises(ValueError): records(data)
