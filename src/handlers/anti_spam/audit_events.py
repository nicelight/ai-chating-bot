"""Audit event helpers for handler-level anti-spam integration."""

from __future__ import annotations

from datetime import datetime
import logging
from typing import Callable, Literal, Protocol

from src.contracts import SpamReview
from src.infrastructure.telegram.moderation import TelegramModerationResult

logger = logging.getLogger(__name__)

AuditEvent = dict[str, object]
AuditSink = Callable[[AuditEvent], None]


class MessageLike(Protocol):
    chat: object
    message_id: int


class NoopAuditSink:
    def __call__(self, event: AuditEvent) -> None:
        if (
            event.get("event_type") == "spam_review_completed"
            and event.get("outcome") == "skipped"
        ):
            logger.debug("L1.1 audit event %s", event)
            return
        logger.info("L1.1 audit event %s", event)


def emit(audit_sink: AuditSink | None, event: AuditEvent) -> None:
    (audit_sink or NoopAuditSink())(event)


def spam_review_event(review: SpamReview, *, outcome: str) -> AuditEvent:
    event: AuditEvent = {
        "id": f"spam-review-event:{review.target_message.telegram_chat_id}:{review.target_message.telegram_message_id}",
        "event_key": (
            f"telegram-group:{review.target_message.telegram_chat_id}:message:"
            f"{review.target_message.telegram_message_id}:spam-review-event"
        ),
        "event_type": "spam_review_completed",
        "created_at": review.created_at.isoformat(),
        "review_key": review.review_key,
        "telegram_chat_id": review.target_message.telegram_chat_id,
        "telegram_message_id": review.target_message.telegram_message_id,
        "author_display_name": review.author.display_name,
        "message_text_retained": True,
        "eligibility_checked": review.eligibility.checked,
        "eligibility_karma_gate": review.eligibility.karma_gate,
        "high_risk_signals": tuple(review.eligibility.high_risk_signals or ()),
        "outcome": outcome,
    }
    if review.author.telegram_user_id is not None:
        event["author_user_id"] = review.author.telegram_user_id
    if review.author.sender_chat_id is not None:
        event["author_sender_chat_id"] = review.author.sender_chat_id
    if review.spam_probability is not None:
        event["spam_probability"] = review.spam_probability
    if review.classifier is not None:
        event["model"] = review.classifier.model
    if review.classifier_failure_error_code is not None:
        event["error_code"] = review.classifier_failure_error_code
    return event


def spam_vote_event(
    vote_session_key: str,
    *,
    created_at: datetime,
    telegram_chat_id: int,
    target_message_id: int,
    event_type: str,
    outcome: str,
    spam_count: int,
    not_spam_count: int,
) -> AuditEvent:
    event_key_suffix = f"{event_type}:{created_at.timestamp():.0f}"
    return {
        "id": f"spam-vote-event:{telegram_chat_id}:{target_message_id}:{event_type}",
        "event_key": (
            f"telegram-group:{telegram_chat_id}:message:{target_message_id}:"
            f"spam-vote-event:{event_key_suffix}"
        ),
        "event_type": event_type,
        "created_at": created_at.isoformat(),
        "vote_session_key": vote_session_key,
        "telegram_chat_id": telegram_chat_id,
        "target_message_id": target_message_id,
        "spam_count": spam_count,
        "not_spam_count": not_spam_count,
        "outcome": outcome,
    }


def spam_action_event(
    *,
    message: MessageLike,
    created_at: datetime,
    action: str,
    status: str,
    visible_reply: str | None = None,
    target_user_id: int | None = None,
    error_code: str | None = None,
) -> AuditEvent:
    chat_id = getattr(message.chat, "id")
    event: AuditEvent = {
        "id": f"spam-action:{chat_id}:{message.message_id}:{action}",
        "event_key": (
            f"telegram-group:{chat_id}:message:{message.message_id}:"
            f"spam-action:{action}"
        ),
        "event_type": "spam_action_attempted",
        "created_at": created_at.isoformat(),
        "telegram_chat_id": chat_id,
        "target_message_id": message.message_id,
        "action": action,
        "status": status,
    }
    if target_user_id is not None:
        event["target_user_id"] = target_user_id
    if error_code is not None:
        event["error_code"] = error_code
    if visible_reply is not None:
        event["visible_reply"] = visible_reply
    return event


def moderation_action_event(
    *,
    message: MessageLike,
    created_at: datetime,
    action: str,
    status: str,
    target_user_id: int,
    error_code: str | None = None,
    mute_until: datetime | None = None,
    rules_message_url: str | None = None,
    visible_reply: str | None = None,
) -> AuditEvent:
    chat_id = getattr(message.chat, "id")
    event: AuditEvent = {
        "id": f"moderation-action:{chat_id}:{message.message_id}:{action}",
        "event_key": (
            f"telegram-group:{chat_id}:message:{message.message_id}:"
            f"moderation-action:{action}"
        ),
        "event_type": "moderation_action_attempted",
        "created_at": created_at.isoformat(),
        "telegram_chat_id": chat_id,
        "target_message_id": message.message_id,
        "target_user_id": target_user_id,
        "action": action,
        "status": status,
    }
    if error_code is not None:
        event["error_code"] = error_code
    if mute_until is not None:
        event["mute_until"] = mute_until.isoformat()
    if rules_message_url is not None:
        event["rules_message_url"] = rules_message_url
    if visible_reply is not None:
        event["visible_reply"] = visible_reply
    return event


def action_event_from_moderation(
    *,
    message: MessageLike,
    created_at: datetime,
    action: str,
    result: TelegramModerationResult,
    target_user_id: int | None = None,
) -> AuditEvent:
    error_code = None
    if result.status == "failed_missing_permissions":
        error_code = "E503_TELEGRAM_PERMISSION_MISSING"
    elif result.status == "failed_provider_error":
        error_code = "E503_TELEGRAM_PROVIDER_ERROR"
    return spam_action_event(
        message=message,
        created_at=created_at,
        action=action,
        status=moderation_status(result.status),
        target_user_id=target_user_id,
        error_code=error_code,
    )


def review_outcome(review: SpamReview) -> str:
    if review.verdict == "skipped":
        return "skipped"
    if review.verdict == "allow":
        return "allowed"
    if review.verdict == "needs_vote":
        return "vote_started"
    if review.verdict == "spam":
        return "auto_action_requested"
    if review.verdict == "classifier_failed":
        return "classifier_failed"
    return "skipped"


def moderation_status(status: str) -> Literal[
    "succeeded",
    "already_satisfied",
    "failed_missing_permissions",
    "failed_provider_error",
]:
    if status == "ok":
        return "succeeded"
    if status == "already_satisfied":
        return "already_satisfied"
    if status == "failed_missing_permissions":
        return "failed_missing_permissions"
    return "failed_provider_error"


__all__ = [
    "AuditEvent",
    "AuditSink",
    "NoopAuditSink",
    "action_event_from_moderation",
    "emit",
    "moderation_status",
    "moderation_action_event",
    "review_outcome",
    "spam_action_event",
    "spam_review_event",
    "spam_vote_event",
]
