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


ReputationEventType = Literal[
    "reply_thanks_processed",
    "reaction_thumbs_up_processed",
    "reaction_thumbs_down_processed",
    "manual_karma_adjusted",
    "profanity_penalty_applied",
]
ReputationEventOutcome = Literal[
    "karma_incremented",
    "karma_decremented",
    "duplicate_event",
]
SpamReviewEventOutcome = Literal[
    "skipped",
    "allowed",
    "vote_started",
    "auto_action_requested",
    "classifier_failed",
]
SpamVoteEventType = Literal[
    "spam_vote_started",
    "spam_vote_recorded",
    "spam_vote_rejected",
    "spam_vote_resolved",
    "spam_vote_expired",
]
SpamVoteEventOutcome = Literal[
    "vote_started",
    "vote_already_started",
    "vote_accepted",
    "vote_changed",
    "rejected_author_vote",
    "rejected_closed_session",
    "resolved_spam",
    "resolved_not_spam",
    "expired",
]
SpamVoteChoice = Literal["spam", "not_spam"]
SpamVoteVoterKind = Literal["user", "admin", "group_sender_chat"]
SpamVoteResolutionReason = Literal["vote_threshold", "privileged_vote", "timeout"]
SpamActionEventAction = Literal[
    "send_warning",
    "delete_reviewed_message",
    "delete_voting_message",
    "ban_author",
    "send_apology",
    "send_missing_permission_warning",
]
SpamActionEventStatus = Literal[
    "succeeded",
    "already_satisfied",
    "failed_missing_permissions",
    "failed_provider_error",
]
ModerationActionEventAction = Literal[
    "mute_author_24h",
    "send_profanity_warning",
    "send_missing_permission_warning",
]
ModerationActionEventStatus = Literal[
    "succeeded",
    "already_satisfied",
    "failed_missing_permissions",
    "failed_provider_error",
]

_REPUTATION_EVENT_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:reputation-event"
    r"(?:(?::reaction-(thumbs-up|thumbs-down):[1-9][0-9]*)|(?::manual-karma-adjustment)|(?::profanity-penalty))?$"
)
_SPAM_REVIEW_EVENT_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:spam-review-event$"
)
_SPAM_REVIEW_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:spam-review$"
)
_SPAM_ACTION_EVENT_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:spam-action:[A-Za-z0-9._:-]+$"
)
_MODERATION_ACTION_EVENT_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:moderation-action:[A-Za-z0-9._:-]+$"
)
_SPAM_VOTE_EVENT_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:spam-vote-event:[A-Za-z0-9._:-]+$"
)
_SPAM_VOTE_SESSION_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:spam-vote$"
)

