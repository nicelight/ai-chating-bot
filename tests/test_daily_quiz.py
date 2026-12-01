import json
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

import src.config as config_module
import src.database.database as database_module
import src.slices.daily_quiz.application.question_generator as question_generator_module
import src.slices.daily_quiz.infrastructure.quiz_repository as quiz_repo_module
from src.database.database import initialize_db
from src.handlers.daily_quiz.callbacks import (
    process_daily_quiz_callback,
    process_daily_quiz_poll_answer,
    process_daily_quiz_poll_closed,
)
from src.infrastructure.openai_api import OpenAIProviderError
from src.infrastructure.telegram.quiz import make_quiz_callback_data, quiz_session_key
from src.slices.daily_quiz.application.jobs import run_daily_quiz_once, send_daily_quiz_now
from src.slices.daily_quiz.application.question_generator import (
    generate_daily_quiz_question,
)
from src.slices.daily_quiz.domain import DailyQuizQuestion
from src.slices.daily_quiz.infrastructure.quiz_repository import DailyQuizRepository


CHAT_ID = -1001234567890
NOW = datetime(2026, 5, 17, 9, 0, tzinfo=timezone.utc)


class FakeBot:
    def __init__(self):
        self.sent_messages = []
        self.sent_polls = []
        self.edited_reply_markup = []
        self.edited_texts = []
        self.pinned_messages = []
        self.unpinned_messages = []
        self.next_message_id = 700
        self.members = {}
        self.pin_error = None
        self.unpin_error = None

    async def send_message(self, chat_id, text, **kwargs):
        self.sent_messages.append((chat_id, text, kwargs))
        self.next_message_id += 1
        return SimpleNamespace(message_id=self.next_message_id)

    async def send_poll(self, chat_id, **kwargs):
        self.sent_polls.append((chat_id, kwargs))
        self.next_message_id += 1
        return SimpleNamespace(
            message_id=self.next_message_id,
            date=NOW,
            poll=SimpleNamespace(
                id=f"poll-{self.next_message_id}",
                close_date=NOW + timedelta(seconds=kwargs["open_period"]),
            ),
        )

    async def edit_message_reply_markup(self, **kwargs):
        self.edited_reply_markup.append(kwargs)

    async def edit_message_text(self, **kwargs):
        self.edited_texts.append(kwargs)

    async def pin_chat_message(self, **kwargs):
        if self.pin_error is not None:
            raise self.pin_error
        self.pinned_messages.append(kwargs)

    async def unpin_chat_message(self, **kwargs):
        if self.unpin_error is not None:
            raise self.unpin_error
        self.unpinned_messages.append(kwargs)

    async def get_chat_member(self, chat_id, user_id):
        user = self.members.get(
            user_id,
            SimpleNamespace(id=user_id, username=None, full_name=f"User {user_id}"),
        )
        return SimpleNamespace(user=user)


class FakeCallback:
    def __init__(self, *, data, user_id=42, message_id=701):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id, is_bot=False)
        self.message = SimpleNamespace(
            message_id=message_id,
            chat=SimpleNamespace(id=CHAT_ID),
        )
        self.answers = []

    async def answer(self, **kwargs):
        self.answers.append(kwargs)


def quiz_question():
    return DailyQuizQuestion(
        question="Почему вход ОУ с JFET-транзисторами может сильнее плыть после мойки платы?",
        options=(
            "Из-за токов утечки по загрязненной поверхности",
            "Из-за снижения теплового шума резисторов",
            "Из-за насыщения выходного каскада",
            "Из-за роста емкости питания",
            "Из-за уменьшения паразитной индуктивности дорожек",
        ),
        correct_option_index=0,
        knowledge_text="Для высокоомных входов токи утечки по плате могут стать частью схемы.",
    )


class DailyQuizTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "quiz.sqlite3")
        self.patchers = [
            patch.object(config_module, "DATABASE_PATH", self.db_path),
            patch.object(database_module, "DATABASE_PATH", self.db_path),
            patch.object(quiz_repo_module, "DATABASE_PATH", self.db_path),
        ]
        for patcher in self.patchers:
            patcher.start()
        await initialize_db()
        self.repo = DailyQuizRepository(self.db_path)

    async def asyncTearDown(self):
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp_dir.cleanup()

    async def allow_active_group(
        self,
        *,
        quiz_enabled=True,
        thematic=None,
        vote_time_minutes=None,
        pin_enabled=True,
    ):
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO Groups (telegram_chat_id, is_conversation_active) VALUES (?, 1)",
                (CHAT_ID,),
            )
            group_id = cursor.lastrowid
            await db.execute(
                """
                INSERT INTO AiConversationSettings (
                    group_id,
                    is_active,
                    daily_quiz_enabled,
                    daily_quiz_thematic,
                    daily_quiz_vote_time_minutes,
                    daily_quiz_pin_enabled
                )
                VALUES (?, 1, ?, ?, ?, ?)
                """,
                (
                    group_id,
                    1 if quiz_enabled else 0,
                    thematic,
                    vote_time_minutes,
                    1 if pin_enabled else 0,
                ),
            )
            await db.execute(
                """
                INSERT INTO AllowedClientGroups (
                    telegram_chat_id,
                    title,
                    username,
                    added_by_user_id,
                    added_at
                )
                VALUES (?, 'Group', NULL, 1, ?)
                """,
                (CHAT_ID, NOW.isoformat()),
            )
            await db.commit()

    async def create_session(self, *, message_id=701, closes_at=None):
        session_key = quiz_session_key(CHAT_ID, message_id)
        return await self.repo.create_session(
            session_key=session_key,
            telegram_chat_id=CHAT_ID,
            quiz_message_id=message_id,
            question=quiz_question(),
            created_at=NOW,
            closes_at=closes_at or NOW + timedelta(minutes=10),
        )

    async def test_run_once_sends_due_quiz_for_active_allowed_group(self):
        await self.allow_active_group(
            thematic="измерения малых токов",
            vote_time_minutes=7,
        )
        await self.repo.ensure_schedule(
            telegram_chat_id=CHAT_ID,
            quiz_date=NOW.date().isoformat(),
            scheduled_at=NOW,
            created_at=NOW,
        )
        bot = FakeBot()

        async def generator(**kwargs):
            self.assertEqual(kwargs["thematic"], "измерения малых токов")
            return quiz_question()

        await run_daily_quiz_once(
            bot,
            repository=self.repo,
            question_generator=generator,
            now=NOW,
        )

        self.assertEqual(len(bot.sent_polls), 1)
        chat_id, poll = bot.sent_polls[0]
        self.assertEqual(chat_id, CHAT_ID)
        self.assertEqual(poll["question"], quiz_question().question)
        self.assertEqual(tuple(option.text for option in poll["options"]), quiz_question().options)
        self.assertEqual(poll["type"], "quiz")
        self.assertFalse(poll["is_anonymous"])
        self.assertFalse(poll["allows_revoting"])
        self.assertTrue(poll["hide_results_until_closes"])
        self.assertEqual(poll["correct_option_ids"], [0])
        self.assertEqual(poll["open_period"], 7 * 60)
        self.assertEqual(bot.edited_reply_markup, [])
        self.assertEqual(
            bot.pinned_messages,
            [
                {
                    "chat_id": CHAT_ID,
                    "message_id": 701,
                    "disable_notification": True,
                }
            ],
        )
        session = await self.repo.get_session(quiz_session_key(CHAT_ID, 701))
        self.assertIsNotNone(session)
        self.assertEqual(session.closes_at, NOW + timedelta(minutes=7))
        self.assertEqual(session.poll_id, "poll-701")
        self.assertEqual(await self.repo.get_session_by_poll_id("poll-701"), session)

    async def test_run_once_sends_one_quiz_for_duplicate_legacy_schedules(self):
        await self.allow_active_group()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DROP TABLE DailyQuizSchedules")
            await db.execute(
                """
                CREATE TABLE DailyQuizSchedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_chat_id INTEGER NOT NULL,
                    quiz_date TEXT NOT NULL,
                    scheduled_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    quiz_message_id INTEGER,
                    created_at TEXT NOT NULL
                )
                """
            )
            for minutes_ago in (2, 1):
                await db.execute(
                    """
                    INSERT INTO DailyQuizSchedules (
                        telegram_chat_id,
                        quiz_date,
                        scheduled_at,
                        status,
                        created_at
                    )
                    VALUES (?, ?, ?, 'planned', ?)
                    """,
                    (
                        CHAT_ID,
                        NOW.date().isoformat(),
                        (NOW - timedelta(minutes=minutes_ago)).isoformat(),
                        NOW.isoformat(),
                    ),
                )
            await db.commit()
        bot = FakeBot()
        question_generator = AsyncMock(return_value=quiz_question())

        await run_daily_quiz_once(
            bot,
            repository=self.repo,
            question_generator=question_generator,
            now=NOW,
        )

        self.assertEqual(len(bot.sent_polls), 1)
        question_generator.assert_awaited_once()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """
                SELECT status, COUNT(*)
                FROM DailyQuizSchedules
                WHERE telegram_chat_id = ? AND quiz_date = ?
                GROUP BY status
                """,
                (CHAT_ID, NOW.date().isoformat()),
            )
            statuses = {str(row[0]): int(row[1]) for row in await cursor.fetchall()}
            cursor = await db.execute(
                """
                SELECT COUNT(*)
                FROM DailyQuizSessions
                WHERE telegram_chat_id = ?
                """,
                (CHAT_ID,),
            )
            session_count = int((await cursor.fetchone())[0])
        self.assertEqual(statuses, {"sent": 1, "skipped": 1})
        self.assertEqual(session_count, 1)

    async def test_pin_failure_does_not_skip_quiz(self):
        await self.allow_active_group()
        await self.repo.ensure_schedule(
            telegram_chat_id=CHAT_ID,
            quiz_date=NOW.date().isoformat(),
            scheduled_at=NOW,
            created_at=NOW,
        )
        bot = FakeBot()
        bot.pin_error = RuntimeError("not enough rights")

        await run_daily_quiz_once(
            bot,
            repository=self.repo,
            question_generator=AsyncMock(return_value=quiz_question()),
            now=NOW,
        )

        self.assertEqual(len(bot.sent_polls), 1)
        self.assertEqual(bot.pinned_messages, [])
        session = await self.repo.get_session(quiz_session_key(CHAT_ID, 701))
        self.assertIsNotNone(session)

    async def test_pin_disabled_does_not_pin_quiz(self):
        await self.allow_active_group(pin_enabled=False)
        await self.repo.ensure_schedule(
            telegram_chat_id=CHAT_ID,
            quiz_date=NOW.date().isoformat(),
            scheduled_at=NOW,
            created_at=NOW,
        )
        bot = FakeBot()

        await run_daily_quiz_once(
            bot,
            repository=self.repo,
            question_generator=AsyncMock(return_value=quiz_question()),
            now=NOW,
        )

        self.assertEqual(len(bot.sent_polls), 1)
        self.assertEqual(bot.pinned_messages, [])
        session = await self.repo.get_session(quiz_session_key(CHAT_ID, 701))
        self.assertIsNotNone(session)

    async def test_disabled_victorina_group_is_not_scheduled(self):
        await self.allow_active_group(quiz_enabled=False)

        await run_daily_quiz_once(
            FakeBot(),
            repository=self.repo,
            question_generator=AsyncMock(return_value=quiz_question()),
            now=NOW,
        )

        self.assertEqual(await self.repo.list_active_quiz_chat_ids(), [])

    async def test_quiz_callback_rejects_second_vote(self):
        session = await self.create_session()
        callback = FakeCallback(
            data=make_quiz_callback_data(session.session_key, 1),
        )

        first = await process_daily_quiz_callback(
            callback,
            repository=self.repo,
            now=NOW + timedelta(minutes=1),
        )
        callback.data = make_quiz_callback_data(session.session_key, 0)
        second = await process_daily_quiz_callback(
            callback,
            repository=self.repo,
            now=NOW + timedelta(minutes=2),
        )

        self.assertEqual(first, "accepted")
        self.assertEqual(second, "duplicate")
        self.assertEqual(
            [answer["text"] for answer in callback.answers],
            ["Ответ принят", "Вы уже выбрали ответ"],
        )
        self.assertTrue(callback.answers[1]["show_alert"])

    async def test_ask_path_sends_immediate_quiz_with_thematic(self):
        await self.allow_active_group(thematic="фильтры питания", vote_time_minutes=3)
        bot = FakeBot()

        async def generator(**kwargs):
            self.assertEqual(kwargs["thematic"], "фильтры питания")
            return quiz_question()

        session = await send_daily_quiz_now(
            bot,
            telegram_chat_id=CHAT_ID,
            repository=self.repo,
            question_generator=generator,
            now=NOW,
        )

        self.assertEqual(session.telegram_chat_id, CHAT_ID)
        self.assertEqual(session.closes_at, NOW + timedelta(minutes=3))
        self.assertEqual(len(bot.sent_polls), 1)

    async def test_close_awards_crumbs_and_every_tenth_adds_karma(self):
        session = await self.create_session(closes_at=NOW)
        await self.repo.record_vote(
            session_key=session.session_key,
            voter_telegram_user_id=42,
            choice_index=0,
            voted_at=NOW - timedelta(seconds=1),
        )
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO KnowledgeCrumbs (telegram_user_id, crumbs, updated_at)
                VALUES (42, 9, ?)
                """,
                (NOW.isoformat(),),
            )
            await db.commit()

        result = await self.repo.close_session_and_award(
            session.session_key,
            closed_at=NOW + timedelta(minutes=10),
        )

        self.assertEqual(result.awarded_user_ids, (42,))
        self.assertEqual(result.karma_bonus_user_ids, (42,))
        self.assertEqual(result.crumbs_by_user_id[42], 10)
        crumbs = await self.repo.get_knowledge_crumbs({42})
        self.assertEqual(crumbs[42], 10)

    async def test_run_once_closes_quiz_with_winner_names(self):
        session = await self.create_session(closes_at=NOW)
        await self.repo.record_vote(
            session_key=session.session_key,
            voter_telegram_user_id=42,
            choice_index=0,
            voted_at=NOW - timedelta(seconds=1),
        )
        await self.repo.record_vote(
            session_key=session.session_key,
            voter_telegram_user_id=43,
            choice_index=1,
            voted_at=NOW - timedelta(seconds=1),
        )
        bot = FakeBot()
        bot.members[42] = SimpleNamespace(
            id=42,
            username="winner",
            full_name="Winner Name",
        )

        await run_daily_quiz_once(bot, repository=self.repo, now=NOW)

        self.assertEqual(len(bot.edited_texts), 1)
        self.assertIn("Крупицу знаний получили: @winner.", bot.edited_texts[0]["text"])
        self.assertEqual(
            bot.unpinned_messages,
            [{"chat_id": CHAT_ID, "message_id": 701}],
        )

    async def test_native_poll_awards_once_and_preserves_first_vote(self):
        await self.allow_active_group(vote_time_minutes=3)
        bot = FakeBot()
        bot.members[42] = SimpleNamespace(id=42, username="winner", full_name="Winner Name")
        session = await send_daily_quiz_now(
            bot,
            telegram_chat_id=CHAT_ID,
            repository=self.repo,
            question_generator=AsyncMock(return_value=quiz_question()),
            now=NOW,
        )
        closed = SimpleNamespace(id=session.poll_id, is_closed=True, total_voter_count=2)

        async def vote(user_id, options, *, poll_id=session.poll_id):
            voter = SimpleNamespace(id=user_id, is_bot=False)
            answer = SimpleNamespace(poll_id=poll_id, user=voter, voter_chat=None, option_ids=options)
            await process_daily_quiz_poll_answer(answer, repository=self.repo, now=session.closes_at)

        await vote(40, [0], poll_id="unrelated-poll")
        await vote(41, [])
        await vote(42, [0])
        await vote(42, [1])
        await vote(43, [1])
        await vote(44, [0, 1])
        await vote(45, [20])
        await process_daily_quiz_poll_closed(closed, bot, repository=self.repo, now=session.closes_at)
        await vote(46, [0])
        await process_daily_quiz_poll_closed(closed, bot, repository=self.repo, now=session.closes_at)

        saved = await self.repo.get_session_by_poll_id(session.poll_id)
        self.assertEqual(saved.status, "closed")
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT voter_telegram_user_id, choice_index FROM DailyQuizVotes "
                "WHERE session_key = ? ORDER BY voter_telegram_user_id", (session.session_key,),
            )
            self.assertEqual(await cursor.fetchall(), [(42, 0), (43, 1)])
        crumbs = await self.repo.get_knowledge_crumbs(CHAT_ID, {42, 43})
        self.assertEqual(crumbs.get(42), 1)
        self.assertEqual(crumbs.get(43, 0), 0)
        self.assertEqual(bot.edited_texts, [])
        self.assertEqual(len(bot.sent_messages), 1)
        chat_id, text, kwargs = bot.sent_messages[0]
        self.assertEqual(chat_id, CHAT_ID)
        self.assertIn("Крупицу знаний получили: @winner.", text)
        self.assertEqual(kwargs["reply_parameters"].message_id, session.quiz_message_id)

    async def test_legacy_callback_rejects_closed_between_lookup_and_insert(self):
        session = await self.create_session()
        callback = FakeCallback(data=make_quiz_callback_data(session.session_key, 0))
        record_vote = self.repo.record_vote

        async def close_before_recording(**kwargs):
            await self.repo.close_session_and_award(session.session_key, closed_at=session.closes_at)
            return await record_vote(**kwargs)

        with patch.object(self.repo, "record_vote", side_effect=close_before_recording):
            await process_daily_quiz_callback(callback, repository=self.repo, now=NOW)

        self.assertEqual(callback.answers[0]["text"], "Голосование уже закрыто")
        self.assertTrue(callback.answers[0]["show_alert"])

    async def test_expired_native_poll_waits_for_closure_or_fallback(self):
        session = await self.repo.create_session(
            session_key=quiz_session_key(CHAT_ID, 701),
            telegram_chat_id=CHAT_ID,
            quiz_message_id=701,
            question=quiz_question(),
            created_at=NOW,
            closes_at=NOW + timedelta(minutes=3),
            poll_id="poll-701",
        )
        bot = FakeBot()

        await process_daily_quiz_poll_closed(
            SimpleNamespace(id=session.poll_id, is_closed=True, total_voter_count=1),
            bot,
            repository=self.repo,
            now=session.closes_at,
        )
        await run_daily_quiz_once(bot, repository=self.repo, now=session.closes_at)
        self.assertEqual((await self.repo.get_session_by_poll_id(session.poll_id)).status, "active")
        self.assertEqual(bot.sent_messages, [])

        await process_daily_quiz_poll_answer(
            SimpleNamespace(
                poll_id=session.poll_id,
                user=SimpleNamespace(id=42, is_bot=False),
                voter_chat=None,
                option_ids=[0],
            ),
            repository=self.repo,
            now=session.closes_at + timedelta(seconds=1),
        )
        await run_daily_quiz_once(
            bot, repository=self.repo, now=session.closes_at + timedelta(minutes=10)
        )
        self.assertEqual((await self.repo.get_session_by_poll_id(session.poll_id)).status, "closed")
        self.assertEqual(await self.repo.get_knowledge_crumbs(CHAT_ID, {42}), {42: 1})
        self.assertEqual(len(bot.sent_messages), 1)


class QuestionGeneratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_question_generator_uses_neutral_prompt_and_three_options(self):
        payload = {
            "question": "Какой вывод следует из условия?",
            "options": ["A", "B", "C"],
            "correct_option_index": 2,
            "knowledge_text": "Короткое объяснение.",
        }

        with patch.object(
            question_generator_module,
            "get_chat_completion",
            AsyncMock(return_value=json.dumps(payload)),
        ) as completion:
            question = await generate_daily_quiz_question()

        kwargs = completion.await_args.kwargs
        self.assertNotIn("электрон", kwargs["system_prompt"].lower())
        self.assertIn("2–3 вариантами ответа", kwargs["content"])
        self.assertIn("любую тему", kwargs["content"])
        self.assertEqual(len(question.options), 3)
        self.assertEqual(question.correct_option_index, 2)

    async def test_question_generator_adds_thematic_to_content_only(self):
        payload = {
            "question": "Какой режим работы корректен?",
            "options": ["A", "B", "C"],
            "correct_option_index": 0,
            "knowledge_text": "Короткое объяснение.",
        }

        with patch.object(
            question_generator_module,
            "get_chat_completion",
            AsyncMock(return_value=json.dumps(payload)),
        ) as completion:
            await generate_daily_quiz_question(thematic="Arduino таймеры")

        kwargs = completion.await_args.kwargs
        self.assertNotIn("Arduino таймеры", kwargs["system_prompt"])
        self.assertIn("Тематика сегодняшнего вопроса: Arduino таймеры", kwargs["content"])

    async def test_question_generator_rejects_legacy_four_option_payload(self):
        payload = {
            "question": "Какой режим работы корректен?",
            "options": ["A", "B", "C", "D"],
            "correct_option_index": 0,
            "knowledge_text": "Короткое объяснение.",
        }

        with patch.object(
            question_generator_module,
            "get_chat_completion",
            AsyncMock(return_value=json.dumps(payload)),
        ):
            with self.assertRaises(OpenAIProviderError):
                await generate_daily_quiz_question()


if __name__ == "__main__":
    unittest.main()
