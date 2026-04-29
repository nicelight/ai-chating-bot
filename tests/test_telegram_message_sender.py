import unittest
from unittest.mock import patch

from src.infrastructure.telegram import message_sender
from src.infrastructure.telegram.message_sender import CHUNK_SIZE, send_text_in_chunks


class FakeBot:
    def __init__(self):
        self.messages = []

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append((chat_id, text, kwargs))


class SendTextInChunksTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_without_sending_for_empty_text(self):
        bot = FakeBot()

        with patch.object(message_sender.asyncio, "sleep") as sleep:
            await send_text_in_chunks(bot, 123, "")

        self.assertEqual(bot.messages, [])
        sleep.assert_not_called()

    async def test_sends_single_chunk_after_delay(self):
        bot = FakeBot()

        with patch.object(message_sender.asyncio, "sleep") as sleep:
            await send_text_in_chunks(bot, 123, "hello")

        sleep.assert_called_once_with(message_sender.SEND_DELAY_SECONDS)
        self.assertEqual(bot.messages, [(123, "hello", {})])

    async def test_splits_text_and_replies_only_to_first_chunk(self):
        bot = FakeBot()
        text = "a" * CHUNK_SIZE + "b" * 5

        with patch.object(message_sender.asyncio, "sleep") as sleep:
            await send_text_in_chunks(bot, 123, text, reply_to_message_id=456)

        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(
            bot.messages,
            [
                (123, "a" * CHUNK_SIZE, {"reply_to_message_id": 456}),
                (123, "b" * 5, {}),
            ],
        )

    async def test_closes_code_fence_on_first_chunk(self):
        bot = FakeBot()

        with patch.object(message_sender.asyncio, "sleep"):
            await send_text_in_chunks(bot, 123, "```python\nprint('x')")

        self.assertEqual(bot.messages[0], (123, "```python\nprint('x')\n```", {}))

    async def test_code_fence_fix_preserves_existing_trailing_newline(self):
        bot = FakeBot()

        with patch.object(message_sender.asyncio, "sleep"):
            await send_text_in_chunks(bot, 123, "```\nvalue\n")

        self.assertEqual(bot.messages[0], (123, "```\nvalue\n```", {}))


if __name__ == "__main__":
    unittest.main()
