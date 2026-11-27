"""SQLite repository for daily quizzes."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import aiosqlite

from src.config import DATABASE_PATH, QUIZ_VOTE_DURATION_MINUTES
from src.slices.daily_quiz.domain import (
    DailyQuizQuestion,
    DailyQuizSchedule,
    DailyQuizSession,
    KnowledgeAwardResult,
)

_SELECT_SESSIONS = """
    SELECT session_key, telegram_chat_id, quiz_message_id, created_at,
           closes_at, closed_at, status, question, options_json,
           correct_option_index, knowledge_text, poll_id
    FROM DailyQuizSessions
"""


class DailyQuizRepository:
    def __init__(self, database_path: str | None = None) -> None:
        self.database_path = database_path or DATABASE_PATH

    async def list_active_quiz_chats(self) -> list[tuple[int, str | None]]:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                """
                SELECT g.telegram_chat_id, s.daily_quiz_thematic
                FROM Groups g
                JOIN AiConversationSettings s ON s.group_id = g.id
                JOIN AllowedClientGroups a ON a.telegram_chat_id = g.telegram_chat_id
                WHERE s.is_active = 1
                  AND COALESCE(s.daily_quiz_enabled, 1) = 1
                ORDER BY g.telegram_chat_id
                """
            )
            rows = await cursor.fetchall()
        return [
            (
                int(row[0]),
                str(row[1]).strip()
                if row[1] is not None and str(row[1]).strip()
                else None,
            )
            for row in rows
        ]

    async def list_active_quiz_chat_ids(self) -> list[int]:
        return [chat_id for chat_id, _thematic in await self.list_active_quiz_chats()]

    async def is_scheduled_quiz_allowed(self, telegram_chat_id: int) -> bool:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                """
                SELECT 1
                FROM Groups g
                JOIN AiConversationSettings s ON s.group_id = g.id
                JOIN AllowedClientGroups a ON a.telegram_chat_id = g.telegram_chat_id
                WHERE g.telegram_chat_id = ?
                  AND s.is_active = 1
                  AND COALESCE(s.daily_quiz_enabled, 1) = 1
                """,
                (telegram_chat_id,),
            )
            return await cursor.fetchone() is not None

    async def get_group_quiz_settings(
        self,
        telegram_chat_id: int,
    ) -> tuple[bool, str | None, int]:
        try:
            async with aiosqlite.connect(self.database_path) as db:
                cursor = await db.execute(
                    """
                    SELECT COALESCE(s.daily_quiz_enabled, 1),
                           s.daily_quiz_thematic,
                           COALESCE(
                               s.daily_quiz_vote_time_minutes,
                               ?
                           )
                    FROM Groups g
                    JOIN AiConversationSettings s ON s.group_id = g.id
                    WHERE g.telegram_chat_id = ?
                    """,
                    (QUIZ_VOTE_DURATION_MINUTES, telegram_chat_id),
                )
                row = await cursor.fetchone()
        except aiosqlite.OperationalError as exc:
            if "no such table" in str(exc) or "no such column" in str(exc):
                return True, None, QUIZ_VOTE_DURATION_MINUTES
            raise
        if row is None:
            return True, None, QUIZ_VOTE_DURATION_MINUTES
        thematic = (
            str(row[1]).strip()
            if row[1] is not None and str(row[1]).strip()
            else None
        )
        vote_time = _coerce_vote_time_minutes(row[2])
        return bool(int(row[0])), thematic, vote_time

    async def get_group_quiz_pin_enabled(self, telegram_chat_id: int) -> bool:
        try:
            async with aiosqlite.connect(self.database_path) as db:
                cursor = await db.execute(
                    """
                    SELECT COALESCE(s.daily_quiz_pin_enabled, 1)
                    FROM Groups g
                    JOIN AiConversationSettings s ON s.group_id = g.id
                    WHERE g.telegram_chat_id = ?
                    """,
                    (telegram_chat_id,),
                )
                row = await cursor.fetchone()
        except aiosqlite.OperationalError as exc:
            if "no such table" in str(exc) or "no such column" in str(exc):
                return True
            raise
        if row is None:
            return True
        return bool(int(row[0]))

    async def set_group_quiz_enabled(
        self,
        *,
        group_id: int,
        enabled: bool,
    ) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                INSERT INTO AiConversationSettings (group_id, daily_quiz_enabled)
                VALUES (?, ?)
                ON CONFLICT(group_id) DO UPDATE SET
                    daily_quiz_enabled = excluded.daily_quiz_enabled
                """,
                (group_id, 1 if enabled else 0),
            )
            await db.commit()

    async def set_group_quiz_thematic(
        self,
        *,
        group_id: int,
        thematic: str,
    ) -> None:
        cleaned = " ".join(thematic.split()).strip()
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                INSERT INTO AiConversationSettings (group_id, daily_quiz_thematic)
                VALUES (?, ?)
                ON CONFLICT(group_id) DO UPDATE SET
                    daily_quiz_thematic = excluded.daily_quiz_thematic
                """,
                (group_id, cleaned or None),
            )
            await db.commit()

    async def set_group_quiz_vote_time_minutes(
        self,
        *,
        group_id: int,
        vote_time_minutes: int,
    ) -> None:
        vote_time = _coerce_vote_time_minutes(vote_time_minutes)
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                INSERT INTO AiConversationSettings (
                    group_id,
                    daily_quiz_vote_time_minutes
                )
                VALUES (?, ?)
                ON CONFLICT(group_id) DO UPDATE SET
                    daily_quiz_vote_time_minutes = excluded.daily_quiz_vote_time_minutes
                """,
                (group_id, vote_time),
            )
            await db.commit()

    async def set_group_quiz_pin_enabled(
        self,
        *,
        group_id: int,
        enabled: bool,
    ) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                INSERT INTO AiConversationSettings (group_id, daily_quiz_pin_enabled)
                VALUES (?, ?)
                ON CONFLICT(group_id) DO UPDATE SET
                    daily_quiz_pin_enabled = excluded.daily_quiz_pin_enabled
                """,
                (group_id, 1 if enabled else 0),
            )
            await db.commit()

    async def ensure_schedule(
        self,
        *,
        telegram_chat_id: int,
        quiz_date: str,
        scheduled_at: datetime,
        created_at: datetime,
    ) -> DailyQuizSchedule:
        async with aiosqlite.connect(self.database_path) as db:
            try:
                await db.execute("BEGIN IMMEDIATE")
                cursor = await db.execute(
                    """
                    SELECT id, telegram_chat_id, quiz_date, scheduled_at, status,
                           quiz_message_id, created_at
                    FROM DailyQuizSchedules
                    WHERE telegram_chat_id = ? AND quiz_date = ?
                    ORDER BY scheduled_at, id
                    LIMIT 1
                    """,
                    (telegram_chat_id, quiz_date),
                )
                row = await cursor.fetchone()
                if row is not None:
                    await db.commit()
                    return _schedule_from_row(row)

                cursor = await db.execute(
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
                        telegram_chat_id,
                        quiz_date,
                        _format_datetime(scheduled_at),
                        _format_datetime(created_at),
                    ),
                )
                schedule_id = int(cursor.lastrowid)
                cursor = await db.execute(
                    """
                    SELECT id, telegram_chat_id, quiz_date, scheduled_at, status,
                           quiz_message_id, created_at
                    FROM DailyQuizSchedules
                    WHERE id = ?
                    """,
                    (schedule_id,),
                )
                row = await cursor.fetchone()
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        schedule = _schedule_from_row(row) if row else None
        if schedule is None:
            raise RuntimeError("daily quiz schedule was not saved")
        return schedule

    async def get_schedule(
        self,
        telegram_chat_id: int,
        quiz_date: str,
    ) -> DailyQuizSchedule | None:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                """
                SELECT id, telegram_chat_id, quiz_date, scheduled_at, status,
                       quiz_message_id, created_at
                FROM DailyQuizSchedules
                WHERE telegram_chat_id = ? AND quiz_date = ?
                """,
                (telegram_chat_id, quiz_date),
            )
            row = await cursor.fetchone()
        return _schedule_from_row(row) if row else None

    async def list_due_schedules(self, now: datetime) -> list[DailyQuizSchedule]:
        utc_today = _format_datetime(now)[:10]
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                UPDATE DailyQuizSchedules SET status = 'skipped'
                WHERE status = 'planned' AND quiz_date < ?
                """,
                (utc_today,),
            )
            cursor = await db.execute(
                """
                SELECT DailyQuizSchedules.id,
                       DailyQuizSchedules.telegram_chat_id,
                       DailyQuizSchedules.quiz_date,
                       DailyQuizSchedules.scheduled_at,
                       DailyQuizSchedules.status,
                       DailyQuizSchedules.quiz_message_id,
                       DailyQuizSchedules.created_at
                FROM DailyQuizSchedules
                JOIN Groups g ON g.telegram_chat_id = DailyQuizSchedules.telegram_chat_id
                JOIN AiConversationSettings s ON s.group_id = g.id
                JOIN AllowedClientGroups a ON a.telegram_chat_id = g.telegram_chat_id
                WHERE DailyQuizSchedules.status = 'planned'
                  AND DailyQuizSchedules.quiz_date = ?
                  AND DailyQuizSchedules.scheduled_at <= ?
                  AND s.is_active = 1
                  AND COALESCE(s.daily_quiz_enabled, 1) = 1
                ORDER BY DailyQuizSchedules.scheduled_at,
                         DailyQuizSchedules.telegram_chat_id,
                         DailyQuizSchedules.id
                """,
                (utc_today, _format_datetime(now)),
            )
            rows = await cursor.fetchall()
            await db.commit()
        return [_schedule_from_row(row) for row in rows]

    async def claim_schedule_for_sending(
        self,
        schedule_id: int,
        *,
        now: datetime,
    ) -> DailyQuizSchedule | None:
        async with aiosqlite.connect(self.database_path) as db:
            try:
                await db.execute("BEGIN IMMEDIATE")
                cursor = await db.execute(
                    """
                    SELECT id, telegram_chat_id, quiz_date, scheduled_at, status,
                           quiz_message_id, created_at
                    FROM DailyQuizSchedules
                    WHERE id = ?
                    """,
                    (schedule_id,),
                )
                row = await cursor.fetchone()
                if row is None:
                    await db.rollback()
                    return None

                schedule = _schedule_from_row(row)
                if schedule.status != "planned":
                    await db.rollback()
                    return None
                utc_today = _format_datetime(now)[:10]
                if schedule.quiz_date < utc_today:
                    await db.execute(
                        "UPDATE DailyQuizSchedules SET status = 'skipped' WHERE id = ?",
                        (schedule.id,),
                    )
                    await db.commit()
                    return None
                if schedule.quiz_date != utc_today or schedule.scheduled_at > now:
                    await db.rollback()
                    return None

                cursor = await db.execute(
                    """
                    SELECT id
                    FROM DailyQuizSchedules
                    WHERE telegram_chat_id = ?
                      AND quiz_date = ?
                      AND id <> ?
                      AND status IN ('sending', 'sent', 'skipped')
                    LIMIT 1
                    """,
                    (schedule.telegram_chat_id, schedule.quiz_date, schedule.id),
                )
                if await cursor.fetchone() is not None:
                    await db.execute(
                        """
                        UPDATE DailyQuizSchedules
                        SET status = 'skipped'
                        WHERE id = ?
                        """,
                        (schedule.id,),
                    )
                    await db.commit()
                    return None

                scheduled_at = _format_datetime(schedule.scheduled_at)
                cursor = await db.execute(
                    """
                    SELECT id
                    FROM DailyQuizSchedules
                    WHERE telegram_chat_id = ?
                      AND quiz_date = ?
                      AND status = 'planned'
                      AND (
                          scheduled_at < ?
                          OR (scheduled_at = ? AND id < ?)
                      )
                    LIMIT 1
                    """,
                    (
                        schedule.telegram_chat_id,
                        schedule.quiz_date,
                        scheduled_at,
                        scheduled_at,
                        schedule.id,
                    ),
                )
                if await cursor.fetchone() is not None:
                    await db.execute(
                        """
                        UPDATE DailyQuizSchedules
                        SET status = 'skipped'
                        WHERE id = ?
                        """,
                        (schedule.id,),
                    )
                    await db.commit()
                    return None

                await db.execute(
                    """
                    UPDATE DailyQuizSchedules
                    SET status = 'sending'
                    WHERE id = ?
                    """,
                    (schedule.id,),
                )
                await db.commit()
                return schedule
            except Exception:
                await db.rollback()
                raise

    async def mark_schedule_sent(
        self,
        schedule_id: int,
        *,
        quiz_message_id: int,
    ) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                UPDATE DailyQuizSchedules
                SET status = 'sent', quiz_message_id = ?
                WHERE id = ?
                """,
                (quiz_message_id, schedule_id),
            )
            await db.commit()

    async def mark_schedule_skipped(self, schedule_id: int) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                "UPDATE DailyQuizSchedules SET status = 'skipped' WHERE id = ?",
                (schedule_id,),
            )
            await db.commit()

    async def create_session(
        self,
        *,
        session_key: str,
        telegram_chat_id: int,
        quiz_message_id: int,
        question: DailyQuizQuestion,
        created_at: datetime,
        closes_at: datetime,
        poll_id: str | None = None,
    ) -> DailyQuizSession:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                INSERT INTO DailyQuizSessions (
                    session_key,
                    telegram_chat_id,
                    quiz_message_id,
                    created_at,
                    closes_at,
                    status,
                    question,
                    options_json,
                    correct_option_index,
                    knowledge_text,
                    poll_id
                )
                SELECT ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?
                WHERE NOT EXISTS (SELECT 1 FROM DailyQuizSessions WHERE session_key = ?)
                """,
                (
                    session_key,
                    telegram_chat_id,
                    quiz_message_id,
                    _format_datetime(created_at),
                    _format_datetime(closes_at),
                    question.question,
                    json.dumps(list(question.options), ensure_ascii=False),
                    question.correct_option_index,
                    question.knowledge_text,
                    poll_id,
                    session_key,
                ),
            )
            await db.commit()
        session = await self.get_session(session_key)
        if session is None or session.poll_id != poll_id:
            raise RuntimeError("daily quiz session was not saved")
        return session

    async def get_session(self, session_key: str) -> DailyQuizSession | None:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                _SELECT_SESSIONS + "WHERE session_key = ?",
                (session_key,),
            )
            row = await cursor.fetchone()
        return _session_from_row(row) if row else None

    async def get_session_by_poll_id(self, poll_id: str) -> DailyQuizSession | None:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                _SELECT_SESSIONS + "WHERE poll_id = ?",
                (poll_id,),
            )
            row = await cursor.fetchone()
        return _session_from_row(row) if row else None

    async def list_expired_sessions(
        self,
        now: datetime,
        *,
        native_cutoff: datetime | None = None,
    ) -> list[DailyQuizSession]:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                _SELECT_SESSIONS + """
                WHERE status = 'active'
                  AND ((poll_id IS NULL AND closes_at <= ?)
                    OR (poll_id IS NOT NULL AND closes_at <= ?))
                ORDER BY closes_at
                """,
                (_format_datetime(now), _format_datetime(native_cutoff) if native_cutoff else None),
            )
            rows = await cursor.fetchall()
        return [_session_from_row(row) for row in rows]

    async def count_votes(self, session_key: str) -> int:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                "SELECT COUNT(*) FROM DailyQuizVotes WHERE session_key = ?",
                (session_key,),
            )
            row = await cursor.fetchone()
        return int(row[0])

    async def record_vote(
        self,
        *,
        session_key: str,
        voter_telegram_user_id: int,
        choice_index: int,
        voted_at: datetime,
        native_poll: bool = False,
    ) -> str:
        voted_at_text = _format_datetime(voted_at)
        async with aiosqlite.connect(self.database_path) as db:
            # Share a write lock with closing so a committed vote is included in awards.
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute(
                """
                SELECT status, poll_id, closes_at, options_json
                FROM DailyQuizSessions
                WHERE session_key = ?
                """,
                (session_key,),
            )
            session = await cursor.fetchone()
            if session is None or session[0] != "active":
                return "closed"
            if (session[1] is not None) != native_poll:
                return "invalid"
            if not native_poll and _parse_datetime(voted_at_text) >= _parse_datetime(session[2]):
                return "closed"
            if type(choice_index) is not int or not 0 <= choice_index < len(json.loads(session[3])):
                return "invalid"

            cursor = await db.execute(
                """
                INSERT INTO DailyQuizVotes (
                    session_key,
                    voter_telegram_user_id,
                    choice_index,
                    voted_at
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_key, voter_telegram_user_id) DO NOTHING
                """,
                (
                    session_key,
                    voter_telegram_user_id,
                    choice_index,
                    voted_at_text,
                ),
            )
            await db.commit()
        return "accepted" if cursor.rowcount else "duplicate"

    async def close_session_and_award(
        self,
        session_key: str,
        *,
        closed_at: datetime,
    ) -> KnowledgeAwardResult:
        async with aiosqlite.connect(self.database_path) as db:
            try:
                await db.execute("BEGIN IMMEDIATE")
                cursor = await db.execute(
                    """
                    SELECT correct_option_index, status, telegram_chat_id
                    FROM DailyQuizSessions
                    WHERE session_key = ?
                    """,
                    (session_key,),
                )
                session_row = await cursor.fetchone()
                if session_row is None or str(session_row[1]) != "active":
                    await db.rollback()
                    return KnowledgeAwardResult((), (), {})

                correct_option_index = int(session_row[0])
                telegram_chat_id = int(session_row[2])
                cursor = await db.execute(
                    """
                    SELECT voter_telegram_user_id
                    FROM DailyQuizVotes
                    WHERE session_key = ? AND choice_index = ?
                    ORDER BY voter_telegram_user_id
                    """,
                    (session_key, correct_option_index),
                )
                correct_user_ids = [int(row[0]) for row in await cursor.fetchall()]
                crumbs_by_user_id: dict[int, int] = {}
                karma_bonus_user_ids: list[int] = []
                now_text = _format_datetime(closed_at)

                for user_id in correct_user_ids:
                    legacy_crumbs = 0
                    try:
                        cursor = await db.execute(
                            """
                            SELECT crumbs
                            FROM KnowledgeCrumbs
                            WHERE telegram_user_id = ?
                            """,
                            (user_id,),
                        )
                        legacy_row = await cursor.fetchone()
                    except aiosqlite.OperationalError as exc:
                        if "no such table" not in str(exc):
                            raise
                        legacy_row = None
                    if legacy_row is not None:
                        legacy_crumbs = int(legacy_row[0] or 0)
                    await db.execute(
                        "INSERT OR IGNORE INTO Groups (telegram_chat_id) VALUES (?)",
                        (telegram_chat_id,),
                    )
                    await db.execute(
                        "INSERT OR IGNORE INTO Users (telegram_user_id) VALUES (?)",
                        (user_id,),
                    )
                    await db.execute(
                        """
                        INSERT INTO GroupMembers (
                            user_id,
                            group_id,
                            id,
                            member_state_key,
                            created_at,
                            updated_at,
                            telegram_chat_id,
                            telegram_user_id,
                            first_seen_at,
                            message_count,
                            was_seen_in_spam,
                            was_seen_in_profanity,
                            karma,
                            knowledge_crumbs,
                            is_admin,
                            is_privileged,
                            last_event_id
                        )
                        SELECT
                            u.id,
                            g.id,
                            ?,
                            ?,
                            ?,
                            ?,
                            ?,
                            ?,
                            ?,
                            0,
                            0,
                            0,
                            0,
                            ?,
                            0,
                            0,
                            NULL
                        FROM Users u, Groups g
                        WHERE u.telegram_user_id = ? AND g.telegram_chat_id = ?
                        ON CONFLICT(user_id, group_id) DO UPDATE SET
                            updated_at = excluded.updated_at,
                            telegram_chat_id = excluded.telegram_chat_id,
                            telegram_user_id = excluded.telegram_user_id,
                            knowledge_crumbs = GroupMembers.knowledge_crumbs + 1
                        """,
                        (
                            f"member-state:{telegram_chat_id}:{user_id}",
                            (
                                f"telegram-group:{telegram_chat_id}:"
                                f"user:{user_id}:member-state"
                            ),
                            now_text,
                            now_text,
                            telegram_chat_id,
                            user_id,
                            now_text,
                            legacy_crumbs + 1,
                            user_id,
                            telegram_chat_id,
                        ),
                    )
                    cursor = await db.execute(
                        """
                        SELECT knowledge_crumbs
                        FROM GroupMembers
                        WHERE telegram_chat_id = ?
                          AND telegram_user_id = ?
                        """,
                        (telegram_chat_id, user_id),
                    )
                    crumbs = int((await cursor.fetchone())[0])
                    crumbs_by_user_id[user_id] = crumbs
                    if crumbs % 10 == 0:
                        karma_bonus_user_ids.append(user_id)
                        await db.execute(
                            """
                            UPDATE GroupMembers
                            SET karma = karma + 1,
                                updated_at = ?,
                                last_event_id = ?
                            WHERE telegram_chat_id = ?
                              AND telegram_user_id = ?
                            """,
                            (
                                now_text,
                                f"daily-quiz:{session_key}:crumb:{crumbs}",
                                telegram_chat_id,
                                user_id,
                            ),
                        )

                await db.execute(
                    """
                    UPDATE DailyQuizSessions
                    SET status = 'closed', closed_at = ?
                    WHERE session_key = ?
                    """,
                    (now_text, session_key),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return KnowledgeAwardResult(
            awarded_user_ids=tuple(correct_user_ids),
            karma_bonus_user_ids=tuple(karma_bonus_user_ids),
            crumbs_by_user_id=crumbs_by_user_id,
        )

    async def get_knowledge_crumbs(
        self,
        telegram_chat_id: int | set[int],
        user_ids: set[int] | None = None,
    ) -> dict[int, int]:
        if user_ids is None:
            user_ids = set(telegram_chat_id)
            telegram_chat_id = 0
        if not user_ids:
            return {}
        placeholders = ",".join("?" for _ in user_ids)
        try:
            async with aiosqlite.connect(self.database_path) as db:
                if telegram_chat_id:
                    cursor = await db.execute(
                        f"""
                        SELECT telegram_user_id, knowledge_crumbs
                        FROM GroupMembers
                        WHERE telegram_chat_id = ?
                          AND telegram_user_id IN ({placeholders})
                        """,
                        (telegram_chat_id, *tuple(sorted(user_ids))),
                    )
                else:
                    cursor = await db.execute(
                        f"""
                        SELECT telegram_user_id, MAX(knowledge_crumbs)
                        FROM GroupMembers
                        WHERE telegram_user_id IN ({placeholders})
                        GROUP BY telegram_user_id
                        """,
                        tuple(sorted(user_ids)),
                    )
                rows = await cursor.fetchall()
        except aiosqlite.OperationalError as exc:
            if "no such table" in str(exc):
                return {}
            raise
        return {int(row[0]): int(row[1]) for row in rows}


def _schedule_from_row(row: tuple[object, ...]) -> DailyQuizSchedule:
    return DailyQuizSchedule(
        id=int(row[0]),
        telegram_chat_id=int(row[1]),
        quiz_date=str(row[2]),
        scheduled_at=_parse_datetime(row[3]),
        status=str(row[4]),
        quiz_message_id=int(row[5]) if row[5] is not None else None,
        created_at=_parse_datetime(row[6]),
    )


def _session_from_row(row: tuple[object, ...]) -> DailyQuizSession:
    return DailyQuizSession(
        session_key=str(row[0]),
        telegram_chat_id=int(row[1]),
        quiz_message_id=int(row[2]),
        created_at=_parse_datetime(row[3]),
        closes_at=_parse_datetime(row[4]),
        closed_at=_parse_datetime(row[5]) if row[5] is not None else None,
        status=str(row[6]),
        poll_id=str(row[11]) if row[11] is not None else None,
        question=DailyQuizQuestion(
            question=str(row[7]),
            options=tuple(json.loads(str(row[8]))),
            correct_option_index=int(row[9]),
            knowledge_text=str(row[10]),
        ),
    )


def _coerce_vote_time_minutes(value: object) -> int:
    try:
        minutes = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("daily quiz vote time must be an integer") from exc
    if not 1 <= minutes <= 300:
        raise ValueError("daily quiz vote time must be between 1 and 300 minutes")
    return minutes


def _format_datetime(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _parse_datetime(value: object) -> datetime:
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


__all__ = ["DailyQuizRepository"]
