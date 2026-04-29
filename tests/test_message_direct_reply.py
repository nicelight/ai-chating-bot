import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.handlers.conversation import messages


CHAT_ID = -1001234567890
GROUP_ID = 42
BOT_ID = 1000
AUTHOR_ID = 2000


class FakeBot:
    def __init__(self, bot_id=BOT_ID):
        self.id = bot_id


class FakeStorage:
    def __init__(self):
        self.data = {}

    @staticmethod
    def _storage_key(key):
        return (key.bot_id, key.chat_id, key.user_id)

    async def get_data(self, key):
        return dict(self.data.get(self._storage_key(key), {}))

    async def set_data(self, key, data):
        self.data[self._storage_key(key)] = dict(data)

    def set_chat_data(self, bot, chat_id, data):
        self.data[(bot.id, chat_id, chat_id)] = dict(data)

    def get_chat_data(self, bot, chat_id):
        return self.data.get((bot.id, chat_id, chat_id), {})


class FakeState:
    def __init__(self):
        self.storage = FakeStorage()


def make_direct_reply_message(
    *,
    text="question for bot",
    message_id=55,
    author_id=AUTHOR_ID,
    chat_id=CHAT_ID,
    chat_username="source_group",
):
    return SimpleNamespace(
        message_id=message_id,
        text=text,
        caption=None,
        chat=SimpleNamespace(
            id=chat_id,
            title="Source group",
            username=chat_username,
        ),
        from_user=SimpleNamespace(id=author_id, full_name="Test User"),
        sender_chat=None,
        reply_to_message=SimpleNamespace(
            from_user=SimpleNamespace(id=BOT_ID, full_name="Test Bot"),
        ),
    )


def active_settings(**overrides):
    values = {
        "is_active": True,
        "message_count": 0,
        "message_period": 10,
        "inactivity_timeout": 60,
        "last_message_time": None,
        "replies_cap": 2,
        "redirection_group": "@target_group",
    }
    values.update(overrides)
    return values


class DirectReplyHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_inactive_chat_ignored(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message()

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings(is_active=False)),
            ),
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        request_llm.assert_not_awaited()
        send_chunks.assert_not_awaited()
        update_counter.assert_not_awaited()
        self.assertEqual(state.storage.get_chat_data(bot, CHAT_ID), {})

    async def test_direct_reply_calls_llm_once(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message()

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(messages, "is_global_redirection_group_chat", AsyncMock(return_value=False)),
            patch.object(messages, "update_message_counter_and_time", AsyncMock()),
            patch.object(messages, "get_role_and_goal", AsyncMock(return_value=("role", "goal"))),
            patch.object(messages, "get_bot_display_name", AsyncMock(return_value="Test Bot")),
            patch.object(
                messages,
                "_request_llm_response",
                AsyncMock(return_value="direct answer"),
            ) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()),
            patch.object(messages, "reset_message_counter", AsyncMock()),
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        request_llm.assert_awaited_once()

    async def test_direct_reply_response_is_sent_in_reply_thread(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message(message_id=77)

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(messages, "is_global_redirection_group_chat", AsyncMock(return_value=False)),
            patch.object(messages, "update_message_counter_and_time", AsyncMock()),
            patch.object(messages, "get_role_and_goal", AsyncMock(return_value=("role", "goal"))),
            patch.object(messages, "get_bot_display_name", AsyncMock(return_value="Test Bot")),
            patch.object(
                messages,
                "_request_llm_response",
                AsyncMock(return_value="threaded answer"),
            ),
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "reset_message_counter", AsyncMock()),
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        send_chunks.assert_awaited_once_with(
            bot,
            CHAT_ID,
            "threaded answer",
            reply_to_message_id=77,
        )

    async def test_over_cap_direct_reply_redirects_and_skips_llm(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message(message_id=88)
        state.storage.set_chat_data(
            bot,
            CHAT_ID,
            {
                "history": [
                    {
                        "role": "user",
                        "content": "Test User: previous one",
                        "author_id": AUTHOR_ID,
                        "is_reply_to_bot": True,
                        "message_id": 10,
                    },
                    {
                        "role": "user",
                        "content": "Test User: previous two",
                        "author_id": AUTHOR_ID,
                        "is_reply_to_bot": True,
                        "message_id": 11,
                    },
                ]
            },
        )

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings(replies_cap=2)),
            ),
            patch.object(messages, "is_global_redirection_group_chat", AsyncMock(return_value=False)),
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        request_llm.assert_not_awaited()
        update_counter.assert_not_awaited()
        send_chunks.assert_awaited_once()
        _, sent_chat_id, sent_text = send_chunks.await_args.args
        self.assertEqual(sent_chat_id, CHAT_ID)
        self.assertIn("@target_group", sent_text)
        self.assertEqual(send_chunks.await_args.kwargs, {"reply_to_message_id": 88})


if __name__ == "__main__":
    unittest.main()
