"""Pure DTO mappers for conversation assistant application state."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from src.contracts import Cadence, ConversationSession, TelegramGroupOwner


DEFAULT_HISTORY_WINDOW_LIMIT = 100
DEFAULT_MESSAGE_PERIOD = 1
DEFAULT_INACTIVITY_TIMEOUT_SECONDS = 5


def conversation_session_from_current_settings(
    settings: Mapping[str, Any] | object,
    *,
    telegram_chat_id: int | None = None,
    group_title: str | None = None,
    role: str | None = None,
    goal: str | None = None,
    history: Sequence[Mapping[str, Any]] | None = None,
    session_state: Mapping[str, Any] | object | None = None,
    created_at: datetime | None = None,
) -> ConversationSession:
    """Materialize a ConversationSession from current settings-compatible data."""

    del history

    chat_id = _telegram_chat_id(settings, telegram_chat_id)
    session_id = f"telegram-group:{chat_id}:conversation"
    created = (
        _coerce_datetime(_read(settings, "created_at"), "created_at")
        if created_at is None
        else created_at
    )
    if created is None:
        created = datetime.now(timezone.utc)

    state_last_message = _read_optional(session_state, "last_message_at")
    last_message = _coerce_datetime(
        state_last_message
        if state_last_message is not None
        else _read(settings, "last_message_at", _read(settings, "last_message_time")),
        "last_message_at",
    )

    history_window_limit = _coerce_int(
        _read_optional(session_state, "history_window_limit"),
        "history_window_limit",
        default=DEFAULT_HISTORY_WINDOW_LIMIT,
    )

    explicit_status = _read(settings, "assistant_status")
    assistant_status = (
        explicit_status
        if explicit_status is not None
        else ("active" if _coerce_bool(_read(settings, "is_active", False)) else "inactive")
    )

    return ConversationSession(
        id=session_id,
        session_key=session_id,
        created_at=created,
        owner=TelegramGroupOwner(telegram_chat_id=chat_id, title=group_title),
        telegram_chat_id=chat_id,
        assistant_status=assistant_status,
        cadence=Cadence(
            message_period=_coerce_int(
                _read(settings, "message_period"),
                "message_period",
                default=DEFAULT_MESSAGE_PERIOD,
            ),
            inactivity_timeout_seconds=_coerce_int(
                _read(settings, "inactivity_timeout_seconds", _read(settings, "inactivity_timeout")),
                "inactivity_timeout_seconds",
                default=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
            ),
        ),
        role=_optional_text(role if role is not None else _read(settings, "role")),
        goal=_optional_text(goal if goal is not None else _read(settings, "goal")),
        history_window_limit=history_window_limit,
        last_message_at=last_message,
    )


def _read(source: Mapping[str, Any] | object, name: str, default: Any = None) -> Any:
    if isinstance(source, Mapping):
        return source.get(name, default)
    return getattr(source, name, default)


def _read_optional(
    source: Mapping[str, Any] | object | None,
    name: str,
    default: Any = None,
) -> Any:
    if source is None:
        return default
    return _read(source, name, default)


def _telegram_chat_id(
    settings: Mapping[str, Any] | object,
    explicit_chat_id: int | None,
) -> int:
    value = explicit_chat_id
    if value is None:
        value = _read(settings, "telegram_chat_id", _read(settings, "chat_id"))
    if value is None:
        raise ValueError("telegram_chat_id is required")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("telegram_chat_id must be an integer") from exc


def _coerce_datetime(value: Any, field_name: str) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            return None
        if normalized.endswith("Z"):
            normalized = f"{normalized[:-1]}+00:00"
        try:
            return datetime.fromisoformat(normalized)
        except ValueError as exc:
            raise ValueError(f"{field_name} must be a datetime or ISO datetime string") from exc
    raise ValueError(f"{field_name} must be a datetime or ISO datetime string")


def _coerce_int(value: Any, field_name: str, *, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be an integer") from exc


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().casefold() in {"1", "true", "yes", "on"}
    return bool(value)


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("text fields must be strings")
    return value if value.strip() else None
