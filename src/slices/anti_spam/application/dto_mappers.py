"""Pure DTO mappers for anti-spam application assessments."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from src.contracts import SpamActor, SpamAssessment, SpamTarget, TelegramGroupOwner


DEFAULT_REPLIES_CAP = 10


def spam_assessment_from_direct_reply_cap_decision(
    settings: Mapping[str, Any] | object,
    *,
    telegram_chat_id: int | None = None,
    telegram_message_id: int,
    telegram_user_id: int | None = None,
    previous_direct_replies: int,
    is_global_redirection_chat: bool = False,
    group_title: str | None = None,
    created_at: datetime | None = None,
) -> SpamAssessment:
    """Materialize a SpamAssessment for the direct-reply cap decision."""

    chat_id = _telegram_chat_id(settings, telegram_chat_id)
    message_id = _coerce_int(telegram_message_id, "telegram_message_id")
    previous_replies = _coerce_int(
        previous_direct_replies,
        "previous_direct_replies",
    )
    replies_cap = _coerce_int(
        _read(settings, "replies_cap", DEFAULT_REPLIES_CAP),
        "replies_cap",
    )
    capped = not is_global_redirection_chat and previous_replies >= replies_cap
    created = created_at if created_at is not None else datetime.now(timezone.utc)

    reason = (
        f"direct reply cap reached: {previous_replies}/{replies_cap}"
        if capped
        else f"direct reply cap not reached: {previous_replies}/{replies_cap}"
    )

    return SpamAssessment(
        id=f"telegram-group:{chat_id}:message:{message_id}:direct-reply-cap",
        assessment_key=(
            f"telegram-group:{chat_id}:message:{message_id}:spam-assessment"
        ),
        created_at=created,
        owner=TelegramGroupOwner(telegram_chat_id=chat_id, title=group_title),
        actor=SpamActor(type="system"),
        target=SpamTarget(
            type="message",
            telegram_chat_id=chat_id,
            telegram_message_id=message_id,
            telegram_user_id=telegram_user_id,
        ),
        verdict="suspicious" if capped else "allow",
        confidence=1.0,
        recommended_action="warn" if capped else "none",
        reasons=(reason,),
    )


def _read(source: Mapping[str, Any] | object, name: str, default: Any = None) -> Any:
    if isinstance(source, Mapping):
        return source.get(name, default)
    return getattr(source, name, default)


def _telegram_chat_id(
    settings: Mapping[str, Any] | object,
    explicit_chat_id: int | None,
) -> int:
    value = explicit_chat_id
    if value is None:
        value = _read(settings, "telegram_chat_id", _read(settings, "chat_id"))
    if value is None:
        raise ValueError("telegram_chat_id is required")
    return _coerce_int(value, "telegram_chat_id")


def _coerce_int(value: Any, field_name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be an integer") from exc
