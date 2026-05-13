from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal

from src.contracts._anti_spam_validation import (
    validate_datetime,
    validate_optional_probability,
    validate_probability,
    validate_telegram_user_id,
)
from src.contracts._validation import (
    validate_const,
    validate_enum,
    validate_identifier,
    validate_pattern,
    validate_unique,
)
from src.contracts.telegram import TelegramGroupOwner


SpamReviewVerdict = Literal[
    "allow",
    "needs_vote",
    "spam",
    "classifier_failed",
    "skipped",
]
SpamReviewAction = Literal[
    "none",
    "warn_and_vote",
    "delete_and_ban",
    "warn_missing_permissions",
]

_SPAM_REVIEW_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:spam-review$"
)
_SPAM_REVIEW_VERDICTS = {
    "allow",
    "needs_vote",
    "spam",
    "classifier_failed",
    "skipped",
}
_SPAM_REVIEW_ACTIONS = {
    "none",
    "warn_and_vote",
    "delete_and_ban",
    "warn_missing_permissions",
}
_SPAM_REVIEW_CATEGORIES = {"normal", "promo", "scam", "flood", "offtopic", "unknown"}
_PROFANITY_SEVERITIES = {"none", "mild", "strong", "abusive"}
_SPAM_REVIEW_ACTION_STATUSES = {
    "not_attempted",
    "succeeded",
    "failed_missing_permissions",
    "failed_provider_error",
}
_SPAM_REVIEW_KARMA_GATES = {
    "karma_non_positive",
    "positive_karma_high_risk",
    "positive_karma_skipped",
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
_LLM_PROVIDER_ERROR = "E502_LLM_PROVIDER_ERROR"
_PROFANITY_ACTIONS = {"none", "mute_warn_and_decrement_karma"}
_MODERATION_ACTION_EVENT_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:moderation-action:[A-Za-z0-9._:-]+$"
)
_PROFANITY_REPUTATION_EVENT_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:message:[1-9][0-9]*:reputation-event:profanity-penalty$"
)


@dataclass(frozen=True)
class TelegramMessageRef:
    telegram_chat_id: int
    telegram_message_id: int
    voting_message_id: int | None = None

    def __post_init__(self) -> None:
        if self.telegram_message_id < 1:
            raise ValueError("target_message.telegram_message_id must be at least 1")
        if self.voting_message_id is not None and self.voting_message_id < 1:
            raise ValueError("target_message.voting_message_id must be at least 1")


@dataclass(frozen=True)
class SpamReviewEligibility:
    conversation_mode_active: bool
    is_admin: bool
    is_bot: bool
    karma_gate: str
    checked: bool
    high_risk_signals: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        validate_enum("eligibility.karma_gate", self.karma_gate, _SPAM_REVIEW_KARMA_GATES)
        if self.high_risk_signals is None:
            return
        validate_unique("eligibility.high_risk_signals", self.high_risk_signals)
        for signal in self.high_risk_signals:
            validate_enum(
                "eligibility.high_risk_signals",
                signal,
                _SPAM_REVIEW_HIGH_RISK_SIGNALS,
            )


@dataclass(frozen=True)
class SpamClassifierReview:
    provider: Literal["voidai", "deterministic_policy"]
    model: str
    fallback_to_primary_model: bool | None = None

    def __post_init__(self) -> None:
        validate_enum(
            "classifier.provider",
            self.provider,
            {"voidai", "deterministic_policy"},
        )
        if not 1 <= len(self.model) <= 128:
            raise ValueError("classifier.model must be between 1 and 128 chars")


@dataclass(frozen=True)
class ProfanityAssessment:
    present: bool
    obfuscated: bool
    severity: Literal["none", "mild", "strong", "abusive"]
    confidence: float

    def __post_init__(self) -> None:
        if type(self.present) is not bool:
            raise ValueError("profanity.present must be a boolean")
        if type(self.obfuscated) is not bool:
            raise ValueError("profanity.obfuscated must be a boolean")
        validate_enum("profanity.severity", self.severity, _PROFANITY_SEVERITIES)
        validate_probability("profanity.confidence", self.confidence)


@dataclass(frozen=True)
class SpamReviewAuthor:
    display_name: str
    telegram_user_id: int | None = None
    username: str | None = None
    full_name: str | None = None
    sender_chat_id: int | None = None
    karma_at_review: int | None = None

    def __post_init__(self) -> None:
        if not 1 <= len(self.display_name) <= 255:
            raise ValueError("author.display_name must be between 1 and 255 chars")
        if self.telegram_user_id is not None:
            validate_telegram_user_id("author.telegram_user_id", self.telegram_user_id)
        if self.username is not None and not 1 <= len(self.username) <= 64:
            raise ValueError("author.username must be between 1 and 64 chars")
        if self.full_name is not None and not 1 <= len(self.full_name) <= 255:
            raise ValueError("author.full_name must be between 1 and 255 chars")


