"""Pure DTO mappers for admin control application state."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from src.contracts import AdminPolicy, GroupControlProfile, TelegramGroupOwner
from src.contracts.telegram import normalize_group_username


DEFAULT_CONTROLLED_SLICES = (
    "conversation_assistant",
    "admin_control",
    "anti_spam",
    "participant_reputation",
    "moderation",
    "daily_quiz",
)
DEFAULT_ACCEPTED_ADMIN_ROLES = ("creator", "administrator")


def group_control_profile_from_current_settings(
    settings: Mapping[str, Any] | object,
    *,
    telegram_chat_id: int | None = None,
    group_title: str | None = None,
    created_at: datetime | None = None,
) -> GroupControlProfile:
    """Materialize a GroupControlProfile from current settings-compatible data."""

    chat_id = _telegram_chat_id(settings, telegram_chat_id)
    profile_id = f"telegram-group:{chat_id}:control"
    created = (
        _coerce_datetime(_read(settings, "created_at"), "created_at")
        if created_at is None
        else created_at
    )
    if created is None:
        created = datetime.now(timezone.utc)

    redirection_group = _optional_redirection_group(
        _read(settings, "redirection_group")
    )

    return GroupControlProfile(
        id=profile_id,
        profile_key=profile_id,
        created_at=created,
        owner=TelegramGroupOwner(telegram_chat_id=chat_id, title=group_title),
        telegram_chat_id=chat_id,
        controlled_slices=DEFAULT_CONTROLLED_SLICES,
        admin_policy=AdminPolicy(accepted_admin_roles=DEFAULT_ACCEPTED_ADMIN_ROLES),
        status_visible_to_members=True,
        replies_cap=_optional_int(_read(settings, "replies_cap"), "replies_cap"),
        redirection_group=redirection_group,
        anti_spam_public_ban_reports_enabled=_optional_bool(
            _read(
                settings,
                "anti_spam_public_ban_reports_enabled",
                _read(settings, "auto_ban_report_enabled", True),
            ),
            "anti_spam_public_ban_reports_enabled",
        ),
        anti_spam_vote_threshold_percent=_threshold_percent(
            _read(
                settings,
                "anti_spam_vote_threshold_percent",
                _read(settings, "spam_vote_threshold"),
            ),
            "anti_spam_vote_threshold_percent",
        ),
        anti_spam_auto_ban_threshold_percent=_threshold_percent(
            _read(
                settings,
                "anti_spam_auto_ban_threshold_percent",
                _read(settings, "spam_auto_ban_threshold"),
            ),
            "anti_spam_auto_ban_threshold_percent",
        ),
        moderation_rules_message_url=_optional_rules_url(
            _read(settings, "moderation_rules_message_url")
        ),
        moderation_censure_enabled=_optional_bool(
            _read(settings, "moderation_censure_enabled", True),
            "moderation_censure_enabled",
        ),
        multi_agent_enabled=_optional_bool(
            _read(settings, "multi_agent_enabled", False),
            "multi_agent_enabled",
        ),
        daily_quiz_enabled=_optional_bool(
            _read(settings, "daily_quiz_enabled", True),
            "daily_quiz_enabled",
        ),
        daily_quiz_thematic=_optional_text(
            _read(settings, "daily_quiz_thematic"),
            "daily_quiz_thematic",
            max_length=512,
        ),
        daily_quiz_vote_time_minutes=_optional_int(
            _read(settings, "daily_quiz_vote_time_minutes"),
            "daily_quiz_vote_time_minutes",
        ),
        daily_quiz_pin_enabled=_optional_bool(
            _read(settings, "daily_quiz_pin_enabled", True),
            "daily_quiz_pin_enabled",
        ),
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


def _optional_int(value: Any, field_name: str) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be an integer") from exc


def _optional_redirection_group(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("redirection_group must be a string")
    normalized = normalize_group_username(value)
    if normalized == "@deaf_gif_bot":
        return None
    return normalized


def _optional_bool(value: Any, field_name: str) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    raise ValueError(f"{field_name} must be a boolean")


def _optional_rules_url(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("moderation_rules_message_url must be a string")
    normalized = value.strip()
    if not 1 <= len(normalized) <= 512:
        raise ValueError("moderation_rules_message_url must be between 1 and 512 chars")
    return normalized


def _optional_text(value: Any, field_name: str, *, max_length: int) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    normalized = value.strip()
    if not normalized:
        return None
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} must be at most {max_length} chars")
    return normalized


def _threshold_percent(value: Any, field_name: str) -> int | None:
    if value is None or value == "":
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be numeric") from exc
    if 0 <= numeric <= 1:
        numeric *= 100
    percent = round(numeric)
    if not 0 <= percent <= 100:
        raise ValueError(f"{field_name} must be between 0 and 100")
    return percent