_REPUTATION_EVENT_OUTCOMES = {
    "karma_incremented",
    "karma_decremented",
    "duplicate_event",
}
_REPUTATION_EVENT_TYPES = {
    "reply_thanks_processed",
    "reaction_thumbs_up_processed",
    "reaction_thumbs_down_processed",
    "manual_karma_adjusted",
    "profanity_penalty_applied",
}
_SPAM_REVIEW_EVENT_OUTCOMES = {
    "skipped",
    "allowed",
    "vote_started",
    "auto_action_requested",
    "classifier_failed",
}
_SPAM_REVIEW_MODEL_REQUIRED_OUTCOMES = {
    "allowed",
    "vote_started",
    "auto_action_requested",
}
_SPAM_REVIEW_EVENT_ERROR_CODES = {
    "E502_LLM_PROVIDER_ERROR",
    "E503_TELEGRAM_PROVIDER_ERROR",
    "E503_TELEGRAM_PERMISSION_MISSING",
}
_SPAM_REVIEW_KARMA_GATES = {
    "karma_non_positive",
    "positive_karma_high_risk",
    "positive_karma_skipped",
    "trusted_member_skipped",
    "admin_exempt",
    "bot_exempt",
    "non_user_author_exempt",
    "conversation_inactive",
}
_SPAM_REVIEW_HIGH_RISK_SIGNALS = {
    "contains_url",
    "contains_telegram_invite",
    "repeated_same_text_by_author_within_10_min",
    "contains_scam_keyword",
    "mostly_non_cyrillic_latin",
}
_SPAM_VOTE_EVENT_TYPES = {
    "spam_vote_started",
    "spam_vote_recorded",
    "spam_vote_rejected",
    "spam_vote_resolved",
    "spam_vote_expired",
}
_SPAM_VOTE_EVENT_OUTCOMES = {
    "vote_started",
    "vote_already_started",
    "vote_accepted",
    "vote_changed",
    "rejected_author_vote",
    "rejected_closed_session",
    "resolved_spam",
    "resolved_not_spam",
    "expired",
}
_SPAM_VOTE_CHOICES = {"spam", "not_spam"}
_SPAM_VOTE_VOTER_KINDS = {"user", "admin", "group_sender_chat"}
_SPAM_VOTE_RESOLUTION_REASONS = {"vote_threshold", "privileged_vote", "timeout"}
_SPAM_VOTE_VOTER_KEY_PATTERN = re.compile(
    r"^(user:[1-9][0-9]*|sender_chat:-?[1-9][0-9]*)$"
)
_SPAM_VOTE_RESOLUTION_ACTION_STATUSES = {
    "not_attempted",
    "succeeded",
    "failed_missing_permissions",
    "failed_provider_error",
}
_FAILED_ACTION_STATUSES = {"failed_missing_permissions", "failed_provider_error"}
_SPAM_ACTION_EVENT_ACTIONS = {
    "send_warning",
    "delete_reviewed_message",
    "delete_voting_message",
    "ban_author",
    "send_apology",
    "send_missing_permission_warning",
}
_SPAM_ACTION_EVENT_STATUSES = {
    "succeeded",
    "already_satisfied",
    "failed_missing_permissions",
    "failed_provider_error",
}
_MODERATION_ACTION_EVENT_ACTIONS = {
    "mute_author_24h",
    "send_profanity_warning",
    "send_missing_permission_warning",
}
_TELEGRAM_ERROR_CODES = {
    "E503_TELEGRAM_PROVIDER_ERROR",
    "E503_TELEGRAM_PERMISSION_MISSING",
}


def _validate_datetime(field_name: str, value: datetime) -> None:
    if not isinstance(value, datetime):
        raise ValueError(f"{field_name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")


def _validate_integer(
    field_name: str,
    value: int,
    *,
    minimum: int | None = None,
) -> None:
    if type(value) is not int:
        raise ValueError(f"{field_name} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{field_name} must be at least {minimum}")


def _validate_optional_integer(
    field_name: str,
    value: int | None,
    *,
    minimum: int | None = None,
) -> None:
    if value is not None:
        _validate_integer(field_name, value, minimum=minimum)


def _validate_boolean(field_name: str, value: bool | None) -> None:
    if value is not None and type(value) is not bool:
        raise ValueError(f"{field_name} must be a boolean")


