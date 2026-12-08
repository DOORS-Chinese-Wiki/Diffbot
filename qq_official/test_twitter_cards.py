import tempfile
import unittest
import struct
from pathlib import Path
from unittest.mock import AsyncMock,Mock,patch

from delivery import Delivery,image_dimensions
from formatting import twitter_card,keyboard


def old_text(body='Where has the door gone',stamp='2026-11-04 12:33:45'):
    return ('🔁[Twitter] @DoorsWiki\n👤 发送者: DoorsWiki\n🕐 时间: '+stamp+' UTC\n📝 内容: '+body+
        '\n📎 图片 1/1\n🔗 https://x.com/DoorsWiki/status/2117958477729636845')


class TwitterCardTests(unittest.TestCase):
    def test_real_repost_envelope_becomes_local_time_and_source_button(self):
        markdown,profile=twitter_card(old_text())
        self.assertIn('## @DoorsWiki',markdown)
        self.assertIn('2026年11月4日 20:33（北京时间）',markdown)
        self.assertIn('Where has the door gone',markdown)
        for text in ['发送者:','内容:','图片 1/1','https://x.com/DoorsWiki/status/']:
            self.assertNotIn(text,markdown)
        buttons=keyboard(markdown,profile)['content']['rows'][0]['buttons']
        self.assertEqual(len(buttons),1)
        self.assertEqual(buttons[0]['render_data']['label'],'查看原文')
        self.assertEqual(buttons[0]['action']['data'],'https://x.com/DoorsWiki/status/2117958477729636845')

    def test_literal_newlines_and_full_tweet_content_are_preserved(self):
        markdown,_=twitter_card(old_text('第一段\\n第二段\\n#DoorsRoblox https://t.co/abc'))
        self.assertIn('第一段\n第二段\n',markdown)
        self.assertIn('DoorsRoblox https://t.co/abc',markdown)
        self.assertNotIn('\\n',markdown)

    def test_time_rolls_into_next_local_day(self):
        markdown,_=twitter_card(old_text(stamp='2026-10-22 22:03:28'))
        self.assertIn('2026年10月23日 06:03',markdown)

    def test_unrecognized_text_is_not_reinterpreted(self):
        for text in ['普通群聊','watch成功 - twitter用户 DoorsWiki','🔁[Twitter] @DoorsWiki\n内容不完整']:
            self.assertIsNone(twitter_card(text))

    def test_jpeg_dimensions_include_exif_skip(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'photo.jpg'
            path.write_bytes(b'\xff\xd8\xff\xe1\x00\x06abcd\xff\xc0\x00\x11\x08'+struct.pack('>HH',1080,1920)+b'\0'*10)
            self.assertEqual(image_dimensions(path),(1920,1080))


class TwitterDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_tweet_image_uses_native_image_and_card_keeps_buttons(self):
        with tempfile.TemporaryDirectory() as directory:
            api=Mock();api.request=AsyncMock(side_effect=[{'file_info':'image-token'},{'id':'receipt'},{'id':'image-receipt'}]);api.next_msg_seq.return_value=1
            delivery=Delivery(api,Mock(),directory,{'123':{'group_openid':'id'}})
            path=Path(directory)/'photo.png'
            path.write_bytes(b'\x89PNG\r\n\x1a\n'+b'\0\0\0\rIHDR'+struct.pack('>II',1920,1080))
            try:
                with patch('delivery.Path.is_relative_to',return_value=True), patch('delivery.asyncio.sleep',new=AsyncMock()):
                    await delivery.deliver('tweet','123',message=[{'type':'text','data':{'text':old_text()}},
                        {'type':'image','data':{'file':str(path)}},{'type':'wiki_presentation','data':{}}])
                self.assertEqual(api.request.await_count,3)
                upload=api.request.call_args_list[0].args[2]
                image=api.request.call_args_list[1].args[2]
                card=api.request.call_args_list[2].args[2]
                self.assertEqual(card['msg_type'],2)
                self.assertIn('keyboard',card)
                self.assertNotIn('/recent',str(card))
                self.assertNotIn('/list',str(card))
                self.assertIn('tweet_source',str(card))
                self.assertEqual(image,{'msg_type':7,'media':{'file_info':'image-token'},'msg_seq':1})
                self.assertTrue(upload['file_data'])
                self.assertFalse(upload['srv_send_msg'])
            finally:delivery.close()

    async def test_repost_directory_is_allowed_for_material_upload(self):
        with tempfile.TemporaryDirectory() as directory:
            api=Mock();api.request=AsyncMock(return_value={'presigned_url':'https://upload.example/image','upload_id':'u'})
            http=Mock();http.put=AsyncMock(return_value=Mock(raise_for_status=Mock()))
            delivery=Delivery(api,http,directory,{'123':{'group_openid':'id'}})
            blob=b'\xff\xd8\xffimage'
            api.request.side_effect=[{'presigned_url':'https://upload.example/image','upload_id':'u'},
                {'url':'qqbot-media://image/uploaded','image_id':'i'}]
            try:
                with patch('delivery.Path.stat',return_value=Mock(st_size=len(blob))),patch('delivery.Path.read_bytes',return_value=blob):
                    self.assertEqual(await delivery.image('/opt/diffbot/data/repost/twitter_DoorsWiki/123/photo.jpg'),'qqbot-media://image/uploaded')
                self.assertEqual(api.request.await_count,2)
            finally:delivery.close()
