import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.database import database
from src.handlers.anti_spam.integration import review_message_for_spam
from src.slices.anti_spam.application.policy_decisions import SpamReviewThresholds
from src.slices.anti_spam.application.spam_resolution_actions import mark_confirmed_spam
from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
    GroupMemberStateRepository,
)


NOW = datetime(2026, 4, 29, 12, tzinfo=timezone.utc)
CHAT_ID = -1001234567890
USER_ID = 42


class ModerationPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_confirmed_spam_flag_is_durable_and_other_outcomes_do_not_mark(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "moderation.sqlite3")
            with patch.object(database, "DATABASE_PATH", path):
                await database.initialize_db()
            repository = GroupMemberStateRepository(path)
            await repository.ensure_group_member_state(
                telegram_chat_id=CHAT_ID,
                telegram_user_id=USER_ID,
                observed_at=NOW - timedelta(days=4),
                increment_message_count=True,
            )
            session = SimpleNamespace(
                status="active",
                target_message=SimpleNamespace(telegram_chat_id=CHAT_ID),
                author=SimpleNamespace(telegram_user_id=USER_ID),
            )
            for status in ("active", "resolved_not_spam", "expired"):
                session.status = status
                await mark_confirmed_spam(session, observed_at=NOW, database_path=path)
                state = await repository.get_group_member_state(CHAT_ID, USER_ID)
                self.assertFalse(state.was_seen_in_spam)

            session.status = "resolved_spam"
            await mark_confirmed_spam(session, observed_at=NOW, database_path=path)
            await mark_confirmed_spam(session, observed_at=NOW, database_path=path)
            state = await repository.get_group_member_state(CHAT_ID, USER_ID)
            self.assertTrue(state.was_seen_in_spam)
            self.assertEqual(state.message_count, 1)
            self.assertEqual(state.karma, 0)
            self.assertEqual(state.first_seen_at, NOW - timedelta(days=4))

    async def test_warning_failure_preserves_successful_ban_review_and_member_flag(self):
        await self._check_warning_failure(missing_permissions=False)

    async def test_warning_failure_preserves_missing_permission_review(self):
        await self._check_warning_failure(missing_permissions=True)

    async def _check_warning_failure(self, *, missing_permissions):
        message = SimpleNamespace(
            message_id=55,
            text="中文中文中文",
            caption=None,
            chat=SimpleNamespace(id=CHAT_ID, title="Group", type="supergroup"),
            from_user=SimpleNamespace(
                id=USER_ID, username="author", full_name="Author", is_bot=False,
            ),
            sender_chat=None,
        )
        bot = SimpleNamespace(
            delete_message=AsyncMock(),
            ban_chat_member=AsyncMock(),
        )
        if missing_permissions:
            bot.ban_chat_member.side_effect = RuntimeError("not enough rights")
        members = SimpleNamespace(
            get_participant_reputation=AsyncMock(return_value=None),
            mark_seen_in_spam=AsyncMock(),
        )
        reviews = SimpleNamespace(save_review=AsyncMock(side_effect=lambda review: review))
        events = []
        with patch(
            "src.handlers.anti_spam.integration.send_text_in_chunks",
            new=AsyncMock(side_effect=RuntimeError("Telegram unavailable")),
        ), self.assertLogs("src.handlers.anti_spam.integration", level="ERROR"):
            result = await review_message_for_spam(
                message,
                bot,
                conversation_mode_active=True,
                reputation_repository=members,
                review_repository=reviews,
                spam_review_thresholds=SpamReviewThresholds(
                    vote_threshold=0.4, auto_ban_threshold=0.8,
                ),
                now=NOW,
                audit_sink=events.append,
            )

        bot.delete_message.assert_awaited_once()
        bot.ban_chat_member.assert_awaited_once()
        reviews.save_review.assert_awaited_once_with(result.review)
        self.assertTrue(result.stopped_message_flow)
        expected_status = "failed_missing_permissions" if missing_permissions else "succeeded"
        self.assertEqual(result.review.action_status, expected_status)
        if missing_permissions:
            members.mark_seen_in_spam.assert_not_awaited()
        else:
            members.mark_seen_in_spam.assert_awaited_once_with(
                telegram_chat_id=CHAT_ID,
                telegram_user_id=USER_ID,
                observed_at=NOW,
            )
        action = "send_missing_permission_warning" if missing_permissions else "send_warning"
        warning = next(event for event in events if event.get("action") == action)
        self.assertEqual(warning["status"], "failed_provider_error")
        self.assertEqual(warning["error_code"], "E503_TELEGRAM_PROVIDER_ERROR")
        self.assertNotIn("visible_reply", warning)


if __name__ == "__main__":
    unittest.main()
