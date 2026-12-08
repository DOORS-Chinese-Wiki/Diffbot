import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from sender import OfficialGroupSender


class SenderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = Mock()
        self.api.next_msg_seq.return_value = 1
        self.api.post_group_message = AsyncMock(return_value={"id": "sent"})
        self.uploader = Mock()
        self.uploader.upload = AsyncMock(return_value="uploaded-file-info")
        self.sender = OfficialGroupSender(self.api, self.uploader, {"legacy": "verified-openid"})

    async def test_unknown_group_never_sends_or_uploads(self):
        with self.assertRaises(ValueError):
            await self.sender("unbound", "content")
        self.api.post_group_message.assert_not_awaited()
        self.uploader.upload.assert_not_awaited()

    async def test_long_notification_is_not_truncated(self):
        content = "完整内容" * 2000
        await self.sender("legacy", content)
        openid, message = self.api.post_group_message.call_args.args
        self.assertEqual(openid, "verified-openid")
        self.assertEqual(message.to_dict()["content"], content)
        self.assertNotIn("msg_id", message.to_dict())

    async def test_upload_failure_does_not_send_empty_message(self):
        self.uploader.upload.side_effect = RuntimeError("quota exceeded")
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "card.png"
            image.write_bytes(b"test fixture")
            with self.assertRaises(RuntimeError):
                await self.sender("legacy", "", str(image))
        self.api.post_group_message.assert_not_awaited()

    async def test_image_uses_official_media_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "card.png"
            image.write_bytes(b"test fixture")
            await self.sender("legacy", "caption", str(image))
        _, message = self.api.post_group_message.call_args.args
        self.assertEqual(message.to_dict()["media"]["file_info"], "uploaded-file-info")
        self.assertEqual(message.to_dict()["content"], "caption")


if __name__ == "__main__":
    unittest.main()
