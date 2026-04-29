import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import aiosqlite

import src.config as config_module
import src.database.database as database_module
import src.handlers.conversation.settings as settings_module
from src.handlers.conversation.constants import (
    DEFAULT_INACTIVITY_TIMEOUT,
    DEFAULT_MESSAGE_PERIOD,
    DEFAULT_REDIRECTION_GROUP,
    DEFAULT_REPLIES_CAP,
)
from src.slices.admin_control.application.dto_mappers import (
    group_control_profile_from_current_settings,
)
from src.slices.conversation_assistant.application.dto_mappers import (
    conversation_session_from_current_settings,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECT_DB_PATHS = (
    PROJECT_ROOT / "db.sqlite3",
    PROJECT_ROOT / "src" / "db.sqlite3",
)
CHAT_ID = -1007654321000
CREATED_AT = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)


def file_snapshot(path: Path) -> tuple[bool, int | None, int | None]:
    if not path.exists():
        return (False, None, None)
    stat = path.stat()
    return (True, stat.st_size, stat.st_mtime_ns)


class DbCompatibilityMapperTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.project_db_before = {
            db_path: file_snapshot(db_path) for db_path in PROJECT_DB_PATHS
        }
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "compatibility.sqlite3")
        self.patchers = [
            patch.object(config_module, "DATABASE_PATH", self.db_path),
            patch.object(database_module, "DATABASE_PATH", self.db_path),
            patch.object(settings_module, "DATABASE_PATH", self.db_path),
        ]
        for patcher in self.patchers:
            patcher.start()

    async def asyncTearDown(self):
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp_dir.cleanup()
        self.assertEqual(
            self.project_db_before,
            {db_path: file_snapshot(db_path) for db_path in PROJECT_DB_PATHS},
        )

    async def test_legacy_schema_migrates_and_settings_feed_current_mappers(self):
        group_id = await self._create_legacy_database()

        self.assertEqual(database_module.DATABASE_PATH, self.db_path)
        self.assertEqual(settings_module.DATABASE_PATH, self.db_path)
        self.assertNotIn(
            Path(self.db_path).resolve(),
            {db_path.resolve() for db_path in PROJECT_DB_PATHS},
        )

        await database_module.initialize_db()
        await self._assert_migrated_columns()
        await self._assert_legacy_values_backfilled(group_id)

        await settings_module.set_conversation_status(group_id, False)
        await settings_module.set_role(group_id, "You summarize technical chats.")
        await settings_module.set_goal(group_id, "Keep decisions and next steps clear.")
        await settings_module.set_message_period(group_id, 7)
        await settings_module.set_inactivity_timeout(group_id, 90)
        await settings_module.set_replies_cap(group_id, 12)
        await settings_module.set_redirection_group(group_id, "SupportEscalations")

        current_settings = await settings_module.get_conversation_settings(group_id)
        role, goal = await settings_module.get_role_and_goal(group_id)
        mapper_input = {
            **current_settings,
            "telegram_chat_id": CHAT_ID,
            "role": role,
            "goal": goal,
        }

        self.assertEqual(
            current_settings,
            {
                "is_active": False,
                "message_count": 0,
                "message_period": 7,
                "inactivity_timeout": 90,
                "last_message_time": datetime(2026, 4, 29, 7, 15),
                "replies_cap": 12,
                "redirection_group": "@supportescalations",
            },
        )

        session = conversation_session_from_current_settings(
            mapper_input,
            created_at=CREATED_AT,
        )
        profile = group_control_profile_from_current_settings(
            mapper_input,
            created_at=CREATED_AT,
        )

        self.assertEqual(session.telegram_chat_id, CHAT_ID)
        self.assertEqual(session.assistant_status, "inactive")
        self.assertEqual(session.cadence.message_period, 7)
        self.assertEqual(session.cadence.inactivity_timeout_seconds, 90)
        self.assertEqual(session.role, "You summarize technical chats.")
        self.assertEqual(session.goal, "Keep decisions and next steps clear.")
        self.assertEqual(session.last_message_at, datetime(2026, 4, 29, 7, 15))
        self.assertEqual(profile.telegram_chat_id, CHAT_ID)
        self.assertEqual(profile.replies_cap, 12)
        self.assertEqual(profile.redirection_group, "@supportescalations")

    async def _create_legacy_database(self) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE Groups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_chat_id INTEGER UNIQUE NOT NULL
                );
                """
            )
            await db.execute(
                """
                CREATE TABLE AiConversationSettings (
                    group_id INTEGER PRIMARY KEY,
                    is_active BOOLEAN DEFAULT 0,
                    role TEXT DEFAULT 'You are a helpful assistant.',
                    message_count INTEGER DEFAULT 0,
                    last_message_time TIMESTAMP,
                    FOREIGN KEY (group_id) REFERENCES Groups (id)
                );
                """
            )
            cursor = await db.execute(
                "INSERT INTO Groups (telegram_chat_id) VALUES (?)",
                (CHAT_ID,),
            )
            group_id = cursor.lastrowid
            await db.execute(
                """
                INSERT INTO AiConversationSettings (
                    group_id,
                    is_active,
                    role,
                    message_count,
                    last_message_time
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    group_id,
                    1,
                    "Legacy role",
                    4,
                    "2026-04-29T07:15:00",
                ),
            )
            await db.commit()
            return group_id

    async def _assert_migrated_columns(self):
        async with aiosqlite.connect(self.db_path) as db:
            group_columns = await self._column_names(db, "Groups")
            settings_columns = await self._column_names(db, "AiConversationSettings")

        self.assertIn("is_conversation_active", group_columns)
        self.assertTrue(
            {
                "goal",
                "message_period",
                "inactivity_timeout",
                "replies_cap",
                "redirection_group",
            }.issubset(settings_columns)
        )

    async def _assert_legacy_values_backfilled(self, group_id: int):
        settings = await settings_module.get_conversation_settings(group_id)
        self.assertEqual(
            settings,
            {
                "is_active": True,
                "message_count": 4,
                "message_period": DEFAULT_MESSAGE_PERIOD,
                "inactivity_timeout": DEFAULT_INACTIVITY_TIMEOUT,
                "last_message_time": datetime(2026, 4, 29, 7, 15),
                "replies_cap": DEFAULT_REPLIES_CAP,
                "redirection_group": DEFAULT_REDIRECTION_GROUP,
            },
        )

        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT is_conversation_active FROM Groups WHERE id = ?",
                (group_id,),
            )
            row = await cursor.fetchone()
        self.assertEqual(row, (1,))

    async def _column_names(self, db: aiosqlite.Connection, table_name: str) -> set[str]:
        cursor = await db.execute(f"PRAGMA table_info({table_name});")
        return {row[1] for row in await cursor.fetchall()}


if __name__ == "__main__":
    unittest.main()
