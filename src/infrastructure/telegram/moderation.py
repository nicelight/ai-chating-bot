"""Telegram moderation action adapters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from aiogram.types import ChatPermissions

TelegramModerationStatus = Literal[
    "ok",
    "already_satisfied",
    "failed_missing_permissions",
    "failed_provider_error",
]


@dataclass(frozen=True)
class TelegramModerationResult:
    """Result of a Telegram moderation action."""

    status: TelegramModerationStatus
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status in {"ok", "already_satisfied"}


async def delete_message(
    bot: Any,
    chat_id: int,
    message_id: int,
) -> TelegramModerationResult:
    """Delete a Telegram message and map provider errors to stable statuses."""
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception as exc:  # noqa: BLE001 - Telegram client types vary in tests.
        return _map_telegram_error(exc, already_satisfied_on_missing_message=True)
    return TelegramModerationResult(status="ok")


async def permanently_ban_chat_member(
    bot: Any,
    chat_id: int,
    user_id: int,
) -> TelegramModerationResult:
    """Ban a Telegram chat member without an expiration timestamp."""
    try:
        await bot.ban_chat_member(chat_id=chat_id, user_id=user_id, until_date=None)
    except Exception as exc:  # noqa: BLE001 - Telegram client types vary in tests.
        return _map_telegram_error(exc)
    return TelegramModerationResult(status="ok")


async def mute_chat_member_until(
    bot: Any,
    chat_id: int,
    user_id: int,
    until_date: datetime,
) -> TelegramModerationResult:
    """Mute a Telegram chat member until the supplied timestamp."""
    try:
        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=until_date,
        )
    except Exception as exc:  # noqa: BLE001 - Telegram client types vary in tests.
        return _map_telegram_error(exc)
    return TelegramModerationResult(status="ok")


def _map_telegram_error(
    exc: Exception,
    *,
    already_satisfied_on_missing_message: bool = False,
) -> TelegramModerationResult:
    message = str(exc)
    normalized = message.casefold()

    if already_satisfied_on_missing_message and _is_missing_message_error(normalized):
        return TelegramModerationResult(
            status="already_satisfied",
            error=message,
        )

    if _is_missing_permission_error(normalized):
        return TelegramModerationResult(
            status="failed_missing_permissions",
            error=message,
        )

    return TelegramModerationResult(status="failed_provider_error", error=message)


def _is_missing_message_error(message: str) -> bool:
    return any(
        marker in message
        for marker in (
            "message to delete not found",
            "message not found",
            "message_id_invalid",
        )
    )


def _is_missing_permission_error(message: str) -> bool:
    return any(
        marker in message
        for marker in (
            "not enough rights",
            "not enough permissions",
            "bot is not an administrator",
            "have no rights",
            "can't remove chat owner",
            "user is an administrator",
            "message can't be deleted",
        )
    )


__all__ = [
    "TelegramModerationResult",
    "TelegramModerationStatus",
    "delete_message",
    "mute_chat_member_until",
    "permanently_ban_chat_member",
]
