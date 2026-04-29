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
    telegram_user_id: int
    choice: SpamVoteChoice
    voted_at: datetime

    def __post_init__(self) -> None:
        validate_telegram_user_id("votes.voters.telegram_user_id", self.telegram_user_id)
        validate_enum("votes.voters.choice", self.choice, _SPAM_VOTE_CHOICES)
        validate_datetime("votes.voters.voted_at", self.voted_at)


@dataclass(frozen=True)
class SpamVoteTally:
    spam_count: int
    not_spam_count: int
    voters: tuple[SpamVote, ...] = ()

    def __post_init__(self) -> None:
        validate_non_negative_count("votes.spam_count", self.spam_count)
        validate_non_negative_count("votes.not_spam_count", self.not_spam_count)
        voter_ids = [voter.telegram_user_id for voter in self.voters]
        if len(voter_ids) != len(set(voter_ids)):
            raise ValueError("votes.voters telegram_user_id values must be unique")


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
    resolution_action: SpamVoteResolutionAction | None = None
    resolution_action_status: SpamVoteResolutionActionStatus | None = None
    failure_error_code: str | None = None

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
        if self.resolution_action is None:
            raise ValueError("resolution_action is required for closed vote sessions")
        if self.resolution_action_status is None:
            raise ValueError(
                "resolution_action_status is required for closed vote sessions"
            )
        if self.resolution_action_status in _FAILED_RESOLUTION_ACTION_STATUSES:
            if self.failure_error_code is None:
                raise ValueError("failure_error_code is required")


__all__ = [
    "SpamVote",
    "SpamVoteChoice",
    "SpamVoteResolutionAction",
    "SpamVoteResolutionActionStatus",
    "SpamVoteSession",
    "SpamVoteSessionAuthor",
    "SpamVoteSessionStatus",
    "SpamVoteTally",
    "SpamVoteThresholds",
]
