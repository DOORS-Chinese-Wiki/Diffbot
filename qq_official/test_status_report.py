import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from status_report import read_status
from messages import service_status


class StatusReportTests(unittest.TestCase):
    def test_group_counts_are_scoped_and_connection_must_be_fresh(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);now=1794462000
            (root/'status.json').write_text(json.dumps({'connected':True,'ddbot_bridge':True,'connected_at':now-100,'last_heartbeat_ack':now-5,'started_at':now-3600}))
            db=sqlite3.connect(':memory:')
            db.execute('CREATE TABLE jobs(gid TEXT,state TEXT,created REAL)')
            db.executemany('INSERT INTO jobs VALUES(?,?,?)',[('123','sent',now-20),('123','queued',now),('123','failed',now-30),('999','failed',now)])
            with closing(sqlite3.connect(root/'delivery.db')) as d, d:
                d.execute('CREATE TABLE parts(gid TEXT,day TEXT,state TEXT)')
                d.executemany('INSERT INTO parts VALUES(?,?,?)',[('123','2026-11-12','sent'),('999','2026-11-12','sent')])
            with closing(sqlite3.connect(root/'wiki.db')) as w, w:
                w.execute('CREATE TABLE sites(id TEXT,enabled INTEGER)')
                w.execute('CREATE TABLE subscriptions(group_id TEXT,site_id TEXT,active INTEGER)')
                w.executemany('INSERT INTO sites VALUES(?,?)',[('en',1),('zh',0)])
                w.executemany('INSERT INTO subscriptions VALUES(?,?,?)',[('123','en',1),('123','zh',1),('999','en',1)])
            data=read_status(root,db,'123',root/'wiki.db',now)
            self.assertTrue(data['connected']);self.assertEqual(data['sent'],1)
            self.assertEqual(data['queued'],1);self.assertEqual(data['failed'],1)
            self.assertEqual(data['wikis'],(1,1))
            text=service_status(data)
            self.assertIn('1个启用，1个暂停',text)
            self.assertIn('1小时 0分钟',text)
            self.assertFalse(read_status(root,db,'123',root/'wiki.db',now+60)['connected'])
            db.close()

    def test_missing_optional_data_does_not_claim_normal_or_create_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);db=sqlite3.connect(':memory:')
            db.execute('CREATE TABLE jobs(gid TEXT,state TEXT,created REAL)')
            data=read_status(root,db,'123',root/'missing-wiki.db')
            self.assertFalse(data['connected'])
            self.assertNotIn('正常',service_status(data))
            self.assertFalse((root/'delivery.db').exists())
            self.assertFalse((root/'missing-wiki.db').exists())
            db.close()
