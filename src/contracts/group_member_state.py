from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal

from src.contracts._anti_spam_validation import (
    validate_datetime,
    validate_telegram_user_id,
)
from src.contracts._validation import (
    validate_const,
    validate_identifier,
    validate_pattern,
)


_MEMBER_STATE_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:user:[1-9][0-9]*:member-state$"
)


@dataclass(frozen=True)
class GroupMemberStateOwner:
    type: Literal["telegram_group"]
    telegram_chat_id: int
    title: str | None = None

    def __post_init__(self) -> None:
        validate_const("owner.type", self.type, "telegram_group")
        if self.title is not None and not 1 <= len(self.title) <= 255:
            raise ValueError("owner.title must be between 1 and 255 chars")


@dataclass(frozen=True)
class GroupMemberState:
    id: str
    member_state_key: str
    created_at: datetime
    updated_at: datetime
    owner: GroupMemberStateOwner
    telegram_chat_id: int
    telegram_user_id: int
    first_seen_at: datetime
    message_count: int
    was_seen_in_spam: bool
    was_seen_in_profanity: bool
    karma: int
    is_admin: bool
    is_privileged: bool
    display_name: str | None = None
    knowledge_crumbs: int = 0
    last_event_id: str | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=160)
        validate_pattern(
            "member_state_key",
            self.member_state_key,
            _MEMBER_STATE_KEY_PATTERN,
            min_length=1,
            max_length=200,
        )
        validate_datetime("created_at", self.created_at)
        validate_datetime("updated_at", self.updated_at)
        validate_telegram_user_id("telegram_user_id", self.telegram_user_id)
        validate_datetime("first_seen_at", self.first_seen_at)
        if self.display_name is not None and not 1 <= len(self.display_name) <= 255:
            raise ValueError("display_name must be between 1 and 255 chars")
        if self.message_count < 0:
            raise ValueError("message_count must be non-negative")
        if self.knowledge_crumbs < 0:
            raise ValueError("knowledge_crumbs must be non-negative")
        if self.last_event_id is not None:
            validate_identifier("last_event_id", self.last_event_id, max_length=160)


__all__ = ["GroupMemberState", "GroupMemberStateOwner"]