def _validate_probability(field_name: str, value: float | int | None) -> None:
    if value is None:
        return
    if type(value) not in {float, int}:
        raise ValueError(f"{field_name} must be a number")
    if not 0 <= value <= 1:
        raise ValueError(f"{field_name} must be between 0 and 1")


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
    outcome: ReputationEventOutcome
    replied_message_id: int | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=160)
        validate_pattern(
            "event_key",
            self.event_key,
            _REPUTATION_EVENT_KEY_PATTERN,
            min_length=1,
            max_length=200,
        )
        validate_enum("event_type", self.event_type, _REPUTATION_EVENT_TYPES)
        _validate_datetime("created_at", self.created_at)
        _validate_integer("telegram_chat_id", self.telegram_chat_id)
        _validate_integer("source_message_id", self.source_message_id, minimum=1)
        _validate_optional_integer("replied_message_id", self.replied_message_id, minimum=1)
        _validate_integer("actor_user_id", self.actor_user_id, minimum=1)
        _validate_integer("target_user_id", self.target_user_id, minimum=1)
        if not 1 <= len(self.normalized_text) <= 64:
            raise ValueError("normalized_text must be between 1 and 64 chars")
        validate_enum("outcome", self.outcome, _REPUTATION_EVENT_OUTCOMES)
        if self.karma_delta not in {-1, 0, 1}:
            raise ValueError("karma_delta must be one of -1|0|1")
        if self.outcome == "karma_incremented":
            validate_const("karma_delta", self.karma_delta, 1)
        if self.outcome == "karma_decremented":
            validate_const("karma_delta", self.karma_delta, -1)
        if self.outcome == "duplicate_event":
            validate_const("karma_delta", self.karma_delta, 0)
        if self.event_type == "profanity_penalty_applied":
            validate_const("normalized_text", self.normalized_text, "profanity_detected")
            validate_const("karma_delta", self.karma_delta, -1)
            validate_const("outcome", self.outcome, "karma_decremented")


@dataclass(frozen=True)
class SpamReviewEvent:
    id: str
    event_key: str
    event_type: Literal["spam_review_completed"]
    created_at: datetime
    review_key: str
    telegram_chat_id: int
    telegram_message_id: int
    author_display_name: str
    outcome: SpamReviewEventOutcome
    author_user_id: int | None = None
    author_sender_chat_id: int | None = None
    message_text_retained: bool | None = None
    eligibility_checked: bool | None = None
    eligibility_karma_gate: str | None = None
    high_risk_signals: tuple[str, ...] | None = None
    spam_probability: float | int | None = None
    model: str | None = None
    error_code: str | None = None
    action_event_key: str | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=160)
        validate_pattern(
            "event_key",
            self.event_key,
            _SPAM_REVIEW_EVENT_KEY_PATTERN,
            min_length=1,
            max_length=200,
        )
        validate_const("event_type", self.event_type, "spam_review_completed")
        _validate_datetime("created_at", self.created_at)
        validate_pattern(
            "review_key",
            self.review_key,
            _SPAM_REVIEW_KEY_PATTERN,
            min_length=1,
            max_length=200,
        )
        _validate_integer("telegram_chat_id", self.telegram_chat_id)
        _validate_integer("telegram_message_id", self.telegram_message_id, minimum=1)
        _validate_optional_integer("author_user_id", self.author_user_id, minimum=1)
        _validate_optional_integer("author_sender_chat_id", self.author_sender_chat_id)
        if not 1 <= len(self.author_display_name) <= 255:
            raise ValueError("author_display_name must be between 1 and 255 chars")
        _validate_boolean("message_text_retained", self.message_text_retained)
        _validate_boolean("eligibility_checked", self.eligibility_checked)
        if self.eligibility_karma_gate is not None:
            validate_enum(
                "eligibility_karma_gate",
                self.eligibility_karma_gate,
                _SPAM_REVIEW_KARMA_GATES,
            )
        if self.high_risk_signals is not None:
            validate_unique("high_risk_signals", self.high_risk_signals)
            for signal in self.high_risk_signals:
                validate_enum(
                    "high_risk_signals",
                    signal,
                    _SPAM_REVIEW_HIGH_RISK_SIGNALS,
                )
        _validate_probability("spam_probability", self.spam_probability)
        if self.model is not None and not 1 <= len(self.model) <= 128:
            raise ValueError("model must be between 1 and 128 chars")
        validate_enum("outcome", self.outcome, _SPAM_REVIEW_EVENT_OUTCOMES)
        if self.error_code is not None:
            validate_enum("error_code", self.error_code, _SPAM_REVIEW_EVENT_ERROR_CODES)
        if self.action_event_key is not None:
            validate_pattern(
                "action_event_key",
                self.action_event_key,
                _SPAM_ACTION_EVENT_KEY_PATTERN,
                min_length=1,
                max_length=len(self.action_event_key),
            )
        self._validate_outcome_contract()

    def _validate_outcome_contract(self) -> None:
        if self.outcome == "classifier_failed" and self.error_code is None:
            raise ValueError("error_code is required for classifier_failed")
        if self.outcome not in _SPAM_REVIEW_MODEL_REQUIRED_OUTCOMES:
            return
        if self.spam_probability is None:
            raise ValueError("spam_probability is required")
        if self.model is None:
            raise ValueError("model is required")


