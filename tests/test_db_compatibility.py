import asyncio
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import aiosqlite

import src.config as config_module
import src.database.database as database_module
import src.handlers.conversation.settings as settings_module
import src.utils.group_display as group_display_module
from src.handlers.conversation.constants import (
    DEFAULT_INACTIVITY_TIMEOUT,
    DEFAULT_MESSAGE_PERIOD,
    DEFAULT_REPLIES_CAP,
    DEFAULT_SPAM_AUTO_BAN_THRESHOLD,
    DEFAULT_SPAM_VOTE_THRESHOLD,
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
USER_ID = 123456789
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
            patch.object(group_display_module.config, "DATABASE_PATH", self.db_path),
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
        await self._assert_assistant_call_limit_helpers_reset_on_new_day(group_id)

        await settings_module.set_conversation_status(group_id, False)
        await settings_module.set_role(group_id, "You summarize technical chats.")
        await settings_module.set_goal(group_id, "Keep decisions and next steps clear.")
        await settings_module.set_message_period(group_id, 7)
        await settings_module.set_inactivity_timeout(group_id, 90)
        await settings_module.set_replies_cap(group_id, 12)
        await settings_module.set_redirection_group(group_id, "SupportEscalations")
        await settings_module.set_moderation_censure_enabled(group_id, False)
        await settings_module.set_moderation_rules_message_url(
            group_id,
            "https://t.me/group/123",
        )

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
                "auto_ban_report_enabled": True,
                "spam_vote_threshold": DEFAULT_SPAM_VOTE_THRESHOLD,
                "spam_auto_ban_threshold": DEFAULT_SPAM_AUTO_BAN_THRESHOLD,
                "moderation_censure_enabled": False,
                "moderation_rules_message_url": "https://t.me/group/123",
                "multi_agent_enabled": False,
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
        self.assertIs(profile.moderation_censure_enabled, False)
        self.assertEqual(profile.moderation_rules_message_url, "https://t.me/group/123")
        self.assertEqual(
            await settings_module.get_configured_redirection_group(group_id),
            "@supportescalations",
        )

    async def test_assistant_call_limit_counts_direct_replies_and_name_triggers_together(self):
        await database_module.initialize_db()
        group_id = await settings_module.get_or_create_group(CHAT_ID)
        now = datetime(2026, 5, 9, 10, 0, tzinfo=timezone.utc)

        for index in range(10):
            result = await settings_module.record_assistant_call(
                group_id,
                USER_ID,
                max_calls=10,
                call_type="direct_reply_to_bot" if index % 2 == 0 else "name_trigger",
                now=now,
            )
            self.assertTrue(result["allowed"])
            self.assertTrue(result["did_record"])
            self.assertEqual(result["assistant_call_count"], index + 1)

        blocked = await settings_module.record_assistant_call(
            group_id,
            USER_ID,
            max_calls=10,
            call_type="name_trigger",
            now=now,
        )
        self.assertFalse(blocked["allowed"])
        self.assertFalse(blocked["did_record"])
        self.assertEqual(blocked["assistant_call_count"], 10)
        self.assertTrue(blocked["is_locked_out"])

    async def test_auto_ban_report_enabled_round_trips_false(self):
        await database_module.initialize_db()
        group_id = await settings_module.get_or_create_group(CHAT_ID)

        await settings_module.set_auto_ban_report_enabled(group_id, False)

        settings = await settings_module.get_conversation_settings(group_id)
        self.assertIs(settings["auto_ban_report_enabled"], False)

    async def test_multi_agent_mode_migrates_false_and_persists_across_initialization(self):
        group_id = await self._create_legacy_database()
        await database_module.initialize_db()
        self.assertFalse((await settings_module.get_conversation_settings(group_id))["multi_agent_enabled"])
        await settings_module.set_multi_agent_enabled(group_id, True)
        await database_module.initialize_db()
        current = await settings_module.get_conversation_settings(group_id)
        self.assertTrue(current["multi_agent_enabled"])
        profile = group_control_profile_from_current_settings(current, telegram_chat_id=CHAT_ID)
        self.assertTrue(profile.multi_agent_enabled)
        await settings_module.set_multi_agent_enabled(group_id, False)
        self.assertFalse((await settings_module.get_conversation_settings(group_id))["multi_agent_enabled"])

    async def test_moderation_censure_enabled_round_trips_false(self):
        await database_module.initialize_db()
        group_id = await settings_module.get_or_create_group(CHAT_ID)

        settings = await settings_module.get_conversation_settings(group_id)
        self.assertIs(settings["moderation_censure_enabled"], True)

        await settings_module.set_moderation_censure_enabled(group_id, False)

        settings = await settings_module.get_conversation_settings(group_id)
        self.assertIs(settings["moderation_censure_enabled"], False)

    async def test_spam_thresholds_round_trip(self):
        await database_module.initialize_db()
        group_id = await settings_module.get_or_create_group(CHAT_ID)

        await settings_module.set_spam_vote_threshold(group_id, 0.3)
        await settings_module.set_spam_auto_ban_threshold(group_id, 0.8)

        settings = await settings_module.get_conversation_settings(group_id)
        self.assertEqual(settings["spam_vote_threshold"], 0.3)
        self.assertEqual(settings["spam_auto_ban_threshold"], 0.8)

    async def test_known_user_username_round_trips_for_local_resolution(self):
        await database_module.initialize_db()

        await settings_module.remember_telegram_user(
            SimpleNamespace(id=USER_ID, username="TargetUser", is_bot=False)
        )

        self.assertEqual(
            await settings_module.resolve_telegram_user_id_by_username("@targetuser"),
            USER_ID,
        )
        self.assertEqual(
            await settings_module.resolve_telegram_user_id_by_username("TargetUser"),
            USER_ID,
        )
        self.assertIsNone(
            await settings_module.resolve_telegram_user_id_by_username("@unknown_user")
        )

    async def test_allowed_client_group_round_trips(self):
        await database_module.initialize_db()

        self.assertFalse(await settings_module.is_client_group_allowed(CHAT_ID))

        await settings_module.add_allowed_client_group(
            CHAT_ID,
            title="Client Group",
            username="Client_Group",
            added_by_user_id=USER_ID,
        )

        self.assertTrue(await settings_module.is_client_group_allowed(CHAT_ID))
        async with aiosqlite.connect(self.db_path) as db:
            row = await (
                await db.execute(
                    """
                    SELECT title, username, added_by_user_id
                    FROM AllowedClientGroups
                    WHERE telegram_chat_id = ?
                    """,
                    (CHAT_ID,),
                )
            ).fetchone()

        self.assertEqual(row, ("Client Group", "@client_group", USER_ID))

    async def test_allowed_client_group_check_fails_closed_without_table(self):
        self.assertFalse(await settings_module.is_client_group_allowed(CHAT_ID))

    async def test_numeric_group_display_name_resolves_from_allowed_group_title(self):
        await database_module.initialize_db()
        await settings_module.add_allowed_client_group(
            CHAT_ID,
            title="ARDUINO [RU]",
            username=None,
            added_by_user_id=USER_ID,
        )

        self.assertEqual(
            await group_display_module.resolve_group_display_name(str(CHAT_ID)),
            "ARDUINO [RU]",
        )

    async def test_numeric_group_display_name_falls_back_when_group_is_unknown(self):
        await database_module.initialize_db()

        self.assertEqual(
            await group_display_module.resolve_group_display_name(str(CHAT_ID)),
            str(CHAT_ID),
        )

    async def test_legacy_reputation_copies_once_to_arduino_group_members(self):
        arduino_chat_id = -1007654321555
        other_chat_id = -1007654321666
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
                CREATE TABLE Users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_user_id INTEGER UNIQUE NOT NULL
                );
                """
            )
            await db.execute(
                """
                CREATE TABLE GroupMembers (
                    user_id INTEGER NOT NULL,
                    group_id INTEGER NOT NULL,
                    karma INTEGER DEFAULT 0,
                    PRIMARY KEY (user_id, group_id)
                );
                """
            )
            await db.execute(
                """
                CREATE TABLE AllowedClientGroups (
                    telegram_chat_id INTEGER PRIMARY KEY,
                    title TEXT,
                    username TEXT,
                    added_by_user_id INTEGER NOT NULL,
                    added_at TEXT NOT NULL
                );
                """
            )
            await db.execute(
                """
                CREATE TABLE ParticipantReputations (
                    id TEXT PRIMARY KEY,
                    reputation_key TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT,
                    actor_type TEXT NOT NULL,
                    actor_telegram_user_id INTEGER NOT NULL,
                    actor_display_name TEXT,
                    telegram_user_id INTEGER NOT NULL,
                    karma INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    last_event_id TEXT
                );
                """
            )
            cursor = await db.execute(
                "INSERT INTO Groups (telegram_chat_id) VALUES (?)",
                (arduino_chat_id,),
            )
            arduino_group_id = cursor.lastrowid
            await db.execute(
                "INSERT INTO Groups (telegram_chat_id) VALUES (?)",
                (other_chat_id,),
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
                VALUES (?, 'ARDUINO [RU]', NULL, 1, ?),
                       (?, 'Other Group', NULL, 1, ?)
                """,
                (
                    arduino_chat_id,
                    CREATED_AT.isoformat(),
                    other_chat_id,
                    CREATED_AT.isoformat(),
                ),
            )
            cursor = await db.execute(
                "INSERT INTO Users (telegram_user_id) VALUES (1002)"
            )
            existing_user_id = cursor.lastrowid
            await db.execute(
                """
                INSERT INTO GroupMembers (user_id, group_id, karma)
                VALUES (?, ?, 99)
                """,
                (existing_user_id, arduino_group_id),
            )
            for user_id, karma in ((1001, 5), (1002, -3), (1003, 0)):
                await db.execute(
                    """
                    INSERT INTO ParticipantReputations (
                        id,
                        reputation_key,
                        created_at,
                        updated_at,
                        actor_type,
                        actor_telegram_user_id,
                        actor_display_name,
                        telegram_user_id,
                        karma,
                        source,
                        last_event_id
                    )
                    VALUES (?, ?, ?, ?, 'telegram_user', ?, ?, ?, ?, 'migration', ?)
                    """,
                    (
                        f"reputation:{user_id}",
                        f"telegram-user:{user_id}:reputation",
                        CREATED_AT.isoformat(),
                        CREATED_AT.isoformat(),
                        user_id,
                        f"User {user_id}",
                        user_id,
                        karma,
                        f"legacy-event:{user_id}",
                    ),
                )
            await db.commit()

        await database_module.initialize_db()
        await database_module.initialize_db()

        async with aiosqlite.connect(self.db_path) as db:
            rows = await (
                await db.execute(
                    """
                    SELECT gm.telegram_chat_id, gm.telegram_user_id, gm.karma
                    FROM GroupMembers AS gm
                    ORDER BY gm.telegram_chat_id, gm.telegram_user_id
                    """
                )
            ).fetchall()
            marker_count = (
                await (
                    await db.execute(
                        """
                        SELECT COUNT(*)
                        FROM RuntimeMigrations
                        WHERE name = 'legacy_participant_reputation_to_arduino_group_members'
                        """
                    )
                ).fetchone()
            )[0]

        self.assertEqual(
            rows,
            [
                (arduino_chat_id, 1001, 5),
                (arduino_chat_id, 1002, 99),
            ],
        )
        self.assertEqual(marker_count, 1)

    async def test_assistant_call_limit_ignores_calls_older_than_two_hours(self):
        await database_module.initialize_db()
        group_id = await settings_module.get_or_create_group(CHAT_ID)
        old_call_at = datetime(2026, 5, 9, 10, 0, tzinfo=timezone.utc)

        recorded = await settings_module.record_assistant_call(
            group_id,
            USER_ID,
            max_calls=1,
            call_type="direct_reply_to_bot",
            now=old_call_at,
        )
        self.assertTrue(recorded["allowed"])

        allowed = await settings_module.check_assistant_call_allowed(
            group_id,
            USER_ID,
            max_calls=1,
            now=datetime(2026, 5, 9, 12, 1, tzinfo=timezone.utc),
        )
        self.assertTrue(allowed["allowed"])
        self.assertEqual(allowed["assistant_call_count"], 0)
        self.assertFalse(allowed["is_locked_out"])

    async def test_assistant_call_limit_lockout_until_next_calendar_day_start(self):
        await database_module.initialize_db()
        group_id = await settings_module.get_or_create_group(CHAT_ID)
        now = datetime(2026, 5, 9, 23, 59, 30, tzinfo=timezone.utc)

        first = await settings_module.record_assistant_call(
            group_id,
            USER_ID,
            max_calls=1,
            call_type="direct_reply_to_bot",
            now=now,
        )
        self.assertTrue(first["allowed"])

        blocked = await settings_module.record_assistant_call(
            group_id,
            USER_ID,
            max_calls=1,
            call_type="name_trigger",
            now=now,
        )
        self.assertFalse(blocked["allowed"])
        self.assertEqual(
            blocked["lockout_until"],
            datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc),
        )

    async def test_assistant_call_limit_concurrent_records_are_serialized(self):
        await database_module.initialize_db()
        group_id = await settings_module.get_or_create_group(CHAT_ID)
        now = datetime(2026, 5, 9, 10, 0, tzinfo=timezone.utc)

        first, second = await asyncio.gather(
            settings_module.record_assistant_call(
                group_id,
                USER_ID,
                max_calls=1,
                call_type="direct_reply_to_bot",
                now=now,
            ),
            settings_module.record_assistant_call(
                group_id,
                USER_ID,
                max_calls=1,
                call_type="name_trigger",
                now=now,
            ),
        )

        results = [first, second]
        self.assertEqual([result["allowed"] for result in results].count(True), 1)
        self.assertEqual([result["allowed"] for result in results].count(False), 1)
        self.assertEqual([result["did_record"] for result in results].count(True), 1)

    async def test_legacy_assistant_call_limit_table_without_timestamp_columns_migrates(self):
        group_id = await self._create_legacy_database()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE AssistantCallLimits (
                    group_id INTEGER NOT NULL,
                    telegram_user_id INTEGER NOT NULL,
                    window_started_at TEXT,
                    assistant_call_count INTEGER NOT NULL DEFAULT 0,
                    lockout_until TEXT
                );
                """
            )
            await db.execute(
                """
                INSERT INTO AssistantCallLimits (
                    group_id,
                    telegram_user_id,
                    window_started_at,
                    assistant_call_count,
                    lockout_until
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    group_id,
                    USER_ID,
                    "2026-05-09T10:00:00+00:00",
                    10,
                    "2026-05-10T00:00:00+00:00",
                ),
            )
            await db.commit()

        await database_module.initialize_db()

        async with aiosqlite.connect(self.db_path) as db:
            columns = await self._column_names(db, "AssistantCallLimits")
            cursor = await db.execute(
                """
                SELECT group_id, telegram_user_id, call_type, created_at, lockout_until
                FROM AssistantCallLimits
                """
            )
            row = await cursor.fetchone()

        self.assertNotIn("window_started_at", columns)
        self.assertNotIn("assistant_call_count", columns)
        self.assertEqual(
            row,
            (
                group_id,
                USER_ID,
                "legacy_window",
                "2026-05-09T10:00:00+00:00",
                "2026-05-10T00:00:00+00:00",
            ),
        )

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
            table_names = await self._table_names(db)

        self.assertIn("is_conversation_active", group_columns)
        self.assertIn("AssistantCallLimits", table_names)
        self.assertTrue(
            {
                "goal",
                "message_period",
                "inactivity_timeout",
                "replies_cap",
                "redirection_group",
                "auto_ban_report_enabled",
                "spam_vote_threshold",
                "spam_auto_ban_threshold",
                "moderation_censure_enabled",
                "moderation_rules_message_url",
                "daily_quiz_enabled",
                "daily_quiz_thematic",
                "daily_quiz_vote_time_minutes",
                "daily_quiz_pin_enabled",
                "multi_agent_enabled",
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
                "redirection_group": None,
                "auto_ban_report_enabled": True,
                "spam_vote_threshold": DEFAULT_SPAM_VOTE_THRESHOLD,
                "spam_auto_ban_threshold": DEFAULT_SPAM_AUTO_BAN_THRESHOLD,
                "moderation_censure_enabled": True,
                "moderation_rules_message_url": None,
                "multi_agent_enabled": False,
            },
        )

        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT is_conversation_active FROM Groups WHERE id = ?",
                (group_id,),
            )
            row = await cursor.fetchone()
        self.assertEqual(row, (1,))
        self.assertIsNone(await settings_module.get_configured_redirection_group(group_id))

    async def _assert_assistant_call_limit_helpers_reset_on_new_day(self, group_id: int):
        first_call_at = datetime(2026, 4, 29, 23, 30, tzinfo=timezone.utc)
        second_call_at = datetime(2026, 4, 29, 23, 45, tzinfo=timezone.utc)
        next_day_at = datetime(2026, 4, 30, 0, 5, tzinfo=timezone.utc)

        first = await settings_module.record_assistant_call(
            group_id,
            USER_ID,
            max_calls=2,
            now=first_call_at,
        )
        self.assertTrue(first["allowed"])
        self.assertTrue(first["did_record"])
        self.assertEqual(first["assistant_call_count"], 1)
        self.assertFalse(first["is_locked_out"])

        second = await settings_module.record_assistant_call(
            group_id,
            USER_ID,
            max_calls=2,
            now=second_call_at,
        )
        self.assertTrue(second["allowed"])
        self.assertFalse(second["is_locked_out"])
        self.assertEqual(second["assistant_call_count"], 2)

        blocked = await settings_module.check_assistant_call_allowed(
            group_id,
            USER_ID,
            max_calls=2,
            now=datetime(2026, 4, 29, 23, 50, tzinfo=timezone.utc),
        )
        self.assertFalse(blocked["allowed"])
        self.assertTrue(blocked["is_locked_out"])

        allowed_next_day = await settings_module.check_assistant_call_allowed(
            group_id,
            USER_ID,
            max_calls=2,
            now=next_day_at,
        )
        self.assertTrue(allowed_next_day["allowed"])
        self.assertFalse(allowed_next_day["is_locked_out"])
        self.assertEqual(allowed_next_day["assistant_call_count"], 0)

    async def _column_names(self, db: aiosqlite.Connection, table_name: str) -> set[str]:
        cursor = await db.execute(f"PRAGMA table_info({table_name});")
        return {row[1] for row in await cursor.fetchall()}

    async def _table_names(self, db: aiosqlite.Connection) -> set[str]:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table';"
        )
        return {row[0] for row in await cursor.fetchall()}


if __name__ == "__main__":
    unittest.main()
