import tempfile
import struct
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from delivery import Delivery, APIRejection


class MobileWikiImageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.api=Mock();self.api.next_msg_seq.return_value=1
        self.api.request=AsyncMock(return_value={'id':'receipt'})
        self.delivery=Delivery(self.api,Mock(),self.temp.name,{'123':{'group_openid':'id'}})
        self.delivery.image=AsyncMock(return_value='qqbot-media://test-reference')
        self.path=Path(self.temp.name)/'diff.png'
        self.path.write_bytes(b'\x89PNG\r\n\x1a\n'+b'\x00\x00\x00\rIHDR'+struct.pack('>II',600,900))
        self.message=[{'type':'image','data':{'file':str(self.path)}},
            {'type':'wiki_presentation','data':{'diff_url':'https://zh.doorsgame.wiki/w/index.php?diff=123','page_url':'https://zh.doorsgame.wiki/wiki/Floor_3'}}]

    async def asyncTearDown(self):
        self.delivery.close();self.temp.cleanup()

    async def test_markdown_image_and_wiki_buttons_share_one_message(self):
        with patch('delivery.asyncio.sleep',new=AsyncMock()):
            await self.delivery.deliver('job','123',message=self.message)
        payloads=[call.args[2] for call in self.api.request.call_args_list]
        self.assertEqual([p['msg_type'] for p in payloads],[2])
        self.assertNotIn('media',payloads[0])
        self.assertIn('#600px #900px',payloads[0]['markdown']['content'])
        self.assertIs(payloads[0]['markdown']['force_verify_image_resource'],True)
        self.assertIn('keyboard',payloads[0])
        self.assertIn('qqbot-media://test-reference',str(payloads))
        self.assertNotIn('/list',str(payloads))

    async def test_successful_job_is_not_sent_again(self):
        with patch('delivery.asyncio.sleep',new=AsyncMock()):
            await self.delivery.deliver('job','123',message=self.message)
            await self.delivery.deliver('job','123',message=self.message)
        self.assertEqual(self.api.request.await_count,1)

    async def test_upload_failure_happens_before_any_visible_send(self):
        self.delivery.image.side_effect=RuntimeError('upload failure')
        with self.assertRaises(RuntimeError):await self.delivery.deliver('job','123',message=self.message)
        self.api.request.assert_not_awaited()
        self.assertEqual(self.delivery.db.execute('select count(*) from parts').fetchone()[0],0)

    async def test_image_verification_failure_records_rejection_without_success(self):
        self.api.request.side_effect=APIRejection(400,'image-rejected')
        with patch('delivery.asyncio.sleep',new=AsyncMock()):
            with self.assertRaises(APIRejection):await self.delivery.deliver('job','123',message=self.message)
        self.assertEqual(self.delivery.db.execute('select state,receipt from parts where part=0').fetchone(),('rejected','image-rejected'))
        self.assertEqual(self.api.request.await_count,1)

    async def test_native_image_send_timeout_remains_uncertain_and_is_not_retried(self):
        self.api.request.side_effect=TimeoutError()
        with patch('delivery.asyncio.sleep',new=AsyncMock()):
            with self.assertRaises(TimeoutError):await self.delivery.deliver('job','123',message=self.message)
            with self.assertRaises(RuntimeError):await self.delivery.deliver('job','123',message=self.message)
        self.assertEqual(self.api.request.await_count,1)
