import unittest
from datetime import datetime, timezone

from src.infrastructure.telegram.moderation import (
    delete_message,
    mute_chat_member_until,
    permanently_ban_chat_member,
)


class FakeTelegramError(Exception):
    pass


class FakeBot:
    def __init__(self, *, delete_error=None, ban_error=None, restrict_error=None):
        self.delete_error = delete_error
        self.ban_error = ban_error
        self.restrict_error = restrict_error
        self.deleted_messages = []
        self.banned_members = []
        self.restricted_members = []

    async def delete_message(self, **kwargs):
        self.deleted_messages.append(kwargs)
        if self.delete_error is not None:
            raise self.delete_error

    async def ban_chat_member(self, **kwargs):
        self.banned_members.append(kwargs)
        if self.ban_error is not None:
            raise self.ban_error

    async def restrict_chat_member(self, **kwargs):
        self.restricted_members.append(kwargs)
        if self.restrict_error is not None:
            raise self.restrict_error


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

    async def test_mute_calls_bot_with_send_message_restriction(self):
        bot = FakeBot()
        until_date = datetime(2026, 5, 18, tzinfo=timezone.utc)

        result = await mute_chat_member_until(
            bot,
            chat_id=-100123,
            user_id=42,
            until_date=until_date,
        )

        self.assertTrue(result.succeeded)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(bot.restricted_members), 1)
        restriction = bot.restricted_members[0]
        self.assertEqual(restriction["chat_id"], -100123)
        self.assertEqual(restriction["user_id"], 42)
        self.assertIs(restriction["until_date"], until_date)
        self.assertFalse(restriction["permissions"].can_send_messages)

    async def test_mute_maps_missing_permission(self):
        bot = FakeBot(restrict_error=FakeTelegramError("not enough rights to restrict"))

        result = await mute_chat_member_until(
            bot,
            chat_id=-100123,
            user_id=42,
            until_date=datetime(2026, 5, 18, tzinfo=timezone.utc),
        )

        self.assertFalse(result.succeeded)
        self.assertEqual(result.status, "failed_missing_permissions")

    async def test_mute_maps_other_errors_as_provider_error(self):
        bot = FakeBot(restrict_error=FakeTelegramError("request timed out"))

        result = await mute_chat_member_until(
            bot,
            chat_id=-100123,
            user_id=42,
            until_date=datetime(2026, 5, 18, tzinfo=timezone.utc),
        )

        self.assertFalse(result.succeeded)
        self.assertEqual(result.status, "failed_provider_error")


if __name__ == "__main__":
    unittest.main()
