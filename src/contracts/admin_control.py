from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal

from src.contracts._validation import (
    validate_const,
    validate_enum,
    validate_identifier,
    validate_pattern,
    validate_unique,
)
from src.contracts.telegram import TelegramGroupOwner, is_public_group_username


_PROFILE_KEY_PATTERN = re.compile(r"^telegram-group:-?[0-9]+:control$")
_CONTROLLED_SLICES = {
    "conversation_assistant",
    "admin_control",
    "anti_spam",
    "participant_reputation",
    "moderation",
    "daily_quiz",
}
_ADMIN_ROLES = {"creator", "administrator"}

ControlledSlice = Literal[
    "conversation_assistant",
    "admin_control",
    "anti_spam",
    "participant_reputation",
    "moderation",
    "daily_quiz",
]
AdminRole = Literal["creator", "administrator"]


@dataclass(frozen=True)
class AdminPolicy:
    configuration_requires_admin: Literal[True] = True
    accepted_admin_roles: tuple[AdminRole, ...] | None = None

    def __post_init__(self) -> None:
        validate_const(
            "configuration_requires_admin",
            self.configuration_requires_admin,
            True,
        )
        if self.accepted_admin_roles is None:
            return
        if len(self.accepted_admin_roles) < 1:
            raise ValueError("accepted_admin_roles must contain at least 1 item")
        validate_unique("accepted_admin_roles", self.accepted_admin_roles)
        for role in self.accepted_admin_roles:
            validate_enum("accepted_admin_roles", role, _ADMIN_ROLES)


@dataclass(frozen=True)
class GroupControlProfile:
    id: str
    profile_key: str
    created_at: datetime
    owner: TelegramGroupOwner
    telegram_chat_id: int
    controlled_slices: tuple[ControlledSlice, ...]
    admin_policy: AdminPolicy
    status_visible_to_members: bool | None = None
    replies_cap: int | None = None
    redirection_group: str | None = None
    anti_spam_public_ban_reports_enabled: bool | None = None
    anti_spam_vote_threshold_percent: int | None = None
    anti_spam_auto_ban_threshold_percent: int | None = None
    moderation_censure_enabled: bool | None = None
    moderation_rules_message_url: str | None = None
    daily_quiz_enabled: bool | None = None
    daily_quiz_thematic: str | None = None
    daily_quiz_vote_time_minutes: int | None = None
    daily_quiz_pin_enabled: bool | None = None
    multi_agent_enabled: bool = False

    def __post_init__(self) -> None:
        if type(self.multi_agent_enabled) is not bool:
            raise ValueError("multi_agent_enabled must be a boolean")
        validate_identifier("id", self.id, max_length=128)
        validate_pattern(
            "profile_key",
            self.profile_key,
            _PROFILE_KEY_PATTERN,
            min_length=1,
            max_length=128,
        )
        if len(self.controlled_slices) < 1:
            raise ValueError("controlled_slices must contain at least 1 item")
        validate_unique("controlled_slices", self.controlled_slices)
        for controlled_slice in self.controlled_slices:
            validate_enum("controlled_slices", controlled_slice, _CONTROLLED_SLICES)
        if self.replies_cap is not None and not 2 <= self.replies_cap <= 20:
            raise ValueError("replies_cap must be between 2 and 20")
        if (
            self.redirection_group is not None
            and not is_public_group_username(self.redirection_group)
        ):
            raise ValueError(
                "redirection_group must match ^@[A-Za-z0-9_]{5,32}$"
            )
        if (
            self.anti_spam_vote_threshold_percent is not None
            and not 0 <= self.anti_spam_vote_threshold_percent <= 100
        ):
            raise ValueError(
                "anti_spam_vote_threshold_percent must be between 0 and 100"
            )
        if (
            self.anti_spam_auto_ban_threshold_percent is not None
            and not 0 <= self.anti_spam_auto_ban_threshold_percent <= 100
        ):
            raise ValueError(
                "anti_spam_auto_ban_threshold_percent must be between 0 and 100"
            )
        if (
            self.anti_spam_vote_threshold_percent is not None
            and self.anti_spam_auto_ban_threshold_percent is not None
            and self.anti_spam_vote_threshold_percent
            >= self.anti_spam_auto_ban_threshold_percent
        ):
            raise ValueError(
                "anti_spam_auto_ban_threshold_percent must be greater than "
                "anti_spam_vote_threshold_percent"
            )
        if (
            self.moderation_rules_message_url is not None
            and not 1 <= len(self.moderation_rules_message_url) <= 512
        ):
            raise ValueError("moderation_rules_message_url must be between 1 and 512 chars")
        if (
            self.moderation_censure_enabled is not None
            and type(self.moderation_censure_enabled) is not bool
        ):
            raise ValueError("moderation_censure_enabled must be a boolean")
        if (
            self.daily_quiz_enabled is not None
            and type(self.daily_quiz_enabled) is not bool
        ):
            raise ValueError("daily_quiz_enabled must be a boolean")
        if (
            self.daily_quiz_thematic is not None
            and not isinstance(self.daily_quiz_thematic, str)
        ):
            raise ValueError("daily_quiz_thematic must be a string")
        if (
            self.daily_quiz_thematic is not None
            and not 1 <= len(self.daily_quiz_thematic) <= 512
        ):
            raise ValueError("daily_quiz_thematic must be between 1 and 512 chars")
        if (
            self.daily_quiz_vote_time_minutes is not None
            and type(self.daily_quiz_vote_time_minutes) is not int
        ):
            raise ValueError("daily_quiz_vote_time_minutes must be an integer")
        if (
            self.daily_quiz_vote_time_minutes is not None
            and not 1 <= self.daily_quiz_vote_time_minutes <= 300
        ):
            raise ValueError("daily_quiz_vote_time_minutes must be between 1 and 300")
        if (
            self.daily_quiz_pin_enabled is not None
            and type(self.daily_quiz_pin_enabled) is not bool
        ):
            raise ValueError("daily_quiz_pin_enabled must be a boolean")
