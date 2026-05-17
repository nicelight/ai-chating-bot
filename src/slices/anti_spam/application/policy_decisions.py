"""Pure anti-spam eligibility, threshold, and message decisions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Literal

from src.contracts import SpamReviewEligibility
from src.slices.anti_spam.domain.policy import (
    RecentMessageObservation,
    detect_high_risk_signals,
)


SpamDecisionVerdict = Literal["allow", "needs_vote", "spam", "skipped"]
SpamDecisionAction = Literal[
    "none",
    "warn_and_vote",
    "delete_and_ban",
    "warn_missing_permissions",
]
SpamDecisionActionStatus = Literal[
    "not_attempted",
    "succeeded",
    "failed_missing_permissions",
    "failed_provider_error",
]

VOTING_WARNING_TEMPLATE = (
    "Сообщение пользователя {display_name} похоже на спам. Вероятность: "
    "{probability}%.\nПодтвердите: это спам?"
)
AUTO_BAN_WARNING_TEMPLATE = (
    "Пользователь {display_name} забанен за спам. Сообщение удалено. "
    "Вероятность: {probability}%."
)
MISSING_PERMISSION_WARNING_TEMPLATE = (
    "Сообщение пользователя {display_name} похоже на спам. Вероятность: "
    "{probability}%.\nНе могу применить действие: недостаточно прав."
)
NOT_SPAM_APOLOGY = (
    "приношу извинения что принял ваше сообщение за спам, я еще только учусь"
)


def _validate_probability(field_name: str, value: float) -> None:
    if not 0 <= value <= 1:
        raise ValueError(f"{field_name} must be between 0 and 1")


@dataclass(frozen=True)
class AntiSpamDecisionInput:
    conversation_mode_active: bool
    is_admin: bool
    is_bot: bool
    karma: int
    message_text: str
    observed_at: datetime
    telegram_user_id: int | None = None
    recent_messages: tuple[RecentMessageObservation, ...] = ()
    member_first_seen_at: datetime | None = None
    member_message_count: int | None = None
    member_was_seen_in_spam: bool | None = None


@dataclass(frozen=True)
class SpamPolicyDecision:
    verdict: SpamDecisionVerdict
    recommended_action: SpamDecisionAction
    action_status: SpamDecisionActionStatus = "not_attempted"
    failure_error_code: str | None = None
    public_message: str | None = None


@dataclass(frozen=True)
class SpamReviewThresholds:
    vote_threshold: float = 0.4
    auto_ban_threshold: float = 0.8

    def __post_init__(self) -> None:
        _validate_probability("vote_threshold", self.vote_threshold)
        _validate_probability("auto_ban_threshold", self.auto_ban_threshold)
        if self.vote_threshold >= self.auto_ban_threshold:
            raise ValueError("vote_threshold must be lower than auto_ban_threshold")


@dataclass(frozen=True)
class SpamAuthorDisplay:
    telegram_user_id: int | None = None
    username: str | None = None
    full_name: str | None = None


DEFAULT_SPAM_REVIEW_THRESHOLDS = SpamReviewThresholds()


def evaluate_eligibility(input_data: AntiSpamDecisionInput) -> SpamReviewEligibility:
    signals = detect_high_risk_signals(
        message_text=input_data.message_text,
        telegram_user_id=input_data.telegram_user_id,
        observed_at=input_data.observed_at,
        recent_messages=input_data.recent_messages,
    )

    if not input_data.conversation_mode_active:
        return _eligibility(input_data, "conversation_inactive", False, signals)
    if input_data.is_admin:
        return _eligibility(input_data, "admin_exempt", False, signals)
    if input_data.is_bot:
        return _eligibility(input_data, "bot_exempt", False, signals)
    if input_data.telegram_user_id is None:
        return _eligibility(input_data, "non_user_author_exempt", False, signals)
    if _trusted_member_skip_matches(input_data):
        return _eligibility(input_data, "trusted_member_skipped", False, signals)
    if input_data.karma <= 0:
        return _eligibility(input_data, "karma_non_positive", True, signals)
    if signals:
        return _eligibility(input_data, "positive_karma_high_risk", True, signals)
    return _eligibility(input_data, "positive_karma_skipped", False, signals)


def decide_spam_review(
    *,
    eligibility: SpamReviewEligibility,
    spam_probability: float | None,
    karma: int,
    thresholds: SpamReviewThresholds = DEFAULT_SPAM_REVIEW_THRESHOLDS,
) -> SpamPolicyDecision:
    if not eligibility.checked:
        return SpamPolicyDecision(verdict="skipped", recommended_action="none")
    if spam_probability is None or not 0 <= spam_probability <= 1:
        raise ValueError("spam_probability must be between 0 and 1")

    if spam_probability < thresholds.vote_threshold:
        return SpamPolicyDecision(verdict="allow", recommended_action="none")
    if karma <= 0 and spam_probability > thresholds.auto_ban_threshold:
        return SpamPolicyDecision(verdict="spam", recommended_action="delete_and_ban")
    return SpamPolicyDecision(verdict="needs_vote", recommended_action="warn_and_vote")


def with_missing_permission(decision: SpamPolicyDecision) -> SpamPolicyDecision:
    return replace(
        decision,
        recommended_action="warn_missing_permissions",
        action_status="failed_missing_permissions",
        failure_error_code="E503_TELEGRAM_PERMISSION_MISSING",
    )


def build_voting_warning(
    *,
    author: SpamAuthorDisplay,
    spam_probability: float,
) -> str:
    return VOTING_WARNING_TEMPLATE.format(
        display_name=display_name_for_author(author),
        probability=_probability_percent(spam_probability),
    )


def build_auto_ban_warning(
    *,
    author: SpamAuthorDisplay,
    spam_probability: float,
) -> str:
    return AUTO_BAN_WARNING_TEMPLATE.format(
        display_name=ban_display_name_for_author(author),
        probability=_probability_percent(spam_probability),
    )


def build_missing_permission_warning(
    *,
    author: SpamAuthorDisplay,
    spam_probability: float,
) -> str:
    return MISSING_PERMISSION_WARNING_TEMPLATE.format(
        display_name=display_name_for_author(author),
        probability=_probability_percent(spam_probability),
    )


def display_name_for_author(author: SpamAuthorDisplay) -> str:
    if author.username:
        username = author.username.strip()
        return username if username.startswith("@") else f"@{username}"
    if author.full_name:
        return author.full_name.strip()
    if author.telegram_user_id is not None:
        return str(author.telegram_user_id)
    return "unknown"


def ban_display_name_for_author(author: SpamAuthorDisplay) -> str:
    username = _normalized_username(author.username)
    full_name = author.full_name.strip() if author.full_name else ""
    if username and full_name:
        return f"{username} ({full_name})"
    if username:
        return username
    if full_name:
        return full_name
    if author.telegram_user_id is not None:
        return str(author.telegram_user_id)
    return "unknown"


def _normalized_username(username: str | None) -> str:
    if not username:
        return ""
    stripped = username.strip()
    if not stripped:
        return ""
    return stripped if stripped.startswith("@") else f"@{stripped}"


def _eligibility(
    input_data: AntiSpamDecisionInput,
    karma_gate: str,
    checked: bool,
    signals: tuple[str, ...],
) -> SpamReviewEligibility:
    return SpamReviewEligibility(
        conversation_mode_active=input_data.conversation_mode_active,
        is_admin=input_data.is_admin,
        is_bot=input_data.is_bot,
        karma_gate=karma_gate,
        checked=checked,
        high_risk_signals=signals,
    )


def _trusted_member_skip_matches(input_data: AntiSpamDecisionInput) -> bool:
    first_seen_at = input_data.member_first_seen_at
    message_count = input_data.member_message_count
    was_seen_in_spam = input_data.member_was_seen_in_spam
    if first_seen_at is None or message_count is None or was_seen_in_spam is not False:
        return False
    if message_count <= 5:
        return False
    observed_at = _aware_utc(input_data.observed_at)
    first_seen_at = _aware_utc(first_seen_at)
    return observed_at - first_seen_at > timedelta(days=3)


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _probability_percent(spam_probability: float) -> int:
    _validate_probability("spam_probability", spam_probability)
    return round(spam_probability * 100)
