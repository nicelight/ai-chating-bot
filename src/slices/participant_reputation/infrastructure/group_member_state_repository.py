from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import aiosqlite

from src.config import DATABASE_PATH
from src.contracts import GroupMemberState, GroupMemberStateOwner
from src.slices.participant_reputation.application.reputation_service import (
    ReputationEvent,
    ReputationInfluenceRejected,
)


class GroupMemberStateRepository:
    """SQLite repository for canonical group-local member state."""

    def __init__(
        self,
        database_path: str | None = None,
        *,
        telegram_chat_id: int | None = None,
    ) -> None:
        self.database_path = database_path or DATABASE_PATH
        self.telegram_chat_id = telegram_chat_id

    def for_chat(self, telegram_chat_id: int) -> "GroupMemberStateRepository":
        return GroupMemberStateRepository(
            self.database_path,
            telegram_chat_id=telegram_chat_id,
        )

    async def has_reputation_event(self, event_key: str) -> bool:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                "SELECT 1 FROM ProcessedReputationEvents WHERE event_key = ? LIMIT 1",
                (event_key,),
            )
            return await cursor.fetchone() is not None

    async def get_participant_reputation(
        self, telegram_user_id: int
    ) -> GroupMemberState | None:
        return await self.get_group_member_state(
            self._require_chat_id(),
            telegram_user_id,
        )

    async def get_group_member_state(
        self,
        telegram_chat_id: int,
        telegram_user_id: int,
    ) -> GroupMemberState | None:
        async with aiosqlite.connect(self.database_path) as db:
            await _ensure_group_members_schema(db)
            row = await _fetch_member_state_row(db, telegram_chat_id, telegram_user_id)
        return _member_state_from_row(row) if row else None

    async def ensure_group_member_state(
        self,
        *,
        telegram_chat_id: int,
        telegram_user_id: int,
        observed_at: datetime,
        display_name: str | None = None,
        is_admin: bool = False,
        increment_message_count: bool = False,
    ) -> GroupMemberState:
        observed = _as_utc(observed_at)
        async with aiosqlite.connect(self.database_path) as db:
            try:
                await db.execute("BEGIN IMMEDIATE")
                await _ensure_group_members_schema(db)
                await _ensure_user_and_group(db, telegram_chat_id, telegram_user_id)
                await _upsert_member_state(
                    db,
                    telegram_chat_id=telegram_chat_id,
                    telegram_user_id=telegram_user_id,
                    created_at=observed,
                    updated_at=observed,
                    display_name=display_name,
                    karma_delta=0,
                    source_event_id=None,
                    is_admin=is_admin,
                    increment_message_count=increment_message_count,
                )
                row = await _fetch_member_state_row(
                    db,
                    telegram_chat_id,
                    telegram_user_id,
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        if row is None:
            raise RuntimeError("group member state was not saved")
        return _member_state_from_row(row)

    async def save_participant_reputation(
        self, reputation: GroupMemberState
    ) -> GroupMemberState:
        return await self.save_group_member_state(reputation)

    async def save_group_member_state(
        self,
        state: GroupMemberState,
    ) -> GroupMemberState:
        async with aiosqlite.connect(self.database_path) as db:
            await _ensure_group_members_schema(db)
            await _ensure_user_and_group(
                db,
                state.telegram_chat_id,
                state.telegram_user_id,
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
                    display_name,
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
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                FROM Users u, Groups g
                WHERE u.telegram_user_id = ? AND g.telegram_chat_id = ?
                ON CONFLICT(user_id, group_id) DO UPDATE SET
                    id = excluded.id,
                    member_state_key = excluded.member_state_key,
                    updated_at = excluded.updated_at,
                    telegram_chat_id = excluded.telegram_chat_id,
                    telegram_user_id = excluded.telegram_user_id,
                    display_name = excluded.display_name,
                    first_seen_at = excluded.first_seen_at,
                    message_count = excluded.message_count,
                    was_seen_in_spam = excluded.was_seen_in_spam,
                    was_seen_in_profanity = excluded.was_seen_in_profanity,
                    karma = excluded.karma,
                    knowledge_crumbs = excluded.knowledge_crumbs,
                    is_admin = excluded.is_admin,
                    is_privileged = excluded.is_privileged,
                    last_event_id = excluded.last_event_id
                """,
                _state_values(state)
                + (
                    state.telegram_user_id,
                    state.telegram_chat_id,
                ),
            )
            await db.commit()
        saved = await self.get_group_member_state(
            state.telegram_chat_id,
            state.telegram_user_id,
        )
        if saved is None:
            raise RuntimeError("group member state was not saved")
        return saved

    async def save_reputation_event(self, event: ReputationEvent) -> bool:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                """
                INSERT OR IGNORE INTO ProcessedReputationEvents (
                    id,
                    event_key,
                    event_type,
                    created_at,
                    telegram_chat_id,
                    source_message_id,
                    replied_message_id,
                    actor_user_id,
                    target_user_id,
                    normalized_text,
                    karma_delta,
                    outcome
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _event_params(event),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def record_reputation_event_and_increment(
        self,
        event: ReputationEvent,
        reputation: GroupMemberState,
        *,
        actor_is_admin: bool = False,
    ) -> tuple[bool, GroupMemberState | None]:
        async with aiosqlite.connect(self.database_path) as db:
            try:
                await db.execute("BEGIN IMMEDIATE")
                await _ensure_group_members_schema(db)
                await _check_influence_allowed(db, event, actor_is_admin=actor_is_admin)
                cursor = await db.execute(
                    """
                    INSERT OR IGNORE INTO ProcessedReputationEvents (
                        id,
                        event_key,
                        event_type,
                        created_at,
                        telegram_chat_id,
                        source_message_id,
                        replied_message_id,
                        actor_user_id,
                        target_user_id,
                        normalized_text,
                        karma_delta,
                        outcome
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    _event_params(event),
                )
                inserted = cursor.rowcount > 0
                if inserted and event.karma_delta:
                    await _ensure_user_and_group(
                        db,
                        event.telegram_chat_id,
                        event.target_user_id,
                    )
                    await _upsert_member_state(
                        db,
                        telegram_chat_id=event.telegram_chat_id,
                        telegram_user_id=event.target_user_id,
                        created_at=reputation.created_at,
                        updated_at=event.created_at,
                        display_name=reputation.display_name,
                        karma_delta=event.karma_delta,
                        source_event_id=event.id,
                        is_admin=reputation.is_admin,
                        increment_message_count=False,
                    )
                row = await _fetch_member_state_row(
                    db,
                    event.telegram_chat_id,
                    event.target_user_id,
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return inserted, _member_state_from_row(row) if row else None

    async def list_top_group_member_states(
        self,
        telegram_chat_id: int,
        *,
        limit: int = 30,
    ) -> list[GroupMemberState]:
        safe_limit = max(1, min(limit, 100))
        async with aiosqlite.connect(self.database_path) as db:
            await _ensure_group_members_schema(db)
            cursor = await db.execute(
                """
                SELECT
                    gm.id,
                    gm.member_state_key,
                    gm.created_at,
                    gm.updated_at,
                    gm.telegram_chat_id,
                    gm.telegram_user_id,
                    gm.display_name,
                    gm.first_seen_at,
                    gm.message_count,
                    gm.was_seen_in_spam,
                    gm.was_seen_in_profanity,
                    gm.karma,
                    gm.knowledge_crumbs,
                    gm.is_admin,
                    gm.is_privileged,
                    gm.last_event_id
                FROM GroupMembers gm
                WHERE gm.telegram_chat_id = ?
                ORDER BY gm.karma DESC, gm.telegram_user_id ASC
                LIMIT ?
                """,
                (telegram_chat_id, safe_limit),
            )
            rows = await cursor.fetchall()
        return [_member_state_from_row(row) for row in rows]

    async def get_knowledge_crumbs(
        self,
        telegram_chat_id: int,
        user_ids: set[int],
    ) -> dict[int, int]:
        if not user_ids:
            return {}
        placeholders = ",".join("?" for _ in user_ids)
        async with aiosqlite.connect(self.database_path) as db:
            await _ensure_group_members_schema(db)
            cursor = await db.execute(
                f"""
                SELECT telegram_user_id, knowledge_crumbs
                FROM GroupMembers
                WHERE telegram_chat_id = ?
                  AND telegram_user_id IN ({placeholders})
                """,
                (telegram_chat_id, *tuple(sorted(user_ids))),
            )
            rows = await cursor.fetchall()
        return {int(row[0]): int(row[1]) for row in rows}

    async def mark_seen_in_spam(
        self,
        *,
        telegram_chat_id: int,
        telegram_user_id: int,
        observed_at: datetime,
    ) -> None:
        await self._set_seen_flag(
            telegram_chat_id=telegram_chat_id,
            telegram_user_id=telegram_user_id,
            column="was_seen_in_spam",
            observed_at=observed_at,
        )

    async def mark_seen_in_profanity(
        self,
        *,
        telegram_chat_id: int,
        telegram_user_id: int,
        observed_at: datetime,
    ) -> None:
        await self._set_seen_flag(
            telegram_chat_id=telegram_chat_id,
            telegram_user_id=telegram_user_id,
            column="was_seen_in_profanity",
            observed_at=observed_at,
        )

    async def _set_seen_flag(
        self,
        *,
        telegram_chat_id: int,
        telegram_user_id: int,
        column: str,
        observed_at: datetime,
    ) -> None:
        if column not in {"was_seen_in_spam", "was_seen_in_profanity"}:
            raise ValueError("unsupported seen flag")
        observed = _as_utc(observed_at)
        async with aiosqlite.connect(self.database_path) as db:
            await _ensure_group_members_schema(db)
            await _ensure_user_and_group(db, telegram_chat_id, telegram_user_id)
            await _upsert_member_state(
                db,
                telegram_chat_id=telegram_chat_id,
                telegram_user_id=telegram_user_id,
                created_at=observed,
                updated_at=observed,
                display_name=None,
                karma_delta=0,
                source_event_id=None,
                is_admin=False,
                increment_message_count=False,
            )
            await db.execute(
                f"""
                UPDATE GroupMembers
                SET {column} = 1,
                    updated_at = ?
                WHERE telegram_chat_id = ?
                  AND telegram_user_id = ?
                """,
                (_format_datetime(observed), telegram_chat_id, telegram_user_id),
            )
            await db.commit()

    def _require_chat_id(self) -> int:
        if self.telegram_chat_id is None:
            raise ValueError("telegram_chat_id is required for this repository call")
        return self.telegram_chat_id


async def credit_knowledge_crumbs(
    db: aiosqlite.Connection,
    *,
    chat_id: int,
    user_id: int,
    amount: int,
    at: datetime,
    event_prefix: str,
) -> tuple[int, int]:
    """Credit a group wallet inside the caller's write transaction (total, karma gained)."""
    if amount <= 0:
        raise ValueError("amount must be positive")
    cursor = await db.execute(
        "SELECT knowledge_crumbs FROM GroupMembers WHERE telegram_chat_id=? AND telegram_user_id=?",
        (chat_id, user_id),
    )
    member = await cursor.fetchone()
    if member is None:
        await _ensure_user_and_group(db, chat_id, user_id)
        await _upsert_member_state(
            db, telegram_chat_id=chat_id, telegram_user_id=user_id,
            created_at=at, updated_at=at, display_name=None, karma_delta=0,
            source_event_id=None, is_admin=False, increment_message_count=False,
        )
        # Keep the quiz's first-credit migration for installations with legacy totals.
        try:
            cursor = await db.execute(
                "SELECT crumbs FROM KnowledgeCrumbs WHERE telegram_user_id=?", (user_id,)
            )
            member = await cursor.fetchone()
        except aiosqlite.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
    previous = int(member[0] or 0) if member else 0
    total = previous + amount
    karma_gain = total // 10 - previous // 10
    event_id = f"{event_prefix}:crumb:{total}" if karma_gain else None
    await db.execute(
        """
        UPDATE GroupMembers SET knowledge_crumbs=?, karma=karma+?, updated_at=?,
            last_event_id=COALESCE(?, last_event_id)
        WHERE telegram_chat_id=? AND telegram_user_id=?
        """,
        (total, karma_gain, _format_datetime(at), event_id, chat_id, user_id),
    )
    return total, karma_gain


async def _ensure_user_and_group(
    db: aiosqlite.Connection,
    telegram_chat_id: int,
    telegram_user_id: int,
) -> None:
    await db.execute(
        "INSERT OR IGNORE INTO Groups (telegram_chat_id) VALUES (?)",
        (telegram_chat_id,),
    )
    await db.execute(
        "INSERT OR IGNORE INTO Users (telegram_user_id) VALUES (?)",
        (telegram_user_id,),
    )


async def _ensure_group_members_schema(db: aiosqlite.Connection) -> None:
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS GroupMembers (
            user_id INTEGER NOT NULL,
            group_id INTEGER NOT NULL,
            karma INTEGER DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES Users (id),
            FOREIGN KEY (group_id) REFERENCES Groups (id),
            PRIMARY KEY (user_id, group_id)
        );
        """
    )
    cursor = await db.execute("PRAGMA table_info(GroupMembers);")
    columns = {row[1] for row in await cursor.fetchall()}
    for column_name, column_type in (
        ("id", "TEXT"),
        ("member_state_key", "TEXT"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
        ("telegram_chat_id", "INTEGER"),
        ("telegram_user_id", "INTEGER"),
        ("display_name", "TEXT"),
        ("first_seen_at", "TEXT"),
        ("message_count", "INTEGER NOT NULL DEFAULT 0"),
        ("was_seen_in_spam", "INTEGER NOT NULL DEFAULT 0"),
        ("was_seen_in_profanity", "INTEGER NOT NULL DEFAULT 0"),
        ("knowledge_crumbs", "INTEGER NOT NULL DEFAULT 0"),
        ("is_admin", "INTEGER NOT NULL DEFAULT 0"),
        ("is_privileged", "INTEGER NOT NULL DEFAULT 0"),
        ("last_event_id", "TEXT"),
    ):
        if column_name not in columns:
            await db.execute(
                f"ALTER TABLE GroupMembers ADD COLUMN {column_name} {column_type};"
            )
            columns.add(column_name)
    await db.execute(
        """
        UPDATE GroupMembers
        SET telegram_chat_id = COALESCE(
                telegram_chat_id,
                (SELECT telegram_chat_id FROM Groups WHERE Groups.id = GroupMembers.group_id)
            ),
            telegram_user_id = COALESCE(
                telegram_user_id,
                (SELECT telegram_user_id FROM Users WHERE Users.id = GroupMembers.user_id)
            ),
            created_at = COALESCE(created_at, CURRENT_TIMESTAMP),
            first_seen_at = COALESCE(first_seen_at, created_at, CURRENT_TIMESTAMP),
            updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP),
            message_count = COALESCE(message_count, 0),
            was_seen_in_spam = COALESCE(was_seen_in_spam, 0),
            was_seen_in_profanity = COALESCE(was_seen_in_profanity, 0),
            karma = COALESCE(karma, 0),
            knowledge_crumbs = COALESCE(knowledge_crumbs, 0),
            is_admin = COALESCE(is_admin, 0),
            is_privileged = COALESCE(is_privileged, 0)
        """
    )
    await db.execute(
        """
        UPDATE GroupMembers
        SET id = COALESCE(
                id,
                'member-state:' || telegram_chat_id || ':' || telegram_user_id
            ),
            member_state_key = COALESCE(
                member_state_key,
                'telegram-group:' || telegram_chat_id || ':user:' || telegram_user_id || ':member-state'
            )
        WHERE telegram_chat_id IS NOT NULL
          AND telegram_user_id IS NOT NULL
        """
    )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_group_members_chat_user
        ON GroupMembers (telegram_chat_id, telegram_user_id);
        """
    )


async def _upsert_member_state(
    db: aiosqlite.Connection,
    *,
    telegram_chat_id: int,
    telegram_user_id: int,
    created_at: datetime,
    updated_at: datetime,
    display_name: str | None,
    karma_delta: int,
    source_event_id: str | None,
    is_admin: bool,
    increment_message_count: bool,
) -> None:
    created_text = _format_datetime(created_at)
    updated_text = _format_datetime(updated_at)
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
            display_name,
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
            ?,
            ?,
            0,
            0,
            ?,
            0,
            ?,
            0,
            ?
        FROM Users u, Groups g
        WHERE u.telegram_user_id = ? AND g.telegram_chat_id = ?
        ON CONFLICT(user_id, group_id) DO UPDATE SET
            updated_at = excluded.updated_at,
            telegram_chat_id = excluded.telegram_chat_id,
            telegram_user_id = excluded.telegram_user_id,
            display_name = COALESCE(excluded.display_name, GroupMembers.display_name),
            message_count = GroupMembers.message_count + excluded.message_count,
            karma = GroupMembers.karma + excluded.karma,
            is_admin = excluded.is_admin,
            last_event_id = COALESCE(excluded.last_event_id, GroupMembers.last_event_id)
        """,
        (
            _state_id(telegram_chat_id, telegram_user_id),
            _state_key(telegram_chat_id, telegram_user_id),
            created_text,
            updated_text,
            telegram_chat_id,
            telegram_user_id,
            _clean_display_name(display_name),
            created_text,
            1 if increment_message_count else 0,
            karma_delta,
            1 if is_admin else 0,
            source_event_id,
            telegram_user_id,
            telegram_chat_id,
        ),
    )


async def _fetch_member_state_row(
    db: aiosqlite.Connection,
    telegram_chat_id: int,
    telegram_user_id: int,
) -> tuple[object, ...] | None:
    cursor = await db.execute(
        """
        SELECT
            id,
            member_state_key,
            created_at,
            updated_at,
            telegram_chat_id,
            telegram_user_id,
            display_name,
            first_seen_at,
            message_count,
            was_seen_in_spam,
            was_seen_in_profanity,
            karma,
            knowledge_crumbs,
            is_admin,
            is_privileged,
            last_event_id
        FROM GroupMembers
        WHERE telegram_chat_id = ? AND telegram_user_id = ?
        """,
        (telegram_chat_id, telegram_user_id),
    )
    return await cursor.fetchone()


def _member_state_from_row(row: tuple[object, ...]) -> GroupMemberState:
    telegram_chat_id = int(row[4])
    telegram_user_id = int(row[5])
    created_at = _parse_datetime(row[2])
    updated_at = _parse_datetime(row[3])
    first_seen_at = _parse_datetime(row[7])
    return GroupMemberState(
        id=str(row[0]) if row[0] is not None else _state_id(telegram_chat_id, telegram_user_id),
        member_state_key=(
            str(row[1])
            if row[1] is not None
            else _state_key(telegram_chat_id, telegram_user_id)
        ),
        created_at=created_at,
        updated_at=updated_at,
        owner=GroupMemberStateOwner(
            type="telegram_group",
            telegram_chat_id=telegram_chat_id,
        ),
        telegram_chat_id=telegram_chat_id,
        telegram_user_id=telegram_user_id,
        display_name=str(row[6]) if row[6] is not None else None,
        first_seen_at=first_seen_at,
        message_count=int(row[8] or 0),
        was_seen_in_spam=bool(row[9]),
        was_seen_in_profanity=bool(row[10]),
        karma=int(row[11] or 0),
        knowledge_crumbs=int(row[12] or 0),
        is_admin=bool(row[13]),
        is_privileged=bool(row[14]),
        last_event_id=str(row[15]) if row[15] is not None else None,
    )


def _state_values(state: GroupMemberState) -> tuple[object, ...]:
    return (
        state.id,
        state.member_state_key,
        _format_datetime(state.created_at),
        _format_datetime(state.updated_at),
        state.telegram_chat_id,
        state.telegram_user_id,
        _clean_display_name(state.display_name),
        _format_datetime(state.first_seen_at),
        state.message_count,
        1 if state.was_seen_in_spam else 0,
        1 if state.was_seen_in_profanity else 0,
        state.karma,
        state.knowledge_crumbs,
        1 if state.is_admin else 0,
        1 if state.is_privileged else 0,
        state.last_event_id,
    )


def group_member_state_with_delta(
    *,
    existing: GroupMemberState | None,
    telegram_chat_id: int,
    telegram_user_id: int,
    event: ReputationEvent,
    display_name: str | None = None,
) -> GroupMemberState:
    if existing is not None:
        return replace(
            existing,
            karma=existing.karma + event.karma_delta,
            updated_at=event.created_at,
            last_event_id=event.id,
        )
    return GroupMemberState(
        id=_state_id(telegram_chat_id, telegram_user_id),
        member_state_key=_state_key(telegram_chat_id, telegram_user_id),
        created_at=event.created_at,
        updated_at=event.created_at,
        owner=GroupMemberStateOwner(
            type="telegram_group",
            telegram_chat_id=telegram_chat_id,
        ),
        telegram_chat_id=telegram_chat_id,
        telegram_user_id=telegram_user_id,
        display_name=_clean_display_name(display_name),
        first_seen_at=event.created_at,
        message_count=0,
        was_seen_in_spam=False,
        was_seen_in_profanity=False,
        karma=event.karma_delta,
        knowledge_crumbs=0,
        is_admin=False,
        is_privileged=False,
        last_event_id=event.id,
    )


def _event_params(event: ReputationEvent) -> tuple[object, ...]:
    return (
        event.id,
        event.event_key,
        event.event_type,
        _format_datetime(event.created_at),
        event.telegram_chat_id,
        event.source_message_id,
        event.replied_message_id,
        event.actor_user_id,
        event.target_user_id,
        event.normalized_text,
        event.karma_delta,
        event.outcome,
    )


def _state_id(telegram_chat_id: int, telegram_user_id: int) -> str:
    return f"member-state:{telegram_chat_id}:{telegram_user_id}"


def _state_key(telegram_chat_id: int, telegram_user_id: int) -> str:
    return (
        f"telegram-group:{telegram_chat_id}:user:{telegram_user_id}:member-state"
    )


def _clean_display_name(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned[:255] if cleaned else None


def _format_datetime(value: datetime) -> str:
    return _as_utc(value).isoformat()


def _parse_datetime(value: object) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(str(value))
    return _as_utc(parsed)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


__all__ = ["GroupMemberStateRepository", "group_member_state_with_delta"]


_USER_INFLUENCE_EVENTS = (
    "reply_thanks_processed", "reaction_thumbs_up_processed",
    "reaction_thumbs_down_processed", "manual_karma_adjusted",
)


async def _check_influence_allowed(db: aiosqlite.Connection, event: ReputationEvent, *, actor_is_admin: bool = False) -> None:
    if event.event_type not in _USER_INFLUENCE_EVENTS or not event.karma_delta:
        return
    existing = await db.execute("SELECT 1 FROM ProcessedReputationEvents WHERE event_key = ?", (event.event_key,))
    if await existing.fetchone():
        return
    if event.actor_user_id == event.target_user_id:
        raise ReputationInfluenceRejected("self_influence")
    if actor_is_admin:
        return
    cursor = await db.execute(
        "SELECT karma FROM GroupMembers WHERE telegram_chat_id = ? AND telegram_user_id = ?",
        (event.telegram_chat_id, event.actor_user_id),
    )
    row = await cursor.fetchone()
    karma = int(row[0] or 0) if row else 0
    if karma < 0:
        raise ReputationInfluenceRejected("negative_actor_karma")
    if karma > 30:
        return
    cutoff = event.created_at - timedelta(minutes=5 if karma > 10 else 30)
    cursor = await db.execute(
        """SELECT COUNT(*) FROM ProcessedReputationEvents
        WHERE telegram_chat_id = ? AND actor_user_id = ? AND karma_delta != 0
        AND outcome IN ('karma_incremented', 'karma_decremented')
        AND actor_user_id != target_user_id
        AND event_type IN (?, ?, ?, ?)
        AND julianday(created_at) > julianday(?)""",
        (event.telegram_chat_id, event.actor_user_id, *_USER_INFLUENCE_EVENTS,
         cutoff.isoformat()),
    )
    if (await cursor.fetchone())[0] >= 2:
        raise ReputationInfluenceRejected("influence_rate_limit")
