from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal

from src.contracts._anti_spam_validation import (
    validate_datetime,
    validate_optional_datetime,
    validate_telegram_user_id,
)
from src.contracts._validation import (
    validate_const,
    validate_enum,
    validate_identifier,
    validate_pattern,
)


ParticipantReputationSource = Literal[
    "reply_thanks",
    "manual_adjustment",
    "profanity_moderation",
    "quiz_knowledge",
    "migration",
]

_REPUTATION_KEY_PATTERN = re.compile(r"^telegram-user:[1-9][0-9]*:reputation$")
_PARTICIPANT_REPUTATION_SOURCES = {
    "reply_thanks",
    "manual_adjustment",
    "profanity_moderation",
    "quiz_knowledge",
    "migration",
}


@dataclass(frozen=True)
class TelegramUserActor:
    type: Literal["telegram_user"]
    telegram_user_id: int
    display_name: str | None = None

    def __post_init__(self) -> None:
        validate_const("actor.type", self.type, "telegram_user")
        validate_telegram_user_id("actor.telegram_user_id", self.telegram_user_id)
        if self.display_name is not None and not 1 <= len(self.display_name) <= 255:
            raise ValueError("actor.display_name must be between 1 and 255 chars")


@dataclass(frozen=True)
class ParticipantReputation:
    id: str
    reputation_key: str
    created_at: datetime
    actor: TelegramUserActor
    telegram_user_id: int
    karma: int
    source: ParticipantReputationSource
    updated_at: datetime | None = None
    last_event_id: str | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=128)
        validate_datetime("created_at", self.created_at)
        validate_optional_datetime("updated_at", self.updated_at)
        validate_pattern(
            "reputation_key",
            self.reputation_key,
            _REPUTATION_KEY_PATTERN,
            min_length=1,
            max_length=128,
        )
        validate_telegram_user_id("telegram_user_id", self.telegram_user_id)
        validate_enum("source", self.source, _PARTICIPANT_REPUTATION_SOURCES)
        if self.last_event_id is not None:
            validate_identifier("last_event_id", self.last_event_id, max_length=160)


__all__ = [
    "ParticipantReputation",
    "ParticipantReputationSource",
    "TelegramUserActor",
]
