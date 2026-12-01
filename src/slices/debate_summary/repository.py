"""SQLite storage for published assessments and their claimable awards."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import aiosqlite

from src.config import DATABASE_PATH
from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
    credit_knowledge_crumbs,
)


@dataclass(frozen=True)
class DebateEntry:
    user_id: int
    name: str
    score: int
    reason: str
    message_ids: tuple[int, ...]


@dataclass(frozen=True)
class DebateParticipant:
    user_id: int
    name: str
    score: int
    reason: str
    award: int


@dataclass(frozen=True)
class DebateRun:
    id: int
    participants: tuple[DebateParticipant, ...]
    scores_sent: bool
    awards_sent: bool


@dataclass(frozen=True)
class ClaimResult:
    amount: int
    total_crumbs: int
    karma_gain: int
    already_claimed: bool


class DebateRepository:
    def __init__(self, database_path: str | None = None) -> None:
        self.database_path = database_path or DATABASE_PATH

    async def karma(self, chat_id: int, user_id: int) -> int:
        async with aiosqlite.connect(self.database_path) as db:
            return await _karma(db, chat_id, user_id)

    async def access(self, chat_id: int, user_id: int, is_admin: bool, utc_day: str) -> str:
        async with aiosqlite.connect(self.database_path) as db:
            return await _access(db, chat_id, user_id, is_admin, utc_day)

    async def save(
        self, chat_id: int, command_id: int, caller_id: int, is_admin: bool,
        utc_day: str, window_end: int, entries: list[DebateEntry],
    ) -> DebateRun | None:
        if not entries:
            raise ValueError("cannot save an empty debate")
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            existing = await _find_run(db, chat_id, command_id=command_id)
            if existing is not None:
                return existing
            if await _access(db, chat_id, caller_id, is_admin, utc_day) != "ok":
                return None
            cursor = await db.execute(
                "SELECT COALESCE(MAX(window_end), 0) FROM DebateRuns WHERE chat_id=?",
                (chat_id,),
            )
            last_boundary = (await cursor.fetchone())[0]
            cursor = await db.execute(
                """
                INSERT INTO DebateRuns(chat_id, command_id, caller_id, utc_day, window_end)
                VALUES (?, ?, ?, ?, ?)
                """,
                (chat_id, command_id, caller_id, utc_day, window_end),
            )
            run_id = cursor.lastrowid
            participants = []
            for entry in entries:
                fresh = sum(last_boundary < msg_id <= window_end for msg_id in set(entry.message_ids))
                award = max(0, entry.score) if fresh >= 2 else 0
                participants.append(DebateParticipant(
                    entry.user_id, entry.name, entry.score, entry.reason, award
                ))
                await db.execute(
                    """
                    INSERT INTO DebateParticipants(run_id, user_id, name, score, reason, award)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (run_id, entry.user_id, entry.name, entry.score, entry.reason, award),
                )
            await db.commit()
            return DebateRun(run_id, tuple(participants), False, False)

    async def get(self, chat_id: int, run_id: int) -> DebateRun | None:
        async with aiosqlite.connect(self.database_path) as db:
            return await _find_run(db, chat_id, run_id=run_id)

    async def get_by_command(self, chat_id: int, command_id: int) -> DebateRun | None:
        async with aiosqlite.connect(self.database_path) as db:
            return await _find_run(db, chat_id, command_id=command_id)

    async def get_unpublished(self, chat_id: int, caller_id: int) -> DebateRun | None:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                """
                SELECT id FROM DebateRuns WHERE chat_id=? AND caller_id=?
                  AND (scores_sent=0 OR awards_sent=0)
                ORDER BY id DESC LIMIT 1
                """,
                (chat_id, caller_id),
            )
            row = await cursor.fetchone()
            return await _find_run(db, chat_id, run_id=row[0]) if row else None

    async def mark_sent(self, chat_id: int, run_id: int, part: str) -> None:
        column = {"scores": "scores_sent", "awards": "awards_sent"}[part]
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                f"UPDATE DebateRuns SET {column}=1 WHERE chat_id=? AND id=?", (chat_id, run_id),
            )
            await db.commit()

    async def claim(self, chat_id: int, run_id: int, user_id: int) -> ClaimResult | None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute(
                """
                SELECT p.award, p.claimed FROM DebateParticipants p
                JOIN DebateRuns r ON r.id=p.run_id
                WHERE r.chat_id=? AND r.id=? AND p.user_id=?
                """,
                (chat_id, run_id, user_id),
            )
            row = await cursor.fetchone()
            if row is None or row[0] <= 0:
                return None
            if row[1]:
                cursor = await db.execute(
                    """SELECT knowledge_crumbs FROM GroupMembers
                       WHERE telegram_chat_id=? AND telegram_user_id=?""",
                    (chat_id, user_id),
                )
                member = await cursor.fetchone()
                return ClaimResult(0, member[0] if member else 0, 0, True)
            total, gain = await credit_knowledge_crumbs(
                db, chat_id=chat_id, user_id=user_id, amount=row[0],
                at=datetime.now(timezone.utc), event_prefix=f"debate:{run_id}",
            )
            await db.execute(
                "UPDATE DebateParticipants SET claimed=1 WHERE run_id=? AND user_id=?",
                (run_id, user_id),
            )
            await db.commit()
        return ClaimResult(row[0], total, gain, False)


async def _find_run(
    db: aiosqlite.Connection, chat_id: int, *, run_id: int | None = None,
    command_id: int | None = None,
) -> DebateRun | None:
    key, value = ("command_id", command_id) if command_id is not None else ("id", run_id)
    cursor = await db.execute(
        f"SELECT id, scores_sent, awards_sent FROM DebateRuns WHERE chat_id=? AND {key}=?",
        (chat_id, value),
    )
    row = await cursor.fetchone()
    if row is None:
        return None
    cursor = await db.execute(
        """
        SELECT user_id, name, score, reason, award FROM DebateParticipants
        WHERE run_id=? ORDER BY rowid
        """,
        (row[0],),
    )
    participants = tuple(DebateParticipant(*item) for item in await cursor.fetchall())
    return DebateRun(row[0], participants, bool(row[1]), bool(row[2]))


async def _karma(db: aiosqlite.Connection, chat_id: int, user_id: int) -> int:
    cursor = await db.execute(
        "SELECT karma FROM GroupMembers WHERE telegram_chat_id=? AND telegram_user_id=?",
        (chat_id, user_id),
    )
    row = await cursor.fetchone()
    return int(row[0] or 0) if row else 0


async def _access(
    db: aiosqlite.Connection, chat_id: int, user_id: int, is_admin: bool, utc_day: str,
) -> str:
    if is_admin:
        return "ok"
    if await _karma(db, chat_id, user_id) < 10:
        return "low_karma"
    cursor = await db.execute(
        "SELECT 1 FROM DebateRuns WHERE chat_id=? AND caller_id=? AND utc_day=? LIMIT 1",
        (chat_id, user_id, utc_day),
    )
    return "daily_limit" if await cursor.fetchone() else "ok"
