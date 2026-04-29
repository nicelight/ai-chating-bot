from __future__ import annotations

from datetime import datetime


def validate_telegram_user_id(field_name: str, value: int) -> None:
    if value < 1:
        raise ValueError(f"{field_name} must be at least 1")


def validate_probability(field_name: str, value: float | None) -> None:
    if value is None or not 0 <= value <= 1:
        raise ValueError(f"{field_name} must be between 0 and 1")


def validate_optional_probability(field_name: str, value: float | None) -> None:
    if value is not None and not 0 <= value <= 1:
        raise ValueError(f"{field_name} must be between 0 and 1")


def validate_non_negative_count(field_name: str, value: int) -> None:
    if value < 0:
        raise ValueError(f"{field_name} must be at least 0")


def validate_datetime(field_name: str, value: datetime) -> None:
    if not isinstance(value, datetime):
        raise ValueError(f"{field_name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")


def validate_optional_datetime(field_name: str, value: datetime | None) -> None:
    if value is not None:
        validate_datetime(field_name, value)
