from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

from src.contracts._validation import validate_const


TELEGRAM_PUBLIC_GROUP_USERNAME_PATTERN = r"[A-Za-z0-9_]{5,32}"
TELEGRAM_PUBLIC_GROUP_PATTERN = re.compile(
    rf"^@{TELEGRAM_PUBLIC_GROUP_USERNAME_PATTERN}$"
)
TELEGRAM_USER_USERNAME_PATTERN = TELEGRAM_PUBLIC_GROUP_USERNAME_PATTERN
TELEGRAM_USER_PATTERN = re.compile(rf"^@{TELEGRAM_USER_USERNAME_PATTERN}$")


def normalize_group_username(raw_value: str | None) -> str | None:
    """Normalize a Telegram group username to canonical '@name' form."""
    if not raw_value:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    username = cleaned[1:] if cleaned.startswith("@") else cleaned
    username = username.strip()
    if not username:
        return None
    return f"@{username.casefold()}"


def is_public_group_username(value: str) -> bool:
    """Return True when value is a canonical Telegram public group username."""
    return bool(TELEGRAM_PUBLIC_GROUP_PATTERN.fullmatch(value))


def parse_public_group_username(raw_value: str) -> str | None:
    """Extract canonical @groupname from supported Telegram public group inputs."""
    value = raw_value.strip()
    if not value:
        return None

    if value.startswith("@"):
        normalized = normalize_group_username(value)
        if normalized and is_public_group_username(normalized):
            return normalized
        return None

    t_me_match = re.fullmatch(
        rf"https?://t\.me/({TELEGRAM_PUBLIC_GROUP_USERNAME_PATTERN})/?",
        value,
        flags=re.IGNORECASE,
    )
    if t_me_match:
        return f"@{t_me_match.group(1).casefold()}"

    web_match = re.fullmatch(
        rf"https?://web\.telegram\.org/k/#@({TELEGRAM_PUBLIC_GROUP_USERNAME_PATTERN})/?",
        value,
        flags=re.IGNORECASE,
    )
    if web_match:
        return f"@{web_match.group(1).casefold()}"

    return None


def normalize_user_username(raw_value: str | None) -> str | None:
    """Normalize a Telegram user username to canonical '@name' form."""
    if not raw_value:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    username = cleaned[1:] if cleaned.startswith("@") else cleaned
    username = username.strip()
    if not username:
        return None
    return f"@{username.casefold()}"


def is_telegram_user_username(value: str) -> bool:
    """Return True when value is a canonical Telegram user username."""
    return bool(TELEGRAM_USER_PATTERN.fullmatch(value))


def parse_telegram_user_username(raw_value: str) -> str | None:
    """Parse a Telegram user @username token."""
    value = raw_value.strip()
    if not value.startswith("@"):
        return None
    normalized = normalize_user_username(value)
    if normalized and is_telegram_user_username(normalized):
        return normalized
    return None


@dataclass(frozen=True)
class TelegramGroupOwner:
    """Owner object shared by group-scoped contracts."""

    telegram_chat_id: int
    title: str | None = None
    type: Literal["telegram_group"] = "telegram_group"

    def __post_init__(self) -> None:
        validate_const("owner.type", self.type, "telegram_group")
        if self.title is not None and not 1 <= len(self.title) <= 255:
            raise ValueError("owner.title must be between 1 and 255 chars")
