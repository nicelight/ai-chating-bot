import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.database import database
from src.handlers.anti_spam.callbacks import process_spam_vote_callback
from src.handlers.anti_spam.integration import _start_vote_session_with_warning
from src.slices.anti_spam.application import spam_resolution_actions
from src.slices.anti_spam.application.spam_vote_lifecycle import run_spam_vote_lifecycle_once
from src.slices.anti_spam.infrastructure.spam_vote_repository import SpamVoteSessionRepository


NOW = datetime(2026, 4, 29, 12, tzinfo=timezone.utc)
CHAT_ID = -1001234567890
MESSAGE_ID = 55
SESSION_KEY = f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:spam-vote"


class SpamVoteSerializationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        lock_patch = patch.object(
            spam_resolution_actions, "_spam_vote_operation_lock", asyncio.Lock(),
        )
        lock_patch.start()
        self.addCleanup(lock_patch.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = str(Path(directory.name) / "votes.sqlite3")
        with patch.object(database, "DATABASE_PATH", path):
            await database.initialize_db()
        self.repository = SpamVoteSessionRepository(path)
        self.bot = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=777)),
            delete_message=AsyncMock(),
            ban_chat_member=AsyncMock(),
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="administrator")),
        )
        self.message = SimpleNamespace(
            message_id=MESSAGE_ID,
            chat=SimpleNamespace(id=CHAT_ID, title="Group"),
        )

    async def start_vote(self):
        return await _start_vote_session_with_warning(
            bot=self.bot,
            message=self.message,
            vote_repository=self.repository,
            created_at=NOW,
            warning="Confirm spam?",
            author_telegram_user_id=42,
            author_display_name="Author",
            audit_sink=lambda event: None,
        )

    async def test_admin_resolution_blocks_lifecycle_and_preserves_verdict_and_vote(self):
        started = await self.start_vote()
        action_entered = asyncio.Event()
        finish_action = asyncio.Event()

        async def blocking_delete(**kwargs):
            action_entered.set()
            await finish_action.wait()

        self.bot.delete_message.side_effect = blocking_delete
        callback = SimpleNamespace(
            data=f"spam_vote:spam:{CHAT_ID}:{MESSAGE_ID}",
            from_user=SimpleNamespace(id=7),
            message=SimpleNamespace(chat=self.message.chat, message_id=777),
            answer=AsyncMock(),
        )
        self.repository.list_sessions_for_lifecycle = AsyncMock(
            wraps=self.repository.list_sessions_for_lifecycle,
        )
        vote_task = asyncio.create_task(process_spam_vote_callback(
            callback, self.bot, repository=self.repository,
            now=started.session.expires_at - timedelta(seconds=1),
        ))
        await asyncio.wait_for(action_entered.wait(), timeout=2)
        lifecycle_task = asyncio.create_task(run_spam_vote_lifecycle_once(
            bot=self.bot, vote_repository=self.repository,
            now=started.session.expires_at + timedelta(seconds=1),
        ))
        try:
            await asyncio.sleep(0)
            self.repository.list_sessions_for_lifecycle.assert_not_awaited()
        finally:
            finish_action.set()
            await asyncio.wait_for(asyncio.gather(vote_task, lifecycle_task), timeout=2)

        session = await self.repository.get_session(SESSION_KEY)
        self.assertEqual(session.status, "resolved_spam")
        self.assertEqual(session.resolution_action_status, "succeeded")
        self.assertEqual(session.votes.spam_count, 1)
        self.assertEqual(session.votes.voters[0].telegram_user_id, 7)
        self.bot.ban_chat_member.assert_awaited_once()

    async def test_concurrent_starts_publish_one_warning_and_create_one_session(self):
        send_entered = asyncio.Event()
        finish_send = asyncio.Event()

        async def blocking_send(**kwargs):
            send_entered.set()
            await finish_send.wait()
            return SimpleNamespace(message_id=777)

        self.bot.send_message.side_effect = blocking_send
        first = asyncio.create_task(self.start_vote())
        await asyncio.wait_for(send_entered.wait(), timeout=2)
        second = asyncio.create_task(self.start_vote())
        try:
            await asyncio.sleep(0)
            self.bot.send_message.assert_awaited_once()
        finally:
            finish_send.set()
            results = await asyncio.wait_for(asyncio.gather(first, second), timeout=2)

        self.bot.send_message.assert_awaited_once()
        self.assertEqual(results[0].action_status, "succeeded")
        self.assertEqual(results[1].action_status, "already_satisfied")
        self.assertEqual(len(await self.repository.list_active_sessions()), 1)

    async def test_cancellation_releases_lock_for_next_operation(self):
        entered = asyncio.Event()

        @spam_resolution_actions.serialize_spam_vote_operation
        async def operation(wait=False):
            entered.set()
            if wait:
                await asyncio.Event().wait()
            return "done"

        task = asyncio.create_task(operation(wait=True))
        await asyncio.wait_for(entered.wait(), timeout=2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(await asyncio.wait_for(operation(), timeout=2), "done")


if __name__ == "__main__":
    unittest.main()
