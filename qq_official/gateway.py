"""Compatibility for QQ full-group events absent from SDK 1.2.2."""
import re
from qqbot_agent_sdk import QQWebSocket


class CompatibleWebSocket(QQWebSocket):
    def _handle_dispatch(self, kind, payload):
        # Both group event types carry the same message fields. Route through
        # the SDK's existing group parser and message-id deduplication.
        original_kind = kind
        if kind == "GROUP_MESSAGE_CREATE":
            kind = "GROUP_AT_MESSAGE_CREATE"
        if kind == "GROUP_AT_MESSAGE_CREATE":
            payload = dict(payload)
            content = str(payload.get("content", "")).strip()
            payload["_addressed_to_bot"] = original_kind == "GROUP_AT_MESSAGE_CREATE" or bool(re.match(r"^(?:<@!?[^>]+>|@\S+)",content))
            payload["content"] = re.sub(r"^(?:<@!?[^>]+>\s*)+", "", content)
        super()._handle_dispatch(kind, payload)