@dataclass(frozen=True)
class SpamReview:
    id: str
    review_key: str
    created_at: datetime
    owner: TelegramGroupOwner
    target_message: TelegramMessageRef
    author: SpamReviewAuthor
    message_text: str
    eligibility: SpamReviewEligibility
    verdict: SpamReviewVerdict
    recommended_action: SpamReviewAction
    audit_retention_until: datetime
    classifier: SpamClassifierReview | None = None
    spam_probability: float | None = None
    confidence: float | None = None
    category: str | None = None
    short_reason: str | None = None
    classifier_failure_error_code: str | None = None
    action_status: str | None = None
    profanity: ProfanityAssessment | None = None
    profanity_recommended_action: str | None = None
    profanity_action_status: str | None = None
    profanity_action_event_key: str | None = None
    profanity_reputation_event_key: str | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=160)
        validate_datetime("created_at", self.created_at)
        validate_datetime("audit_retention_until", self.audit_retention_until)
        validate_pattern(
            "review_key",
            self.review_key,
            _SPAM_REVIEW_KEY_PATTERN,
            min_length=1,
            max_length=200,
        )
        if not 1 <= len(self.message_text) <= 4096:
            raise ValueError("message_text must be between 1 and 4096 chars")
        validate_enum("verdict", self.verdict, _SPAM_REVIEW_VERDICTS)
        validate_enum("recommended_action", self.recommended_action, _SPAM_REVIEW_ACTIONS)
        validate_optional_probability("spam_probability", self.spam_probability)
        validate_optional_probability("confidence", self.confidence)
        if self.category is not None:
            validate_enum("category", self.category, _SPAM_REVIEW_CATEGORIES)
        if self.short_reason is not None and not 1 <= len(self.short_reason) <= 240:
            raise ValueError("short_reason must be between 1 and 240 chars")
        if self.action_status is not None:
            validate_enum("action_status", self.action_status, _SPAM_REVIEW_ACTION_STATUSES)
        if self.profanity_recommended_action is not None:
            validate_enum(
                "profanity_recommended_action",
                self.profanity_recommended_action,
                _PROFANITY_ACTIONS,
            )
        if self.profanity_action_status is not None:
            validate_enum(
                "profanity_action_status",
                self.profanity_action_status,
                _SPAM_REVIEW_ACTION_STATUSES,
            )
        if self.profanity_action_event_key is not None:
            validate_pattern(
                "profanity_action_event_key",
                self.profanity_action_event_key,
                _MODERATION_ACTION_EVENT_KEY_PATTERN,
                min_length=1,
                max_length=240,
            )
        if self.profanity_reputation_event_key is not None:
            validate_pattern(
                "profanity_reputation_event_key",
                self.profanity_reputation_event_key,
                _PROFANITY_REPUTATION_EVENT_KEY_PATTERN,
                min_length=1,
                max_length=200,
            )
        self._validate_classifier_contract()

    def _validate_classifier_contract(self) -> None:
        if not self.eligibility.checked:
            return
        if self.classifier is None:
            raise ValueError("classifier is required when eligibility.checked is true")
        if self.verdict == "classifier_failed":
            if self.classifier_failure_error_code != _LLM_PROVIDER_ERROR:
                raise ValueError(
                    "classifier_failure_error_code must be E502_LLM_PROVIDER_ERROR"
                )
            if self.recommended_action != "none":
                raise ValueError("recommended_action must be none for classifier_failed")
            if self.action_status != "failed_provider_error":
                raise ValueError(
                    "action_status must be failed_provider_error for classifier_failed"
                )
            if self.spam_probability is not None:
                raise ValueError("spam_probability must be absent for classifier_failed")
            if self.confidence is not None:
                raise ValueError("confidence must be absent for classifier_failed")
            if self.category is not None:
                raise ValueError("category must be absent for classifier_failed")
            if self.short_reason is not None:
                raise ValueError("short_reason must be absent for classifier_failed")
            if self.profanity is not None:
                raise ValueError("profanity must be absent for classifier_failed")
            return
        validate_probability("spam_probability", self.spam_probability)
        validate_probability("confidence", self.confidence)
        if self.category is None:
            raise ValueError("category is required")
        if self.short_reason is None:
            raise ValueError("short_reason is required")


__all__ = [
    "ProfanityAssessment",
    "SpamClassifierReview",
    "SpamReview",
    "SpamReviewAction",
    "SpamReviewAuthor",
    "SpamReviewEligibility",
    "SpamReviewVerdict",
    "TelegramMessageRef",
]
