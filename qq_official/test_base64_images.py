import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock,Mock,patch

from delivery import Delivery


class Base64ImageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.directory=Path(self.temp.name)
        self.api=Mock();self.api.request=AsyncMock(return_value={'file_info':'uploaded'})
        self.delivery=Delivery(self.api,Mock(),self.directory,{'123':{'group_openid':'verified'}})

    async def asyncTearDown(self):
        self.delivery.close();self.temp.cleanup()

    async def test_small_local_image_upload_is_base64_with_no_automatic_send(self):
        path=self.directory/'diff.png';blob=b'\x89PNG\r\n\x1a\nimage bytes';path.write_bytes(blob)
        with patch('delivery.Path.is_relative_to',return_value=True):
            result=await self.delivery.native_image(str(path),'123')
        self.assertEqual(result,'uploaded')
        method,endpoint,body=self.api.request.call_args.args
        self.assertEqual((method,endpoint),('POST','/v2/groups/verified/files'))
        self.assertEqual(body['file_type'],1)
        self.assertEqual(base64.b64decode(body['file_data'],validate=True),blob)
        self.assertEqual(body['file_name'],'diff.png')
        self.assertIs(body['srv_send_msg'],False)
        self.assertNotIn('url',body)
        self.assertFalse(body['file_data'].startswith('data:'))

    async def test_large_local_image_still_uses_sdk_chunk_upload(self):
        path=self.directory/'large.png';path.write_bytes(b'x'*3_500_000)
        with patch('delivery.Path.is_relative_to',return_value=True),patch('delivery.MediaUploader') as uploader:
            uploader.return_value.upload=AsyncMock(return_value='chunked')
            self.assertEqual(await self.delivery.native_image(str(path),'123'),'chunked')
            uploader.return_value.upload.assert_awaited_once()
        self.api.request.assert_not_awaited()

    async def test_no_file_info_is_not_mistaken_for_success(self):
        path=self.directory/'diff.png';path.write_bytes(b'image')
        self.api.request.return_value={}
        with patch('delivery.Path.is_relative_to',return_value=True):
            with self.assertRaises(RuntimeError):await self.delivery.native_image(str(path),'123')

    async def test_unapproved_path_cannot_be_read_or_uploaded(self):
        path=self.directory/'private.png';path.write_bytes(b'image')
        with self.assertRaises(ValueError):await self.delivery.native_image(str(path),'123')
        self.api.request.assert_not_awaited()
