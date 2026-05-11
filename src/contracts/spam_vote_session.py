from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal

from src.contracts._anti_spam_validation import (
    validate_datetime,
    validate_non_negative_count,
    validate_optional_datetime,
    validate_telegram_user_id,
)
from src.contracts._validation import (
    validate_const,
    validate_enum,
    validate_identifier,
    validate_pattern,
)
from src.contracts.spam_review import TelegramMessageRef
from src.contracts.telegram import TelegramGroupOwner


SpamVoteSessionStatus = Literal[
    "active",
    "resolved_spam",
    "resolved_not_spam",
    "expired",
]
SpamVoteChoice = Literal["spam", "not_spam"]
SpamVoteVoterKind = Literal["user", "admin", "group_sender_chat"]
SpamVoteResolutionReason = Literal["vote_threshold", "privileged_vote", "timeout"]
SpamVoteResolutionAction = Literal[
    "delete_vote_only",
    "delete_message_and_ban_author",
    "delete_vote_expired",
]
SpamVoteResolutionActionStatus = Literal[
    "not_attempted",
    "succeeded",
    "failed_missing_permissions",
    "failed_provider_error",
]

_SPAM_VOTE_SESSION_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:spam-vote$"
)
_SPAM_VOTE_SESSION_STATUSES = {
    "active",
    "resolved_spam",
    "resolved_not_spam",
    "expired",
}
_SPAM_VOTE_CHOICES = {"spam", "not_spam"}
_SPAM_VOTE_VOTER_KINDS = {"user", "admin", "group_sender_chat"}
_SPAM_VOTE_RESOLUTION_REASONS = {"vote_threshold", "privileged_vote", "timeout"}
_SPAM_VOTE_RESOLUTION_ACTIONS = {
    "delete_vote_only",
    "delete_message_and_ban_author",
    "delete_vote_expired",
}
_SPAM_VOTE_RESOLUTION_ACTION_STATUSES = {
    "not_attempted",
    "succeeded",
    "failed_missing_permissions",
    "failed_provider_error",
}
_CLOSED_SPAM_VOTE_STATUSES = {"resolved_spam", "resolved_not_spam", "expired"}
_FAILED_RESOLUTION_ACTION_STATUSES = {
    "failed_missing_permissions",
    "failed_provider_error",
}
_SPAM_VOTE_FAILURE_ERROR_CODES = {
    "E503_TELEGRAM_PROVIDER_ERROR",
    "E503_TELEGRAM_PERMISSION_MISSING",
}
_SPAM_VOTE_VOTER_KEY_PATTERN = re.compile(
    r"^(user:[1-9][0-9]*|sender_chat:-?[1-9][0-9]*)$"
)


@dataclass(frozen=True)
class SpamVoteSessionAuthor:
    telegram_user_id: int
    display_name: str

    def __post_init__(self) -> None:
        validate_telegram_user_id("author.telegram_user_id", self.telegram_user_id)
        if not 1 <= len(self.display_name) <= 255:
            raise ValueError("author.display_name must be between 1 and 255 chars")


