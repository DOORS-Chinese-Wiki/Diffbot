import sys
from pathlib import Path
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diffbot_core.config import WikiSite
from diffbot_core.formatter import diff_url, recent_changes_url


class HuijiLinksTests(unittest.TestCase):
    def site(self,host):
        return WikiSite(id='test',name='test',base_url='https://'+host,api_url='https://'+host+'/api.php')

    def test_huiji_uses_root_index_script(self):
        site = self.site('thebrokenscript.huijiwiki.com')
        change = SimpleNamespace(title='The Broken End',revid=2986,old_revid=2675)
        self.assertEqual(diff_url(site,change),'https://thebrokenscript.huijiwiki.com/index.php?title=The%20Broken%20End&diff=2986&oldid=2675')
        self.assertEqual(recent_changes_url(site),'https://thebrokenscript.huijiwiki.com/index.php?title=Special:RecentChanges')

    def test_doors_keeps_w_script_path(self):
        site = self.site('zh.doorsgame.wiki')
        self.assertIn('/w/index.php?',diff_url(site,SimpleNamespace(title='Bread',revid=12010,old_revid=12009)))
        self.assertIn('/w/index.php?',recent_changes_url(site))

    def test_wikigg_keeps_existing_special_links(self):
        site = self.site('thebrokenscript.wiki.gg')
        self.assertEqual(diff_url(site,SimpleNamespace(revid=7256)),'https://thebrokenscript.wiki.gg/wiki/Special:Diff/7256')
        self.assertEqual(recent_changes_url(site),'https://thebrokenscript.wiki.gg/wiki/Special:RecentChanges')
