from __future__ import annotations

import re
from collections.abc import Collection
from typing import Any


_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9._:-]+$")


def validate_pattern(
    field_name: str,
    value: str,
    pattern: re.Pattern[str],
    *,
    min_length: int,
    max_length: int,
) -> None:
    if not min_length <= len(value) <= max_length:
        raise ValueError(
            f"{field_name} must be between {min_length} and {max_length} chars"
        )
    if not pattern.fullmatch(value):
        raise ValueError(f"{field_name} must match {pattern.pattern}")


def validate_identifier(
    field_name: str,
    value: str,
    *,
    max_length: int,
) -> None:
    validate_pattern(
        field_name,
        value,
        _IDENTIFIER_PATTERN,
        min_length=1,
        max_length=max_length,
    )


def validate_enum(field_name: str, value: Any, allowed_values: Collection[str]) -> None:
    if value not in allowed_values:
        joined = "|".join(sorted(allowed_values))
        raise ValueError(f"{field_name} must be one of {joined}")


def validate_const(field_name: str, value: Any, expected: Any) -> None:
    if value != expected:
        raise ValueError(f"{field_name} must be {expected!r}")


def validate_optional_max_length(
    field_name: str,
    value: str | None,
    *,
    max_length: int,
) -> None:
    if value is not None and len(value) > max_length:
        raise ValueError(f"{field_name} must be at most {max_length} chars")


def validate_unique(field_name: str, values: tuple[Any, ...]) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"{field_name} must contain unique items")
