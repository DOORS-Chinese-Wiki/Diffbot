"""Official SDK sender matching DiffBot Pusher's callable interface.

Requires a connected QQWebSocket and verified group bindings supplied by the
host. This module never starts pollers or changes the live subscription DB.
"""
from pathlib import Path

from qqbot_agent_sdk import (
    MEDIA_TYPE_IMAGE, MediaInfo, MessageToCreate, QQMessageType,
)


class OfficialGroupSender:
    def __init__(self, api, uploader, group_bindings):
        self.api = api
        self.uploader = uploader
        self.bindings = dict(group_bindings)

    async def __call__(self, group_id, text, image_path=None):
        openid = self.bindings.get(str(group_id))
        if not isinstance(openid, str) or not openid.strip():
            raise ValueError("Target group has no verified official group_openid binding")
        if not text and not image_path:
            raise ValueError("Cannot send an empty notification")
        if image_path and not Path(image_path).is_file():
            raise FileNotFoundError("Notification image does not exist")
        if image_path:
            file_info = await self.uploader.upload(
                chat_type="group", chat_id=openid,
                source=str(image_path), file_type=MEDIA_TYPE_IMAGE,
            )
            if not file_info:
                raise RuntimeError("Official QQ upload returned no file_info")
            message = MessageToCreate(
                content=text or "", msg_type=QQMessageType.RICH_MEDIA,
                msg_seq=self.api.next_msg_seq(),
                media=MediaInfo(file_info=file_info),
            )
        else:
            # SDK send_text may truncate content. Preserve the complete payload.
            message = MessageToCreate(
                content=text, msg_type=QQMessageType.TEXT,
                msg_seq=self.api.next_msg_seq(),
            )
        # Do not retry permission/quota failures as a different message type.
        return await self.api.post_group_message(openid, message)
