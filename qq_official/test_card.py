from datetime import datetime, timezone
import unittest

from formatting import bilibili_card, keyboard


class CardTests(unittest.TestCase):
    def item(self, stamp):
        return {"id_str": "123", "modules": {"module_author": {"name": "DOORS中文维基", "pub_ts": stamp},
            "module_dynamic": {"major": {"opus": {"title": "新图标", "summary": {"text": "感谢@Pur_Apple", "has_more": False},
            "pics": [{"url": "https://i0.hdslb.com/a.png", "width": 1024, "height": 512}]}}}}}

    def test_card_title_date_aspect_ratio_and_only_source_button(self):
        now = datetime(2026, 11, 12, tzinfo=timezone.utc)
        item = self.item(datetime(2026, 11, 9, 16, 51, tzinfo=timezone.utc).timestamp())
        text = bilibili_card(item, now)[0]["data"]["content"]
        self.assertIn("## [新图标](https://t.bilibili.com/123)", text)
        self.assertIn("11月10日 00:51", text)
        self.assertIn("#180px #90px", text)
        rows = keyboard(text)["content"]["rows"]
        self.assertEqual(len(rows[0]["buttons"]), 1)
        self.assertEqual(rows[0]["buttons"][0]["action"]["data"], "https://t.bilibili.com/123")

    def test_date_uses_local_day_across_utc_midnight_and_keeps_old_year(self):
        now = datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc)
        today = self.item(datetime(2025, 12, 31, 23, 59, tzinfo=timezone.utc).timestamp())
        self.assertIn("今天 07:59", bilibili_card(today, now)[0]["data"]["content"])
        old = self.item(datetime(2025, 12, 29, 0, 1, tzinfo=timezone.utc).timestamp())
        self.assertIn("2025年12月29日 08:01", bilibili_card(old, now)[0]["data"]["content"])
