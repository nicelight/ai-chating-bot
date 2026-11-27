import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite

os.environ.setdefault("BOT_TOKEN", "test-bot-token")
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key")

import src.database.database as database_module
from src.slices.daily_quiz.application import jobs
from src.infrastructure.telegram.quiz import quiz_session_key
from src.slices.daily_quiz.domain import DailyQuizQuestion
from src.slices.daily_quiz.infrastructure.quiz_repository import DailyQuizRepository


CHAT_ID = -1001234567890
NOW = datetime(2026, 5, 17, 9, 0, tzinfo=timezone.utc)
QUESTION = DailyQuizQuestion("Question?", ("A", "B", "C", "D", "E"), 0, "Explanation")


class DailyQuizActivationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = str(Path(self.temp_dir.name) / "quiz.sqlite3")
        with patch.object(database_module, "DATABASE_PATH", self.db_path):
            await database_module.initialize_db()
        self.repo = DailyQuizRepository(self.db_path)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO Groups (telegram_chat_id, is_conversation_active) VALUES (?, 1)",
                (CHAT_ID,),
            )
            await db.execute(
                "INSERT INTO AiConversationSettings (group_id, is_active) "
                "SELECT id, 1 FROM Groups WHERE telegram_chat_id = ?",
                (CHAT_ID,),
            )
            await db.commit()
        await self.repo.ensure_schedule(
            telegram_chat_id=CHAT_ID,
            quiz_date=NOW.date().isoformat(),
            scheduled_at=NOW,
            created_at=NOW,
        )
        self.bot = AsyncMock()
        self.bot.send_poll.return_value = SimpleNamespace(
            message_id=701, date=NOW, poll=SimpleNamespace(id="poll-701", close_date=None)
        )

    async def reset_group(self):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("UPDATE Groups SET is_conversation_active = 1")
            await db.execute(
                "UPDATE AiConversationSettings SET is_active = 1, daily_quiz_enabled = 1"
            )
            await db.execute(
                "INSERT OR IGNORE INTO AllowedClientGroups "
                "(telegram_chat_id, added_by_user_id, added_at) VALUES (?, 1, ?)",
                (CHAT_ID, NOW.isoformat()),
            )
            await db.execute("UPDATE DailyQuizSchedules SET status = 'planned'")
            await db.commit()
        self.bot.reset_mock()

    async def disable_group(self, reason):
        async with aiosqlite.connect(self.db_path) as db:
            if reason == "stopconv":
                await db.execute("UPDATE AiConversationSettings SET is_active = 0")
                await db.execute("UPDATE Groups SET is_conversation_active = 0")
            elif reason == "authorization":
                await db.execute("DELETE FROM AllowedClientGroups")
            else:
                await db.execute("UPDATE AiConversationSettings SET daily_quiz_enabled = 0")
            await db.commit()

    async def test_due_schedule_requires_current_eligibility(self):
        for reason in ("stopconv", "authorization", "quiz_disabled"):
            with self.subTest(reason=reason):
                await self.reset_group()
                await self.disable_group(reason)
                generator = AsyncMock(return_value=QUESTION)
                self.assertEqual(await self.repo.list_due_schedules(NOW), [])
                await jobs.run_daily_quiz_once(
                    self.bot, repository=self.repo, question_generator=generator, now=NOW
                )
                generator.assert_not_awaited()
                self.bot.send_poll.assert_not_awaited()

    async def test_disable_after_claim_prevents_generation(self):
        original_claim = self.repo.claim_schedule_for_sending
        for reason in ("stopconv", "authorization", "quiz_disabled"):
            with self.subTest(reason=reason):
                await self.reset_group()

                async def claim_then_disable(*args, **kwargs):
                    result = await original_claim(*args, **kwargs)
                    await self.disable_group(reason)
                    return result

                generator = AsyncMock(return_value=QUESTION)
                with patch.object(self.repo, "claim_schedule_for_sending", claim_then_disable):
                    await jobs.run_daily_quiz_once(
                        self.bot, repository=self.repo, question_generator=generator, now=NOW
                    )
                generator.assert_not_awaited()
                self.bot.send_poll.assert_not_awaited()
                schedule = await self.repo.get_schedule(CHAT_ID, NOW.date().isoformat())
                self.assertEqual(schedule.status, "skipped")

    async def test_disable_during_generation_prevents_publication(self):
        for reason in ("stopconv", "authorization", "quiz_disabled"):
            with self.subTest(reason=reason):
                await self.reset_group()

                async def generate_then_disable(**kwargs):
                    await self.disable_group(reason)
                    return QUESTION

                generator = AsyncMock(side_effect=generate_then_disable)
                await jobs.run_daily_quiz_once(
                    self.bot, repository=self.repo, question_generator=generator, now=NOW
                )
                generator.assert_awaited_once()
                self.bot.send_poll.assert_not_awaited()
                schedule = await self.repo.get_schedule(CHAT_ID, NOW.date().isoformat())
                self.assertEqual(schedule.status, "skipped")

    async def test_database_errors_after_claim_surface_without_republishing(self):
        for message in ("database is locked", "no such table: AiConversationSettings"):
            with self.subTest(message=message):
                await self.reset_group()
                error = aiosqlite.OperationalError(message)
                with patch.object(self.repo, "get_group_quiz_settings", AsyncMock(side_effect=error)):
                    with self.assertRaises(aiosqlite.OperationalError):
                        await jobs.run_daily_quiz_once(self.bot, repository=self.repo, now=NOW)
                schedule = await self.repo.get_schedule(CHAT_ID, NOW.date().isoformat())
                self.assertEqual(schedule.status, "sending")
                self.bot.send_poll.assert_not_awaited()

    async def test_restart_skips_yesterday_and_publishes_only_today(self):
        await self.reset_group()
        yesterday = NOW - timedelta(days=1)
        await self.repo.ensure_schedule(
            telegram_chat_id=CHAT_ID,
            quiz_date=yesterday.date().isoformat(),
            scheduled_at=yesterday,
            created_at=yesterday,
        )
        generator = AsyncMock(return_value=QUESTION)
        await jobs.run_daily_quiz_once(
            self.bot, repository=self.repo, question_generator=generator, now=NOW
        )
        generator.assert_awaited_once()
        self.bot.send_poll.assert_awaited_once()
        old_schedule = await self.repo.get_schedule(CHAT_ID, yesterday.date().isoformat())
        today_schedule = await self.repo.get_schedule(CHAT_ID, NOW.date().isoformat())
        self.assertEqual(old_schedule.status, "skipped")
        self.assertEqual(today_schedule.status, "sent")

    async def test_direct_claim_rejects_old_date_and_marks_it_skipped(self):
        yesterday = NOW - timedelta(days=1)
        schedule = await self.repo.ensure_schedule(
            telegram_chat_id=CHAT_ID,
            quiz_date=yesterday.date().isoformat(),
            scheduled_at=yesterday,
            created_at=yesterday,
        )
        self.assertIsNone(await self.repo.claim_schedule_for_sending(schedule.id, now=NOW))
        saved = await self.repo.get_schedule(CHAT_ID, yesterday.date().isoformat())
        self.assertEqual(saved.status, "skipped")

    async def test_schedule_date_uses_utc_and_future_dates_are_not_claimable(self):
        await self.reset_group()
        local_now = NOW.astimezone(timezone(timedelta(hours=-12)))
        due = await self.repo.list_due_schedules(local_now)
        self.assertEqual([schedule.quiz_date for schedule in due], [NOW.date().isoformat()])
        tomorrow = NOW + timedelta(days=1)
        future = await self.repo.ensure_schedule(
            telegram_chat_id=CHAT_ID,
            quiz_date=tomorrow.date().isoformat(),
            scheduled_at=NOW,
            created_at=NOW,
        )
        self.assertIsNone(await self.repo.claim_schedule_for_sending(future.id, now=local_now))
        saved = await self.repo.get_schedule(CHAT_ID, tomorrow.date().isoformat())
        self.assertEqual(saved.status, "planned")

    async def test_concurrent_duplicate_votes_keep_first_stored_answer(self):
        key = quiz_session_key(CHAT_ID, 701)
        await self.repo.create_session(
            session_key=key,
            telegram_chat_id=CHAT_ID,
            quiz_message_id=701,
            question=QUESTION,
            created_at=NOW,
            closes_at=NOW + timedelta(minutes=10),
        )
        outcomes = await asyncio.gather(*(
            self.repo.record_vote(
                session_key=key, voter_telegram_user_id=42, choice_index=choice, voted_at=NOW
            )
            for choice in (0, 1)
        ))
        self.assertCountEqual(outcomes, ["accepted", "duplicate"])
        first_choice = outcomes.index("accepted")
        outcome = await self.repo.record_vote(
            session_key=key, voter_telegram_user_id=42, choice_index=4, voted_at=NOW
        )
        self.assertEqual(outcome, "duplicate")
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT choice_index FROM DailyQuizVotes WHERE session_key = ? "
                "AND voter_telegram_user_id = 42", (key,)
            )
            self.assertEqual(await cursor.fetchall(), [(first_choice,)])


class DailyQuizBackgroundResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def test_transient_database_error_waits_then_runs_next_iteration(self):
        errors = [
            aiosqlite.OperationalError(message)
            for message in (
                "database is locked",
                "database is busy",
                "database table is locked",
                "database schema is locked",
            )
        ]
        for code in (5, 6, 261, 262):
            error = aiosqlite.OperationalError("busy/locked error with a result code")
            error.sqlite_errorcode = code
            errors.append(error)
        for error in errors:
            with self.subTest(error=str(error), code=getattr(error, "sqlite_errorcode", None)):
                sleep = AsyncMock(side_effect=[None, asyncio.CancelledError()])
                with patch.object(jobs, "run_daily_quiz_once", AsyncMock(side_effect=[error, None])) as run:
                    with self.assertLogs(jobs.logger, level="WARNING"):
                        with self.assertRaises(asyncio.CancelledError):
                            await jobs.run_daily_quiz_background_jobs(
                                object(), repository=object(), sleep=sleep, check_interval_seconds=17
                            )
                self.assertEqual(run.await_count, 2)
                self.assertEqual([call.args for call in sleep.await_args_list], [(17,), (17,)])

    async def test_permanent_and_programming_errors_are_not_retried(self):
        code_error = aiosqlite.OperationalError("database is locked")
        code_error.sqlite_errorcode = 1
        for error in (
            aiosqlite.OperationalError("no such table: DailyQuizSchedules"),
            aiosqlite.OperationalError("disk I/O error"),
            RuntimeError("unexpected failure"),
            code_error,
        ):
            with self.subTest(error=repr(error)):
                sleep = AsyncMock()
                with patch.object(jobs, "run_daily_quiz_once", AsyncMock(side_effect=error)) as run:
                    with self.assertRaises(type(error)) as raised:
                        await jobs.run_daily_quiz_background_jobs(
                            object(), repository=object(), sleep=sleep
                        )
                self.assertIs(raised.exception, error)
                run.assert_awaited_once()
                sleep.assert_not_awaited()

    async def test_cancellation_during_iteration_propagates_without_sleep(self):
        sleep = AsyncMock()
        with patch.object(jobs, "run_daily_quiz_once", AsyncMock(side_effect=asyncio.CancelledError())):
            with self.assertRaises(asyncio.CancelledError):
                await jobs.run_daily_quiz_background_jobs(object(), repository=object(), sleep=sleep)
        sleep.assert_not_awaited()