@dataclass(frozen=True)
class SpamVote:
    choice: SpamVoteChoice
    voted_at: datetime
    telegram_user_id: int | None = None
    voter_key: str | None = None
    voter_kind: SpamVoteVoterKind | None = None
    sender_chat_id: int | None = None
    display_name: str | None = None
    is_admin: bool | None = None
    is_privileged: bool | None = None

    def __post_init__(self) -> None:
        validate_enum("votes.voters.choice", self.choice, _SPAM_VOTE_CHOICES)
        validate_datetime("votes.voters.voted_at", self.voted_at)
        if self.telegram_user_id is not None:
            validate_telegram_user_id(
                "votes.voters.telegram_user_id",
                self.telegram_user_id,
            )
        if self.sender_chat_id is not None and type(self.sender_chat_id) is not int:
            raise ValueError("votes.voters.sender_chat_id must be an integer")
        if self.telegram_user_id is None and self.sender_chat_id is None:
            raise ValueError("votes.voters requires telegram_user_id or sender_chat_id")
        if self.voter_key is not None:
            validate_pattern(
                "votes.voters.voter_key",
                self.voter_key,
                _SPAM_VOTE_VOTER_KEY_PATTERN,
                min_length=1,
                max_length=80,
            )
        if self.voter_kind is not None:
            validate_enum(
                "votes.voters.voter_kind",
                self.voter_kind,
                _SPAM_VOTE_VOTER_KINDS,
            )
        if self.display_name is not None and not 1 <= len(self.display_name) <= 255:
            raise ValueError("votes.voters.display_name must be between 1 and 255 chars")
        if self.is_admin is not None and type(self.is_admin) is not bool:
            raise ValueError("votes.voters.is_admin must be a boolean")
        if self.is_privileged is not None and type(self.is_privileged) is not bool:
            raise ValueError("votes.voters.is_privileged must be a boolean")

    @property
    def effective_voter_key(self) -> str:
        if self.voter_key is not None:
            return self.voter_key
        if self.sender_chat_id is not None:
            return f"sender_chat:{self.sender_chat_id}"
        if self.telegram_user_id is None:
            raise ValueError("votes.voters requires telegram_user_id or sender_chat_id")
        return f"user:{self.telegram_user_id}"

    @property
    def effective_voter_kind(self) -> SpamVoteVoterKind:
        if self.voter_kind is not None:
            return self.voter_kind
        if self.sender_chat_id is not None:
            return "group_sender_chat"
        if self.is_admin:
            return "admin"
        return "user"

    @property
    def effective_is_privileged(self) -> bool:
        return bool(
            self.is_privileged
            if self.is_privileged is not None
            else self.effective_voter_kind in {"admin", "group_sender_chat"}
        )


@dataclass(frozen=True)
class SpamVoteTally:
    spam_count: int
    not_spam_count: int
    voters: tuple[SpamVote, ...] = ()

    def __post_init__(self) -> None:
        validate_non_negative_count("votes.spam_count", self.spam_count)
        validate_non_negative_count("votes.not_spam_count", self.not_spam_count)
        voter_keys = [voter.effective_voter_key for voter in self.voters]
        if len(voter_keys) != len(set(voter_keys)):
            raise ValueError("votes.voters voter_key values must be unique")


@dataclass(frozen=True)
class SpamVoteThresholds:
    not_spam_min_votes: Literal[4] = 4
    spam_min_votes: Literal[3] = 3
    vote_margin: Literal[3] = 3
    check_interval_seconds: int = 60
    timeout_minutes: int = 120

    def __post_init__(self) -> None:
        validate_const("thresholds.not_spam_min_votes", self.not_spam_min_votes, 4)
        validate_const("thresholds.spam_min_votes", self.spam_min_votes, 3)
        validate_const("thresholds.vote_margin", self.vote_margin, 3)
        if self.check_interval_seconds < 1:
            raise ValueError("thresholds.check_interval_seconds must be positive")
        if self.timeout_minutes < 1:
            raise ValueError("thresholds.timeout_minutes must be positive")


@dataclass(frozen=True)
class SpamVotePrivilegedResolution:
    voter_key: str
    choice: SpamVoteChoice
    resolved_at: datetime
    voter_kind: Literal["admin", "group_sender_chat"] | None = None
    telegram_user_id: int | None = None
    sender_chat_id: int | None = None
    display_name: str | None = None

    def __post_init__(self) -> None:
        validate_pattern(
            "privileged_resolution.voter_key",
            self.voter_key,
            _SPAM_VOTE_VOTER_KEY_PATTERN,
            min_length=1,
            max_length=80,
        )
        validate_enum("privileged_resolution.choice", self.choice, _SPAM_VOTE_CHOICES)
        validate_datetime("privileged_resolution.resolved_at", self.resolved_at)
        if self.voter_kind is not None:
            validate_enum(
                "privileged_resolution.voter_kind",
                self.voter_kind,
                {"admin", "group_sender_chat"},
            )
        if self.telegram_user_id is not None:
            validate_telegram_user_id(
                "privileged_resolution.telegram_user_id",
                self.telegram_user_id,
            )
        if self.sender_chat_id is not None and type(self.sender_chat_id) is not int:
            raise ValueError("privileged_resolution.sender_chat_id must be an integer")
        if self.display_name is not None and not 1 <= len(self.display_name) <= 255:
            raise ValueError(
                "privileged_resolution.display_name must be between 1 and 255 chars"
            )


