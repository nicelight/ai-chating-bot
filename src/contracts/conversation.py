from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal

from src.contracts._validation import (
    validate_const,
    validate_enum,
    validate_identifier,
    validate_optional_max_length,
    validate_pattern,
)
from src.contracts.telegram import TelegramGroupOwner


AssistantStatus = Literal["inactive", "active", "suspended"]

_ASSISTANT_STATUSES = {"inactive", "active", "suspended"}
_SESSION_KEY_PATTERN = re.compile(r"^telegram-group:-?[0-9]+:conversation$")


@dataclass(frozen=True)
class Cadence:
    message_period: int
    inactivity_timeout_seconds: int

    def __post_init__(self) -> None:
        if not 1 <= self.message_period <= 500:
            raise ValueError("message_period must be between 1 and 500")
        if not 5 <= self.inactivity_timeout_seconds <= 86400:
            raise ValueError(
                "inactivity_timeout_seconds must be between 5 and 86400"
            )


@dataclass(frozen=True)
class ConversationSession:
    id: str
    session_key: str
    created_at: datetime
    owner: TelegramGroupOwner
    telegram_chat_id: int
    assistant_status: AssistantStatus
    cadence: Cadence
    role: str | None = None
    goal: str | None = None
    history_window_limit: int = 100
    name_trigger: Literal["бригадир"] = "бригадир"
    last_message_at: datetime | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=128)
        validate_pattern(
            "session_key",
            self.session_key,
            _SESSION_KEY_PATTERN,
            min_length=1,
            max_length=128,
        )
        validate_enum("assistant_status", self.assistant_status, _ASSISTANT_STATUSES)
        validate_optional_max_length("role", self.role, max_length=4000)
        validate_optional_max_length("goal", self.goal, max_length=4000)
        validate_const("name_trigger", self.name_trigger, "бригадир")
        if not 1 <= self.history_window_limit <= 100:
            raise ValueError("history_window_limit must be between 1 and 100")