@dataclass(frozen=True)
class SpamVoteEvent:
    id: str
    event_key: str
    event_type: SpamVoteEventType
    created_at: datetime
    vote_session_key: str
    telegram_chat_id: int
    target_message_id: int
    outcome: SpamVoteEventOutcome
    voter_user_id: int | None = None
    voter_key: str | None = None
    voter_kind: SpamVoteVoterKind | None = None
    voter_sender_chat_id: int | None = None
    is_privileged_vote: bool | None = None
    choice: SpamVoteChoice | None = None
    spam_count: int | None = None
    not_spam_count: int | None = None
    resolution_reason: SpamVoteResolutionReason | None = None
    resolution_action_status: str | None = None
    failure_error_code: str | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=160)
        validate_pattern(
            "event_key",
            self.event_key,
            _SPAM_VOTE_EVENT_KEY_PATTERN,
            min_length=1,
            max_length=240,
        )
        validate_enum("event_type", self.event_type, _SPAM_VOTE_EVENT_TYPES)
        _validate_datetime("created_at", self.created_at)
        validate_pattern(
            "vote_session_key",
            self.vote_session_key,
            _SPAM_VOTE_SESSION_KEY_PATTERN,
            min_length=1,
            max_length=200,
        )
        _validate_integer("telegram_chat_id", self.telegram_chat_id)
        _validate_integer("target_message_id", self.target_message_id, minimum=1)
        _validate_optional_integer("voter_user_id", self.voter_user_id, minimum=1)
        if self.voter_key is not None:
            validate_pattern(
                "voter_key",
                self.voter_key,
                _SPAM_VOTE_VOTER_KEY_PATTERN,
                min_length=1,
                max_length=80,
            )
        if self.voter_kind is not None:
            validate_enum("voter_kind", self.voter_kind, _SPAM_VOTE_VOTER_KINDS)
        _validate_optional_integer("voter_sender_chat_id", self.voter_sender_chat_id)
        if self.is_privileged_vote is not None and type(self.is_privileged_vote) is not bool:
            raise ValueError("is_privileged_vote must be a boolean")
        if self.choice is not None:
            validate_enum("choice", self.choice, _SPAM_VOTE_CHOICES)
        _validate_optional_integer("spam_count", self.spam_count, minimum=0)
        _validate_optional_integer("not_spam_count", self.not_spam_count, minimum=0)
        validate_enum("outcome", self.outcome, _SPAM_VOTE_EVENT_OUTCOMES)
        if self.resolution_reason is not None:
            validate_enum(
                "resolution_reason",
                self.resolution_reason,
                _SPAM_VOTE_RESOLUTION_REASONS,
            )
        if self.event_type in {"spam_vote_resolved", "spam_vote_expired"}:
            if self.resolution_reason is None:
                raise ValueError("resolution_reason is required for resolved vote events")
        if self.resolution_action_status is not None:
            validate_enum(
                "resolution_action_status",
                self.resolution_action_status,
                _SPAM_VOTE_RESOLUTION_ACTION_STATUSES,
            )
        if self.failure_error_code is not None:
            validate_enum("failure_error_code", self.failure_error_code, _TELEGRAM_ERROR_CODES)
        if (
            self.resolution_action_status in _FAILED_ACTION_STATUSES
            and self.failure_error_code is None
        ):
            raise ValueError("failure_error_code is required")


