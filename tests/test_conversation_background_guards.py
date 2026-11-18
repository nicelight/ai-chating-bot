import asyncio
from contextlib import ExitStack
from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiogram.fsm.storage.memory import MemoryStorage

from src.handlers.conversation import messages
from src.handlers.conversation.chat_state import chat_storage_key


class ConversationBackgroundGuardTests(unittest.IsolatedAsyncioTestCase):
    async def run_background(self, *, active=True, allowed=True, during_request=None):
        bot = SimpleNamespace(id=123)
        chat_id = -100123
        state = SimpleNamespace(storage=MemoryStorage())
        key = chat_storage_key(bot, chat_id)
        entry = {"role": "user", "content": "User: question", "message_id": 1}
        await state.storage.set_data(key, {"history": [entry], "pending_history": [entry]})
        settings = {
            "is_active": active,
            "last_message_time": datetime.now() - timedelta(minutes=5),
            "inactivity_timeout": 1,
        }
        access = {"allowed": allowed}

        async def respond(**kwargs):
            if during_request == "stop":
                settings["is_active"] = False
            elif during_request == "revoke":
                access["allowed"] = False
            return "Assistant answer"

        with ExitStack() as stack:
            stack.enter_context(patch.dict(messages.chat_processing_locks, {chat_id: asyncio.Lock()}))
            stack.enter_context(patch.object(messages.asyncio, "sleep", AsyncMock()))
            stack.enter_context(patch.object(messages, "get_conversation_settings", AsyncMock(side_effect=lambda _: dict(settings))))
            stack.enter_context(patch.object(messages, "is_client_group_allowed", AsyncMock(side_effect=lambda _: access["allowed"])))
            stack.enter_context(patch.object(messages, "get_bot_display_name", AsyncMock(return_value="Bot")))
            stack.enter_context(patch.object(messages, "get_role_and_goal", AsyncMock(return_value=("role", "goal"))))
            request = stack.enter_context(patch.object(messages, "_request_llm_response", AsyncMock(side_effect=respond)))
            send = stack.enter_context(patch.object(messages, "send_text_in_chunks", AsyncMock()))
            reset = stack.enter_context(patch.object(messages, "reset_message_counter", AsyncMock()))
            await messages.conversation_processing_task(bot, chat_id, 42, state, 1)

        data = await state.storage.get_data(key)
        return request, send, reset, data

    async def test_stopped_conversation_does_not_request_or_send(self):
        request, send, reset, data = await self.run_background(active=False)
        request.assert_not_awaited()
        send.assert_not_awaited()
        reset.assert_not_awaited()
        self.assertEqual(len(data["pending_history"]), 1)

    async def test_revoked_group_does_not_request_or_send(self):
        request, send, reset, data = await self.run_background(allowed=False)
        request.assert_not_awaited()
        send.assert_not_awaited()
        reset.assert_not_awaited()
        self.assertEqual(len(data["pending_history"]), 1)

    async def test_stop_during_provider_request_suppresses_answer(self):
        request, send, reset, data = await self.run_background(during_request="stop")
        request.assert_awaited_once()
        send.assert_not_awaited()
        reset.assert_not_awaited()
        self.assertEqual(len(data["pending_history"]), 1)

    async def test_revocation_during_provider_request_suppresses_answer(self):
        request, send, reset, data = await self.run_background(during_request="revoke")
        request.assert_awaited_once()
        send.assert_not_awaited()
        reset.assert_not_awaited()
        self.assertEqual(len(data["pending_history"]), 1)

    async def test_active_allowed_conversation_still_sends_and_finalizes(self):
        request, send, reset, data = await self.run_background()
        request.assert_awaited_once()
        send.assert_awaited_once()
        reset.assert_awaited_once_with(42)
        self.assertEqual(data["pending_history"], [])
        self.assertEqual(data["history"][-1]["role"], "assistant")


if __name__ == "__main__":
    unittest.main()
