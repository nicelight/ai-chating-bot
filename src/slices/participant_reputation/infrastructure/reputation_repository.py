from __future__ import annotations

from datetime import datetime

import aiosqlite

from src.config import DATABASE_PATH
from src.contracts import GroupMemberState, ParticipantReputation, TelegramUserActor
from src.slices.participant_reputation.application.reputation_service import (
    ReputationEvent,
)


class ParticipantReputationRepository:
    def __init__(self, database_path: str | None = None) -> None:
        self.database_path = database_path or DATABASE_PATH

    async def has_reputation_event(self, event_key: str) -> bool:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                "SELECT 1 FROM ProcessedReputationEvents WHERE event_key = ? LIMIT 1",
                (event_key,),
            )
            return await cursor.fetchone() is not None

    async def get_participant_reputation(
        self, telegram_user_id: int
    ) -> ParticipantReputation | None:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                """
                SELECT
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
                FROM ParticipantReputations
                WHERE telegram_user_id = ?
                """,
                (telegram_user_id,),
            )
            row = await cursor.fetchone()
        return _reputation_from_row(row) if row else None

    async def list_top_participant_reputations(
        self,
        *,
        limit: int = 30,
    ) -> list[ParticipantReputation]:
        """Return participants with the highest global karma."""
        safe_limit = max(1, min(limit, 100))
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                """
                SELECT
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
                FROM ParticipantReputations
                ORDER BY karma DESC, telegram_user_id ASC
                LIMIT ?
                """,
                (safe_limit,),
            )
            rows = await cursor.fetchall()
        return [_reputation_from_row(row) for row in rows]

    async def save_participant_reputation(
        self, reputation: ParticipantReputation | GroupMemberState
    ) -> ParticipantReputation:
        reputation = _coerce_legacy_reputation(reputation)
        async with aiosqlite.connect(self.database_path) as db:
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
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(telegram_user_id, reputation_key) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    actor_type = excluded.actor_type,
                    actor_telegram_user_id = excluded.actor_telegram_user_id,
                    actor_display_name = excluded.actor_display_name,
                    karma = excluded.karma,
                    source = excluded.source,
                    last_event_id = excluded.last_event_id
                """,
                (
                    reputation.id,
                    reputation.reputation_key,
                    _format_datetime(reputation.created_at),
                    _format_optional_datetime(reputation.updated_at),
                    reputation.actor.type,
                    reputation.actor.telegram_user_id,
                    reputation.actor.display_name,
                    reputation.telegram_user_id,
                    reputation.karma,
                    reputation.source,
                    reputation.last_event_id,
                ),
            )
            await db.commit()
        saved = await self.get_participant_reputation(reputation.telegram_user_id)
        if saved is None:
            raise RuntimeError("participant reputation was not saved")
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
                (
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
                ),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def record_reputation_event_and_increment(
        self,
        event: ReputationEvent,
        reputation: ParticipantReputation | GroupMemberState,
        *,
        actor_is_admin: bool = False,
    ) -> tuple[bool, ParticipantReputation | None]:
        """Insert a legacy event idempotently.

        actor_is_admin preserves the canonical repository call signature. New
        group-local influence policy belongs to GroupMemberStateRepository.
        """
        reputation = _coerce_legacy_reputation(reputation)
        async with aiosqlite.connect(self.database_path) as db:
            try:
                await db.execute("BEGIN IMMEDIATE")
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
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(telegram_user_id, reputation_key) DO UPDATE SET
                            updated_at = excluded.updated_at,
                            actor_type = excluded.actor_type,
                            actor_telegram_user_id = excluded.actor_telegram_user_id,
                            actor_display_name = excluded.actor_display_name,
                            karma = ParticipantReputations.karma + excluded.karma,
                            source = excluded.source,
                            last_event_id = excluded.last_event_id
                        """,
                        (
                            reputation.id,
                            reputation.reputation_key,
                            _format_datetime(reputation.created_at),
                            _format_optional_datetime(reputation.updated_at),
                            reputation.actor.type,
                            reputation.actor.telegram_user_id,
                            reputation.actor.display_name,
                            reputation.telegram_user_id,
                            event.karma_delta,
                            reputation.source,
                            reputation.last_event_id,
                        ),
                    )
                cursor = await db.execute(
                    """
                    SELECT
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
                    FROM ParticipantReputations
                    WHERE telegram_user_id = ?
                    """,
                    (event.target_user_id,),
                )
                row = await cursor.fetchone()
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return inserted, _reputation_from_row(row) if row else None


def _reputation_from_row(row: tuple[object, ...]) -> ParticipantReputation:
    return ParticipantReputation(
        id=str(row[0]),
        reputation_key=str(row[1]),
        created_at=_parse_datetime(row[2]),
        updated_at=_parse_optional_datetime(row[3]),
        actor=TelegramUserActor(
            type="telegram_user",
            telegram_user_id=int(row[5]),
            display_name=str(row[6]) if row[6] is not None else None,
        ),
        telegram_user_id=int(row[7]),
        karma=int(row[8]),
        source=str(row[9]),
        last_event_id=str(row[10]) if row[10] is not None else None,
    )


def _coerce_legacy_reputation(
    reputation: ParticipantReputation | GroupMemberState,
) -> ParticipantReputation:
    if isinstance(reputation, ParticipantReputation):
        return reputation
    return ParticipantReputation(
        id=f"reputation:{reputation.telegram_user_id}",
        reputation_key=f"telegram-user:{reputation.telegram_user_id}:reputation",
        created_at=reputation.created_at,
        updated_at=reputation.updated_at,
        actor=TelegramUserActor(
            type="telegram_user",
            telegram_user_id=reputation.telegram_user_id,
            display_name=reputation.display_name,
        ),
        telegram_user_id=reputation.telegram_user_id,
        karma=reputation.karma,
        source="reply_thanks",
        last_event_id=reputation.last_event_id,
    )


def _format_datetime(value: datetime) -> str:
    return value.isoformat()


def _format_optional_datetime(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_datetime(value: object) -> datetime:
    return datetime.fromisoformat(str(value))


def _parse_optional_datetime(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value is not None else None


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