@dataclass(frozen=True)
class SpamActionEvent:
    id: str
    event_key: str
    event_type: Literal["spam_action_attempted"]
    created_at: datetime
    telegram_chat_id: int
    target_message_id: int
    action: SpamActionEventAction
    status: SpamActionEventStatus
    target_user_id: int | None = None
    error_code: str | None = None
    visible_reply: str | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=160)
        validate_pattern(
            "event_key",
            self.event_key,
            _SPAM_ACTION_EVENT_KEY_PATTERN,
            min_length=1,
            max_length=240,
        )
        validate_const("event_type", self.event_type, "spam_action_attempted")
        _validate_datetime("created_at", self.created_at)
        _validate_integer("telegram_chat_id", self.telegram_chat_id)
        _validate_integer("target_message_id", self.target_message_id, minimum=1)
        _validate_optional_integer("target_user_id", self.target_user_id, minimum=1)
        validate_enum("action", self.action, _SPAM_ACTION_EVENT_ACTIONS)
        validate_enum("status", self.status, _SPAM_ACTION_EVENT_STATUSES)
        if self.error_code is not None:
            validate_enum("error_code", self.error_code, _TELEGRAM_ERROR_CODES)
        if self.visible_reply is not None and not 1 <= len(self.visible_reply) <= 4096:
            raise ValueError("visible_reply must be between 1 and 4096 chars")
        if self.status in _FAILED_ACTION_STATUSES and self.error_code is None:
            raise ValueError("error_code is required")


@dataclass(frozen=True)
class ModerationActionEvent:
    id: str
    event_key: str
    event_type: Literal["moderation_action_attempted"]
    created_at: datetime
    telegram_chat_id: int
    target_message_id: int
    target_user_id: int
    action: ModerationActionEventAction
    status: ModerationActionEventStatus
    error_code: str | None = None
    mute_until: datetime | None = None
    rules_message_url: str | None = None
    visible_reply: str | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=160)
        validate_pattern(
            "event_key",
            self.event_key,
            _MODERATION_ACTION_EVENT_KEY_PATTERN,
            min_length=1,
            max_length=240,
        )
        validate_const("event_type", self.event_type, "moderation_action_attempted")
        _validate_datetime("created_at", self.created_at)
        _validate_integer("telegram_chat_id", self.telegram_chat_id)
        _validate_integer("target_message_id", self.target_message_id, minimum=1)
        _validate_integer("target_user_id", self.target_user_id, minimum=1)
        validate_enum("action", self.action, _MODERATION_ACTION_EVENT_ACTIONS)
        validate_enum("status", self.status, _SPAM_ACTION_EVENT_STATUSES)
        if self.error_code is not None:
            validate_enum("error_code", self.error_code, _TELEGRAM_ERROR_CODES)
        if self.mute_until is not None:
            _validate_datetime("mute_until", self.mute_until)
        if self.rules_message_url is not None and not 1 <= len(self.rules_message_url) <= 512:
            raise ValueError("rules_message_url must be between 1 and 512 chars")
        if self.visible_reply is not None and not 1 <= len(self.visible_reply) <= 4096:
            raise ValueError("visible_reply must be between 1 and 4096 chars")
        if self.status in _FAILED_ACTION_STATUSES and self.error_code is None:
            raise ValueError("error_code is required")


__all__ = [
    "ModerationActionEvent",
    "ModerationActionEventAction",
    "ModerationActionEventStatus",
    "ReputationEvent",
    "ReputationEventOutcome",
    "SpamActionEvent",
    "SpamActionEventAction",
    "SpamActionEventStatus",
    "SpamReviewEvent",
    "SpamReviewEventOutcome",
    "SpamVoteChoice",
    "SpamVoteEvent",
    "SpamVoteEventOutcome",
    "SpamVoteEventType",
]
