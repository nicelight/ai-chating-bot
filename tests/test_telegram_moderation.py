import unittest

from src.infrastructure.telegram.moderation import (
    delete_message,
    permanently_ban_chat_member,
)


class FakeTelegramError(Exception):
    pass


class FakeBot:
    def __init__(self, *, delete_error=None, ban_error=None):
        self.delete_error = delete_error
        self.ban_error = ban_error
        self.deleted_messages = []
        self.banned_members = []

    async def delete_message(self, **kwargs):
        self.deleted_messages.append(kwargs)
        if self.delete_error is not None:
            raise self.delete_error

    async def ban_chat_member(self, **kwargs):
        self.banned_members.append(kwargs)
        if self.ban_error is not None:
            raise self.ban_error


class TelegramModerationAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_delete_message_calls_bot_and_returns_success(self):
        bot = FakeBot()

        result = await delete_message(bot, chat_id=-100123, message_id=55)

        self.assertTrue(result.succeeded)
        self.assertEqual(result.status, "ok")
        self.assertEqual(
            bot.deleted_messages,
            [{"chat_id": -100123, "message_id": 55}],
        )

    async def test_delete_message_maps_missing_permission(self):
        bot = FakeBot(delete_error=FakeTelegramError("not enough rights to delete"))

        result = await delete_message(bot, chat_id=-100123, message_id=55)

        self.assertFalse(result.succeeded)
        self.assertEqual(result.status, "failed_missing_permissions")
        self.assertIn("not enough rights", result.error)

    async def test_delete_message_treats_missing_message_as_already_satisfied(self):
        bot = FakeBot(delete_error=FakeTelegramError("message to delete not found"))

        result = await delete_message(bot, chat_id=-100123, message_id=55)

        self.assertTrue(result.succeeded)
        self.assertEqual(result.status, "already_satisfied")

    async def test_delete_message_maps_other_errors_as_provider_error(self):
        bot = FakeBot(delete_error=FakeTelegramError("telegram is unavailable"))

        result = await delete_message(bot, chat_id=-100123, message_id=55)

        self.assertFalse(result.succeeded)
        self.assertEqual(result.status, "failed_provider_error")

    async def test_permanent_ban_calls_bot_without_expiration(self):
        bot = FakeBot()

        result = await permanently_ban_chat_member(
            bot,
            chat_id=-100123,
            user_id=42,
        )

        self.assertTrue(result.succeeded)
        self.assertEqual(result.status, "ok")
        self.assertEqual(
            bot.banned_members,
            [{"chat_id": -100123, "user_id": 42, "until_date": None}],
        )

    async def test_permanent_ban_maps_missing_permission(self):
        bot = FakeBot(ban_error=FakeTelegramError("bot is not an administrator"))

        result = await permanently_ban_chat_member(
            bot,
            chat_id=-100123,
            user_id=42,
        )

        self.assertFalse(result.succeeded)
        self.assertEqual(result.status, "failed_missing_permissions")

    async def test_permanent_ban_maps_other_errors_as_provider_error(self):
        bot = FakeBot(ban_error=FakeTelegramError("request timed out"))

        result = await permanently_ban_chat_member(
            bot,
            chat_id=-100123,
            user_id=42,
        )

        self.assertFalse(result.succeeded)
        self.assertEqual(result.status, "failed_provider_error")


if __name__ == "__main__":
    unittest.main()
