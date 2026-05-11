from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Literal, Protocol

from src.contracts import ParticipantReputation, TelegramUserActor
from src.slices.participant_reputation.domain.reputation_policy import (
    build_reaction_reputation_event_key,
    build_reputation_event_key,
    is_thank_you_text,
    normalize_reputation_reaction_emoji,
    normalize_thank_you_text,
)


ReputationOutcome = Literal["karma_incremented", "karma_decremented", "duplicate_event"]
ReputationEventType = Literal[
    "reply_thanks_processed",
    "reaction_thumbs_up_processed",
    "reaction_thumbs_down_processed",
]


@dataclass(frozen=True)
class ReplyThankYouCommand:
    conversation_mode_active: bool
    telegram_chat_id: int
    telegram_message_id: int
    actor_user_id: int
    text: str
    replied_message_id: int | None
    replied_author_user_id: int | None


@dataclass(frozen=True)
class ReactionThankYouCommand:
    conversation_mode_active: bool
    telegram_chat_id: int
    telegram_message_id: int
    actor_user_id: int
    target_author_user_id: int | None
    emoji: str


@dataclass(frozen=True)
class ReputationEvent:
    id: str
    event_key: str
    event_type: ReputationEventType
    created_at: datetime
    telegram_chat_id: int
    source_message_id: int
    actor_user_id: int
    target_user_id: int
    normalized_text: str
    karma_delta: Literal[-1, 0, 1]
    outcome: ReputationOutcome
    replied_message_id: int | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "id": self.id,
            "event_key": self.event_key,
            "event_type": self.event_type,
            "created_at": self.created_at.isoformat(),
            "telegram_chat_id": self.telegram_chat_id,
            "source_message_id": self.source_message_id,
            "actor_user_id": self.actor_user_id,
            "target_user_id": self.target_user_id,
            "normalized_text": self.normalized_text,
            "karma_delta": self.karma_delta,
            "outcome": self.outcome,
        }
        if self.replied_message_id is not None:
            payload["replied_message_id"] = self.replied_message_id
        return payload


@dataclass(frozen=True)
class ReputationProcessingResult:
    event: ReputationEvent | None
    reputation: ParticipantReputation | None

    @property
    def processed(self) -> bool:
        return self.event is not None


class ParticipantReputationStore(Protocol):
    def has_reputation_event(self, event_key: str) -> bool:
        ...

    def get_participant_reputation(
        self, telegram_user_id: int
    ) -> ParticipantReputation | None:
        ...

    def save_participant_reputation(
        self, reputation: ParticipantReputation
    ) -> ParticipantReputation:
        ...

    def save_reputation_event(self, event: ReputationEvent) -> None:
        ...


def process_reply_thanks(
    command: ReplyThankYouCommand,
    store: ParticipantReputationStore,
    *,
    now: datetime | None = None,
) -> ReputationProcessingResult:
    if not _is_eligible_reply_thanks(command):
        return ReputationProcessingResult(event=None, reputation=None)

    created_at = now or datetime.now(timezone.utc)
    event_key = build_reputation_event_key(
        command.telegram_chat_id, command.telegram_message_id
    )
    normalized_text = normalize_thank_you_text(command.text)

    if store.has_reputation_event(event_key):
        return ReputationProcessingResult(
            event=_build_event(
                command=command,
                event_key=event_key,
                created_at=created_at,
                normalized_text=normalized_text,
                outcome="duplicate_event",
                karma_delta=0,
            ),
            reputation=store.get_participant_reputation(command.replied_author_user_id),
        )

    event = _build_event(
        command=command,
        event_key=event_key,
        created_at=created_at,
        normalized_text=normalized_text,
        outcome="karma_incremented",
        karma_delta=1,
    )
    reputation = _apply_reputation_delta(
        existing=store.get_participant_reputation(command.replied_author_user_id),
        telegram_user_id=command.replied_author_user_id,
        event=event,
    )
    saved_reputation = store.save_participant_reputation(reputation)
    store.save_reputation_event(event)
    return ReputationProcessingResult(event=event, reputation=saved_reputation)


def process_reaction_thumbs_up(
    command: ReactionThankYouCommand,
    store: ParticipantReputationStore,
    *,
    now: datetime | None = None,
) -> ReputationProcessingResult:
    return process_reaction_reputation(command, store, now=now)


