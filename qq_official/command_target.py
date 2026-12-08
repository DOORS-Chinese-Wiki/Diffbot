"""Keep the legacy command handler from answering another bot's mentions."""
from collections.abc import Mapping
import os

BOUND_GROUPS = frozenset(group.strip() for group in os.environ.get("QQ_OFFICIAL_BOUND_GROUPS", "").split(",") if group.strip())
OFFICIAL_QQ = os.environ.get("QQ_OFFICIAL_PUBLIC_QQ", "").strip()


def should_ignore_command(data):
    def field(value, key, default=None):
        return value.get(key, default) if isinstance(value, Mapping) else getattr(value, key, default)

    if str(field(data, "group_id", "")) not in BOUND_GROUPS:
        return False
    message = field(data, "message", [])
    if callable(getattr(message, "filter_at", None)):
        mentions = {str(at.user_id) for at in message.filter_at()}
    elif isinstance(message, list):
        mentions = {str(segment.get("data", {}).get("qq", "")) for segment in message
                    if isinstance(segment, Mapping) and segment.get("type") == "at"}
    else:
        mentions = set()
    return bool(OFFICIAL_QQ) and OFFICIAL_QQ in mentions and str(field(data, "self_id", "")) not in mentions