@dataclass(frozen=True)
class SpamVoteSession:
    id: str
    vote_session_key: str
    created_at: datetime
    expires_at: datetime
    owner: TelegramGroupOwner
    target_message: TelegramMessageRef
    author: SpamVoteSessionAuthor
    status: SpamVoteSessionStatus
    votes: SpamVoteTally
    thresholds: SpamVoteThresholds
    closed_at: datetime | None = None
    resolution_reason: SpamVoteResolutionReason | None = None
    resolution_action: SpamVoteResolutionAction | None = None
    resolution_action_status: SpamVoteResolutionActionStatus | None = None
    failure_error_code: str | None = None
    privileged_resolution: SpamVotePrivilegedResolution | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=160)
        validate_datetime("created_at", self.created_at)
        validate_datetime("expires_at", self.expires_at)
        validate_optional_datetime("closed_at", self.closed_at)
        validate_pattern(
            "vote_session_key",
            self.vote_session_key,
            _SPAM_VOTE_SESSION_KEY_PATTERN,
            min_length=1,
            max_length=200,
        )
        validate_enum("status", self.status, _SPAM_VOTE_SESSION_STATUSES)
        self._validate_resolution_contract()

    def _validate_resolution_contract(self) -> None:
        if self.resolution_action is not None:
            validate_enum(
                "resolution_action",
                self.resolution_action,
                _SPAM_VOTE_RESOLUTION_ACTIONS,
            )
        if self.resolution_reason is not None:
            validate_enum(
                "resolution_reason",
                self.resolution_reason,
                _SPAM_VOTE_RESOLUTION_REASONS,
            )
        if self.resolution_action_status is not None:
            validate_enum(
                "resolution_action_status",
                self.resolution_action_status,
                _SPAM_VOTE_RESOLUTION_ACTION_STATUSES,
            )
        if self.failure_error_code is not None:
            validate_enum(
                "failure_error_code",
                self.failure_error_code,
                _SPAM_VOTE_FAILURE_ERROR_CODES,
            )
        if self.status not in _CLOSED_SPAM_VOTE_STATUSES:
            return
        if self.closed_at is None:
            raise ValueError("closed_at is required for closed vote sessions")
        if self.resolution_reason is None:
            raise ValueError("resolution_reason is required for closed vote sessions")
        if self.resolution_action is None:
            raise ValueError("resolution_action is required for closed vote sessions")
        if self.resolution_action_status is None:
            raise ValueError(
                "resolution_action_status is required for closed vote sessions"
            )
        if self.resolution_reason == "privileged_vote" and self.privileged_resolution is None:
            raise ValueError("privileged_resolution is required for privileged votes")
        if self.resolution_action_status in _FAILED_RESOLUTION_ACTION_STATUSES:
            if self.failure_error_code is None:
                raise ValueError("failure_error_code is required")


__all__ = [
    "SpamVote",
    "SpamVoteChoice",
    "SpamVotePrivilegedResolution",
    "SpamVoteResolutionAction",
    "SpamVoteResolutionActionStatus",
    "SpamVoteResolutionReason",
    "SpamVoteSession",
    "SpamVoteSessionAuthor",
    "SpamVoteSessionStatus",
    "SpamVoteTally",
    "SpamVoteThresholds",
    "SpamVoteVoterKind",
]