def process_reaction_reputation(
    command: ReactionThankYouCommand,
    store: ParticipantReputationStore,
    *,
    now: datetime | None = None,
) -> ReputationProcessingResult:
    normalized_reaction = normalize_reputation_reaction_emoji(command.emoji)
    if normalized_reaction is None or not _is_eligible_reaction(command):
        return ReputationProcessingResult(event=None, reputation=None)

    created_at = now or datetime.now(timezone.utc)
    event_key = build_reaction_reputation_event_key(
        command.telegram_chat_id,
        command.telegram_message_id,
        command.actor_user_id,
        normalized_reaction,
    )
    karma_delta = _reaction_karma_delta(normalized_reaction)
    outcome: ReputationOutcome = (
        "karma_incremented" if karma_delta > 0 else "karma_decremented"
    )

    if store.has_reputation_event(event_key):
        return ReputationProcessingResult(
            event=_build_reaction_event(
                command=command,
                event_key=event_key,
                created_at=created_at,
                normalized_reaction=normalized_reaction,
                outcome="duplicate_event",
                karma_delta=0,
            ),
            reputation=store.get_participant_reputation(command.target_author_user_id),
        )

    event = _build_reaction_event(
        command=command,
        event_key=event_key,
        created_at=created_at,
        normalized_reaction=normalized_reaction,
        outcome=outcome,
        karma_delta=karma_delta,
    )
    reputation = _apply_reputation_delta(
        existing=store.get_participant_reputation(command.target_author_user_id),
        telegram_user_id=command.target_author_user_id,
        event=event,
    )
    saved_reputation = store.save_participant_reputation(reputation)
    store.save_reputation_event(event)
    return ReputationProcessingResult(event=event, reputation=saved_reputation)


def _is_eligible_reply_thanks(command: ReplyThankYouCommand) -> bool:
    return (
        command.conversation_mode_active
        and command.actor_user_id > 0
        and command.replied_author_user_id is not None
        and command.replied_author_user_id > 0
        and command.replied_message_id is not None
        and command.replied_message_id > 0
        and is_thank_you_text(command.text)
    )


def _is_eligible_reaction(command: ReactionThankYouCommand) -> bool:
    return (
        command.conversation_mode_active
        and command.actor_user_id > 0
        and command.target_author_user_id is not None
        and command.target_author_user_id > 0
        and command.telegram_message_id > 0
    )


def _build_event(
    *,
    command: ReplyThankYouCommand,
    event_key: str,
    created_at: datetime,
    normalized_text: str,
    outcome: ReputationOutcome,
    karma_delta: Literal[0, 1],
) -> ReputationEvent:
    return ReputationEvent(
        id=f"reputation-event:{command.telegram_chat_id}:{command.telegram_message_id}",
        event_key=event_key,
        event_type="reply_thanks_processed",
        created_at=created_at,
        telegram_chat_id=command.telegram_chat_id,
        source_message_id=command.telegram_message_id,
        replied_message_id=command.replied_message_id,
        actor_user_id=command.actor_user_id,
        target_user_id=command.replied_author_user_id,
        normalized_text=normalized_text,
        karma_delta=karma_delta,
        outcome=outcome,
    )


def _build_reaction_event(
    *,
    command: ReactionThankYouCommand,
    event_key: str,
    created_at: datetime,
    normalized_reaction: str,
    outcome: ReputationOutcome,
    karma_delta: Literal[-1, 0, 1],
) -> ReputationEvent:
    reaction_token = normalized_reaction.replace("_", "-")
    return ReputationEvent(
        id=(
            f"reputation-event:{command.telegram_chat_id}:"
            f"{command.telegram_message_id}:reaction-{reaction_token}:"
            f"{command.actor_user_id}"
        ),
        event_key=event_key,
        event_type=f"reaction_{normalized_reaction}_processed",
        created_at=created_at,
        telegram_chat_id=command.telegram_chat_id,
        source_message_id=command.telegram_message_id,
        actor_user_id=command.actor_user_id,
        target_user_id=command.target_author_user_id,
        normalized_text=normalized_reaction,
        karma_delta=karma_delta,
        outcome=outcome,
    )


def _reaction_karma_delta(normalized_reaction: str) -> Literal[-1, 1]:
    if normalized_reaction == "thumbs_up":
        return 1
    if normalized_reaction == "thumbs_down":
        return -1
    raise ValueError("unsupported reputation reaction")


def _apply_reputation_delta(
    *,
    existing: ParticipantReputation | None,
    telegram_user_id: int,
    event: ReputationEvent,
    source: str = "reply_thanks",
) -> ParticipantReputation:
    if existing is not None:
        return replace(
            existing,
            karma=existing.karma + event.karma_delta,
            source=source,
            updated_at=event.created_at,
            last_event_id=event.id,
        )

    return ParticipantReputation(
        id=f"reputation:{telegram_user_id}",
        reputation_key=f"telegram-user:{telegram_user_id}:reputation",
        created_at=event.created_at,
        updated_at=event.created_at,
        actor=TelegramUserActor(
            type="telegram_user",
            telegram_user_id=telegram_user_id,
        ),
        telegram_user_id=telegram_user_id,
        karma=event.karma_delta,
        source=source,
        last_event_id=event.id,
    )
