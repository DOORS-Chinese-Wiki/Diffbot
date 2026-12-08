import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from qqbot_agent_sdk import EventParser
from gateway import CompatibleWebSocket


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_group_messages_reach_group_parser_and_are_deduplicated(self):
        callbacks = Mock()
        callbacks.get_session.return_value = (None, None)
        callbacks.on_message_event = AsyncMock()
        socket = CompatibleWebSocket(callbacks)
        raw = {"id": "bind-event", "group_openid": "group", "author": {"member_openid": "user"},
               "content": "<@!123> /绑定 one-time-code", "timestamp": "2026-11-12T07:49:09+08:00"}
        socket._handle_dispatch("GROUP_MESSAGE_CREATE", raw)
        socket._handle_dispatch("GROUP_AT_MESSAGE_CREATE", raw)
        await asyncio.sleep(0)
        callbacks.on_message_event.assert_awaited_once()
        kind, payload = callbacks.on_message_event.call_args.args
        event = EventParser.parse(kind, payload)
        self.assertEqual((event.chat_id, event.user_id), ("group", "user"))
        self.assertEqual(event.content, "/绑定 one-time-code")
        self.assertTrue(event.raw['_addressed_to_bot'])

    async def test_full_group_bare_command_is_not_mistaken_for_a_bot_mention(self):
        callbacks = Mock();callbacks.on_message_event = AsyncMock()
        socket = CompatibleWebSocket(callbacks)
        socket._handle_dispatch('GROUP_MESSAGE_CREATE',{'id':'bare','content':'/check','group_openid':'group','author':{'member_openid':'user'}})
        await asyncio.sleep(0)
        kind,raw=callbacks.on_message_event.call_args.args
        self.assertFalse(raw['_addressed_to_bot'])
