import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite

os.environ.setdefault("BOT_TOKEN", "test-bot-token")
os.environ.setdefault("VOIDAI_API_KEY", "test-voidai-key")

import src.config as config_module
import src.database.database as database_module
import src.slices.daily_quiz.infrastructure.quiz_repository as quiz_repo_module
from src.database.database import initialize_db
from src.handlers.daily_quiz.callbacks import process_daily_quiz_callback
from src.infrastructure.telegram.quiz import make_quiz_callback_data, quiz_session_key
from src.slices.daily_quiz.application.jobs import run_daily_quiz_once, send_daily_quiz_now
from src.slices.daily_quiz.domain import DailyQuizQuestion
from src.slices.daily_quiz.infrastructure.quiz_repository import DailyQuizRepository


CHAT_ID = -1001234567890
NOW = datetime(2026, 5, 17, 9, 0, tzinfo=timezone.utc)


class FakeBot:
    def __init__(self):
        self.sent_messages = []
        self.edited_reply_markup = []
        self.edited_texts = []
        self.next_message_id = 700

    async def send_message(self, chat_id, text, **kwargs):
        self.sent_messages.append((chat_id, text, kwargs))
        self.next_message_id += 1
        return SimpleNamespace(message_id=self.next_message_id)

    async def edit_message_reply_markup(self, **kwargs):
        self.edited_reply_markup.append(kwargs)

    async def edit_message_text(self, **kwargs):
        self.edited_texts.append(kwargs)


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

    async def allow_active_group(self, *, quiz_enabled=True, thematic=None):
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
                    daily_quiz_thematic
                )
                VALUES (?, 1, ?, ?)
                """,
                (group_id, 1 if quiz_enabled else 0, thematic),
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
        await self.allow_active_group(thematic="измерения малых токов")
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

        self.assertEqual(len(bot.sent_messages), 1)
        self.assertIn("Ежедневная викторина по электронике", bot.sent_messages[0][1])
        self.assertEqual(len(bot.edited_reply_markup), 1)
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

    async def test_quiz_callback_records_and_changes_vote(self):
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
        self.assertEqual(second, "changed")
        self.assertEqual(
            [answer["text"] for answer in callback.answers],
            ["Ответ принят", "Ответ обновлен"],
        )

    async def test_ask_path_sends_immediate_quiz_with_thematic(self):
        await self.allow_active_group(thematic="фильтры питания")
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
        self.assertEqual(len(bot.sent_messages), 1)

    async def test_close_awards_crumbs_and_every_tenth_adds_karma(self):
        session = await self.create_session(closes_at=NOW)
        await self.repo.record_vote(
            session_key=session.session_key,
            voter_telegram_user_id=42,
            choice_index=0,
            voted_at=NOW,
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


if __name__ == "__main__":
    unittest.main()
