"""Shared helpers for applying resolved spam vote actions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime
from functools import wraps
from typing import Any, Literal, Protocol

_spam_vote_operation_lock = asyncio.Lock()


def serialize_spam_vote_operation(operation):
    """Serialize vote reads, Telegram actions, and writes in the single bot loop."""
    @wraps(operation)
    async def serialized(*args, **kwargs):
        async with _spam_vote_operation_lock:
            return await operation(*args, **kwargs)

    return serialized


AuditEvent = dict[str, object]
ModerationActionStatus = Literal[
    "ok",
    "already_satisfied",
    "failed_missing_permissions",
    "failed_provider_error",
]
ResolvedActionStatus = Literal[
    "succeeded",
    "already_satisfied",
    "failed_missing_permissions",
    "failed_provider_error",
]

NOT_SPAM_APOLOGY = (
    "приношу извинения что принял ваше сообщение за спам, я еще только учусь"
)
MISSING_PERMISSION_WARNING_TEMPLATE = (
    "Сообщение пользователя {display_name} похоже на спам. Вероятность: "
    "{probability}%.\nНе могу применить действие: недостаточно прав."
)


@dataclass(frozen=True)
class ModerationActionResult:
    status: ModerationActionStatus
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status in {"ok", "already_satisfied"}


class SpamModerationPort(Protocol):
    async def delete_message(
        self,
        chat_id: int,
        message_id: int,
    ) -> ModerationActionResult:
        ...

    async def ban_chat_member(
        self,
        chat_id: int,
        user_id: int,
    ) -> ModerationActionResult:
        ...

    async def send_public_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_to_message_id: int | None = None,
    ) -> ModerationActionResult:
        ...


async def claim_pending_resolution_action(
    repository: Any,
    session: Any,
    *,
    claimed_at: datetime,
) -> Any | None:
    """Claim a pending resolved session before performing Telegram side effects."""
    if session.resolution_action_status != "not_attempted":
        return None
    if hasattr(repository, "claim_pending_resolution_action"):
        return await repository.claim_pending_resolution_action(
            session.vote_session_key,
            claimed_at=claimed_at,
        )
    return session


async def mark_confirmed_spam(
    session: Any,
    *,
    observed_at: datetime,
    database_path: str | None = None,
) -> None:
    """Persist the vote verdict independently of Telegram action success."""
    if session.status != "resolved_spam":
        return
    from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
        GroupMemberStateRepository,
    )

    await GroupMemberStateRepository(database_path).mark_seen_in_spam(
        telegram_chat_id=session.target_message.telegram_chat_id,
        telegram_user_id=session.author.telegram_user_id,
        observed_at=observed_at,
    )


def finalize_session_resolution(
    session: Any,
    results: list[Any],
) -> Any:
    """Set final resolution status from moderation action results."""
    status = "succeeded"
    error_code = None
    for result in results:
        if result.status == "failed_missing_permissions":
            status = "failed_missing_permissions"
            error_code = "E503_TELEGRAM_PERMISSION_MISSING"
            break
        if result.status == "failed_provider_error" and status == "succeeded":
            status = "failed_provider_error"
            error_code = "E503_TELEGRAM_PROVIDER_ERROR"
    return replace(
        session,
        resolution_action_status=status,
        failure_error_code=error_code,
    )


def merge_action_status(
    current_status: str,
    current_error_code: str | None,
    result: Any,
) -> tuple[str, str | None]:
    """Merge one moderation result into callback resolution status."""
    if current_status == "failed_missing_permissions":
        return current_status, current_error_code
    if result.status == "failed_missing_permissions":
        return "failed_missing_permissions", "E503_TELEGRAM_PERMISSION_MISSING"
    if current_status == "failed_provider_error":
        return current_status, current_error_code
    if result.status == "failed_provider_error":
        return "failed_provider_error", "E503_TELEGRAM_PROVIDER_ERROR"
    return current_status, current_error_code


def build_action_event(
    session: Any,
    *,
    created_at: datetime,
    action: str,
    status: str,
    target_message_id: int | None = None,
    target_user_id: int | None = None,
    error_code: str | None = None,
    visible_reply: str | None = None,
) -> AuditEvent:
    message_id = target_message_id or session.target_message.telegram_message_id
    event: AuditEvent = {
        "id": f"spam-action:{session.target_message.telegram_chat_id}:{message_id}:{action}",
        "event_key": (
            f"telegram-group:{session.target_message.telegram_chat_id}:message:"
            f"{message_id}:spam-action:{action}"
        ),
        "event_type": "spam_action_attempted",
        "created_at": created_at.isoformat(),
        "telegram_chat_id": session.target_message.telegram_chat_id,
        "target_message_id": message_id,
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


def moderation_status(result: Any) -> ResolvedActionStatus:
    if result.status == "ok":
        return "succeeded"
    return result.status


def moderation_error_code(result: Any) -> str | None:
    if result.status == "failed_missing_permissions":
        return "E503_TELEGRAM_PERMISSION_MISSING"
    if result.status == "failed_provider_error":
        return "E503_TELEGRAM_PROVIDER_ERROR"
    return None


def review_key_for_session(session: Any) -> str:
    return (
        f"telegram-group:{session.target_message.telegram_chat_id}:message:"
        f"{session.target_message.telegram_message_id}:spam-review"
    )


def missing_permission_warning(
    *,
    display_name: str,
    probability: int,
) -> str:
    return MISSING_PERMISSION_WARNING_TEMPLATE.format(
        display_name=display_name,
        probability=probability,
    )


__all__ = [
    "AuditEvent",
    "MISSING_PERMISSION_WARNING_TEMPLATE",
    "ModerationActionResult",
    "ModerationActionStatus",
    "NOT_SPAM_APOLOGY",
    "SpamModerationPort",
    "build_action_event",
    "claim_pending_resolution_action",
    "finalize_session_resolution",
    "mark_confirmed_spam",
    "merge_action_status",
    "missing_permission_warning",
    "moderation_error_code",
    "moderation_status",
    "review_key_for_session",
    "serialize_spam_vote_operation",
]
