from __future__ import annotations

from datetime import datetime, timedelta

import aiosqlite

from src.config import DATABASE_PATH
from src.contracts import (
    SpamVote,
    SpamVoteSession,
)
from src.slices.anti_spam.application.spam_vote_sessions import (
    SpamVoteSessionResult,
    resolve_spam_vote_session_by_privileged_vote,
    resolve_spam_vote_session,
)
from src.slices.anti_spam.infrastructure.spam_vote_mapping import (
    format_datetime,
    format_optional_datetime,
    session_from_row,
    session_values,
    vote_from_row,
    vote_values,
)
from src.slices.anti_spam.infrastructure.spam_vote_sql import (
    SELECT_SESSION_SQL,
    SELECT_VOTES_SQL,
    UPDATE_SESSION_RESOLUTION_SQL,
    UPSERT_SESSION_SQL,
    UPSERT_VOTE_SQL,
)

_PENDING_ACTION_CLAIM_PREFIX = "pending-action-claim:"
_PENDING_ACTION_CLAIM_TTL = timedelta(minutes=5)


class SpamVoteSessionRepository:
    def __init__(self, database_path: str | None = None) -> None:
        self.database_path = database_path or DATABASE_PATH

    async def save_session(self, session: SpamVoteSession) -> SpamVoteSession:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute("PRAGMA foreign_keys = ON;")
            await db.execute(
                UPSERT_SESSION_SQL,
                session_values(session),
            )
            await db.execute(
                "DELETE FROM SpamVotes WHERE vote_session_key = ?",
                (session.vote_session_key,),
            )
            for vote in session.votes.voters:
                await _upsert_vote(db, session.vote_session_key, vote)
            await db.commit()
        saved = await self.get_session(session.vote_session_key)
        if saved is None:
            raise RuntimeError("spam vote session was not saved")
        return saved

    async def get_session(self, vote_session_key: str) -> SpamVoteSession | None:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                SELECT_SESSION_SQL + " WHERE vote_session_key = ?",
                (vote_session_key,),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            votes = await _fetch_votes(db, vote_session_key)
        return _session_from_row(row, votes)

    async def list_active_sessions(
        self, now: datetime | None = None
    ) -> list[SpamVoteSession]:
        sql = SELECT_SESSION_SQL + " WHERE status = ?"
        params: tuple[object, ...] = ("active",)
        if now is not None:
            sql += " AND expires_at > ?"
            params = ("active", format_datetime(now))
        sql += " ORDER BY created_at"

        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            sessions = []
            for row in rows:
                vote_session_key = str(row[1])
                sessions.append(
                    _session_from_row(row, await _fetch_votes(db, vote_session_key))
                )
        return sessions

    async def list_sessions_for_lifecycle(
        self, now: datetime | None = None
    ) -> list[SpamVoteSession]:
        del now
        sql = (
            SELECT_SESSION_SQL
            + """
            WHERE status = ?
               OR (
                    status IN (?, ?, ?)
                    AND resolution_action_status = ?
                    AND (
                        failure_error_code IS NULL
                        OR failure_error_code LIKE ?
                    )
               )
            ORDER BY created_at
            """
        )
        params: tuple[object, ...] = (
            "active",
            "resolved_spam",
            "resolved_not_spam",
            "expired",
            "not_attempted",
            f"{_PENDING_ACTION_CLAIM_PREFIX}%",
        )

        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            sessions = []
            for row in rows:
                vote_session_key = str(row[1])
                sessions.append(
                    _session_from_row(row, await _fetch_votes(db, vote_session_key))
                )
        return sessions

    async def claim_pending_resolution_action(
        self,
        vote_session_key: str,
        *,
        claimed_at: datetime | None = None,
    ) -> SpamVoteSession | None:
        claim_marker = _pending_action_claim_marker(claimed_at)
        stale_claim_marker = _stale_pending_action_claim_marker(claimed_at)
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute("PRAGMA foreign_keys = ON;")
            await db.execute("BEGIN IMMEDIATE;")
            cursor = await db.execute(
                """
                UPDATE SpamVoteSessions
                SET failure_error_code = ?
                WHERE vote_session_key = ?
                  AND status IN (?, ?, ?)
                  AND resolution_action_status = ?
                  AND (
                        failure_error_code IS NULL
                        OR (
                            failure_error_code LIKE ?
                            AND failure_error_code <= ?
                        )
                  )
                """,
                (
                    claim_marker,
                    vote_session_key,
                    "resolved_spam",
                    "resolved_not_spam",
                    "expired",
                    "not_attempted",
                    f"{_PENDING_ACTION_CLAIM_PREFIX}%",
                    stale_claim_marker,
                ),
            )
            if cursor.rowcount != 1:
                await db.rollback()
                return None
            row_cursor = await db.execute(
                SELECT_SESSION_SQL + " WHERE vote_session_key = ?",
                (vote_session_key,),
            )
            row = await row_cursor.fetchone()
            if row is None:
                await db.rollback()
                return None
            votes = await _fetch_votes(db, vote_session_key)
            await db.commit()
        return _session_from_row(row, votes)

    async def record_vote(
        self,
        vote_session_key: str,
        *,
        voter_telegram_user_id: int,
        choice: str,
        voted_at: datetime,
    ) -> SpamVoteSession:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute("PRAGMA foreign_keys = ON;")
            await db.execute("BEGIN IMMEDIATE;")
            cursor = await db.execute(
                "SELECT 1 FROM SpamVoteSessions WHERE vote_session_key = ?",
                (vote_session_key,),
            )
            if await cursor.fetchone() is None:
                await db.rollback()
                raise RuntimeError("spam vote session does not exist")
            await _upsert_vote(
                db,
                vote_session_key,
                SpamVote(
                    telegram_user_id=voter_telegram_user_id,
                    choice=choice,
                    voted_at=voted_at,
                ),
            )
            await db.commit()
        saved = await self.get_session(vote_session_key)
        if saved is None:
            raise RuntimeError("spam vote session does not exist")
        return saved

    async def cast_vote(
        self,
        vote_session_key: str,
        *,
        voter_telegram_user_id: int | None = None,
        sender_chat_id: int | None = None,
        display_name: str | None = None,
        is_admin: bool = False,
        is_privileged: bool = False,
        choice: str,
        voted_at: datetime,
    ) -> SpamVoteSessionResult:
        storage_voter_id = _storage_voter_id(
            voter_telegram_user_id=voter_telegram_user_id,
            sender_chat_id=sender_chat_id,
        )
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute("PRAGMA foreign_keys = ON;")
            await db.execute("BEGIN IMMEDIATE;")
            cursor = await db.execute(
                SELECT_SESSION_SQL + " WHERE vote_session_key = ?",
                (vote_session_key,),
            )
            row = await cursor.fetchone()
            if row is None:
                await db.rollback()
                return SpamVoteSessionResult(
                    outcome="session_not_found",
                    session=None,
                )

            session = _session_from_row(row, await _fetch_votes(db, vote_session_key))
            if session.status != "active":
                await db.commit()
                return SpamVoteSessionResult(
                    outcome="session_closed",
                    session=session,
                )

            if voted_at >= session.expires_at:
                expired = _close_session_for_vote(
                    session,
                    closed_at=voted_at,
                    status="expired",
                    resolution_action="delete_vote_expired",
                    resolution_reason="timeout",
                )
                await _update_session_resolution(db, expired)
                await db.commit()
                return SpamVoteSessionResult(outcome="expired", session=expired)

            if (
                voter_telegram_user_id is not None
                and voter_telegram_user_id == session.author.telegram_user_id
            ):
                await db.commit()
                return SpamVoteSessionResult(
                    outcome="rejected_author",
                    session=session,
                )

            previous_cursor = await db.execute(
                """
                SELECT choice
                FROM SpamVotes
                WHERE vote_session_key = ? AND voter_telegram_user_id = ?
                """,
                (vote_session_key, storage_voter_id),
            )
            previous_row = await previous_cursor.fetchone()
            if previous_row is None:
                outcome = "recorded"
            elif str(previous_row[0]) == choice:
                outcome = "unchanged"
            else:
                outcome = "changed"

            await _upsert_vote(
                db,
                vote_session_key,
                SpamVote(
                    telegram_user_id=voter_telegram_user_id,
                    sender_chat_id=sender_chat_id,
                    display_name=display_name,
                    voter_kind="group_sender_chat"
                    if sender_chat_id is not None
                    else "admin"
                    if is_admin
                    else "user",
                    is_admin=is_admin,
                    is_privileged=is_privileged,
                    choice=choice,
                    voted_at=voted_at,
                ),
            )
            voted_session = _session_from_row(
                row,
                await _fetch_votes(db, vote_session_key),
            )
            if is_privileged:
                resolved = resolve_spam_vote_session_by_privileged_vote(
                    voted_session,
                    choice=choice,
                    voter_telegram_user_id=voter_telegram_user_id,
                    sender_chat_id=sender_chat_id,
                    display_name=display_name,
                    resolved_at=voted_at,
                )
            else:
                resolved = resolve_spam_vote_session(voted_session, now=voted_at)
            if resolved.status != voted_session.status:
                await _update_session_resolution(db, resolved)
            await db.commit()
        return SpamVoteSessionResult(outcome=outcome, session=resolved)

    async def close_session(
        self,
        vote_session_key: str,
        *,
        status: str,
        closed_at: datetime,
        resolution_action: str,
        resolution_action_status: str,
        failure_error_code: str | None = None,
    ) -> SpamVoteSession:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                UPDATE SpamVoteSessions
                SET status = ?,
                    closed_at = ?,
                    resolution_action = ?,
                    resolution_action_status = ?,
                    failure_error_code = ?
                WHERE vote_session_key = ?
                """,
                (
                    status,
                    format_datetime(closed_at),
                    resolution_action,
                    resolution_action_status,
                    failure_error_code,
                    vote_session_key,
                ),
            )
            await db.commit()
        saved = await self.get_session(vote_session_key)
        if saved is None:
            raise RuntimeError("spam vote session does not exist")
        return saved

    async def expire_sessions(self, now: datetime) -> list[SpamVoteSession]:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                "SELECT vote_session_key FROM SpamVoteSessions WHERE status = ? AND expires_at <= ?",
                ("active", format_datetime(now)),
            )
            keys = [str(row[0]) for row in await cursor.fetchall()]
            await db.execute(
                """
                UPDATE SpamVoteSessions
                SET status = ?,
                    closed_at = ?,
                    resolution_action = ?,
                    resolution_action_status = ?
                WHERE status = ? AND expires_at <= ?
                """,
                (
                    "expired",
                    format_datetime(now),
                    "delete_vote_expired",
                    "not_attempted",
                    "active",
                    format_datetime(now),
                ),
            )
            await db.commit()
        sessions = []
        for key in keys:
            session = await self.get_session(key)
            if session is not None:
                sessions.append(session)
        return sessions

    async def record_missing_permission_failure(
        self,
        vote_session_key: str,
        *,
        closed_at: datetime,
        status: str = "resolved_spam",
        resolution_action: str = "delete_message_and_ban_author",
    ) -> SpamVoteSession:
        return await self.close_session(
            vote_session_key,
            status=status,
            closed_at=closed_at,
            resolution_action=resolution_action,
            resolution_action_status="failed_missing_permissions",
            failure_error_code="E503_TELEGRAM_PERMISSION_MISSING",
        )


async def _upsert_vote(
    db: aiosqlite.Connection, vote_session_key: str, vote: SpamVote
) -> None:
    await db.execute(UPSERT_VOTE_SQL, vote_values(vote_session_key, vote))


async def _update_session_resolution(
    db: aiosqlite.Connection,
    session: SpamVoteSession,
) -> None:
    await db.execute(
        UPDATE_SESSION_RESOLUTION_SQL,
        (
            session.status,
            format_optional_datetime(session.closed_at),
            session.resolution_action,
            session.resolution_action_status,
            session.failure_error_code,
            session.vote_session_key,
        ),
    )


def _close_session_for_vote(
    session: SpamVoteSession,
    *,
    closed_at: datetime,
    status: str,
    resolution_action: str,
    resolution_reason: str,
) -> SpamVoteSession:
    from dataclasses import replace

    return replace(
        session,
        status=status,
        closed_at=closed_at,
        resolution_reason=resolution_reason,
        resolution_action=resolution_action,
        resolution_action_status="not_attempted",
        failure_error_code=None,
    )


def _storage_voter_id(
    *,
    voter_telegram_user_id: int | None,
    sender_chat_id: int | None,
) -> int:
    if voter_telegram_user_id is not None:
        return voter_telegram_user_id
    if sender_chat_id is not None:
        return sender_chat_id
    raise ValueError("voter_telegram_user_id or sender_chat_id is required")


async def _fetch_votes(
    db: aiosqlite.Connection, vote_session_key: str
) -> tuple[SpamVote, ...]:
    cursor = await db.execute(SELECT_VOTES_SQL, (vote_session_key,))
    return tuple(vote_from_row(row) for row in await cursor.fetchall())


def _session_from_row(
    row: tuple[object, ...], voters: tuple[SpamVote, ...]
) -> SpamVoteSession:
    if _is_pending_action_claim_marker(row[21]):
        values = list(row)
        values[21] = None
        row = tuple(values)
    return session_from_row(row, voters)


def _is_pending_action_claim_marker(value: object) -> bool:
    return isinstance(value, str) and value.startswith(_PENDING_ACTION_CLAIM_PREFIX)


def _pending_action_claim_marker(claimed_at: datetime | None) -> str:
    if claimed_at is None:
        return _PENDING_ACTION_CLAIM_PREFIX
    return f"{_PENDING_ACTION_CLAIM_PREFIX}{format_datetime(claimed_at)}"


def _stale_pending_action_claim_marker(claimed_at: datetime | None) -> str:
    if claimed_at is None:
        return _PENDING_ACTION_CLAIM_PREFIX
    return _pending_action_claim_marker(claimed_at - _PENDING_ACTION_CLAIM_TTL)
