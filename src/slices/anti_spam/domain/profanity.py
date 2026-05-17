"""Deterministic profanity detection for moderation authority."""

from __future__ import annotations

import re

from src.contracts import ProfanityAssessment


_HOMOGLYPHS = str.maketrans(
    {
        "a": "а",
        "c": "с",
        "e": "е",
        "i": "и",
        "o": "о",
        "p": "р",
        "x": "х",
        "y": "у",
        "3": "з",
        "6": "б",
        "@": "а",
    }
)
_LETTER = r"[a-zа-яё0-9@]"
_SEP = r"[^a-zа-яё0-9@]*"

_DIRECT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![а-я])бля(?:д|т|$)"),
    re.compile(r"х[уy][йеияюё]"),
    re.compile(r"п[иi1!][з3]д"),
    re.compile(r"(?:^|за|на|вы|по|про|до|от|под|пере|раз)[её]б(?:а|л|н|т|у|и|с|ы)"),
)

_OBFUSCATED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"(?<!{_LETTER})б{_SEP}л{_SEP}я(?:{_SEP}(?:д|т|ь)|(?=$))"),
    re.compile(rf"х{_SEP}у{_SEP}[йеияю]"),
    re.compile(rf"п{_SEP}и{_SEP}з{_SEP}д"),
    re.compile(
        rf"(?<!{_LETTER})(?:за|на|вы|по|про|до|от|под|пере|раз)?[её]"
        rf"{_SEP}б{_SEP}(?:а|л|н|т|у|и|с|ы)"
    ),
)


def assess_deterministic_profanity(message_text: str) -> ProfanityAssessment | None:
    """Return an authoritative profanity assessment for clear deterministic hits."""
    normalized = _normalize(message_text)
    compact = _compact(normalized)
    if _matches_any(_DIRECT_PATTERNS, compact):
        return ProfanityAssessment(
            present=True,
            obfuscated=False,
            severity="strong",
            confidence=1.0,
        )
    if _matches_any(_OBFUSCATED_PATTERNS, normalized):
        return ProfanityAssessment(
            present=True,
            obfuscated=True,
            severity="strong",
            confidence=1.0,
        )
    return None


def _normalize(value: str) -> str:
    return value.lower().replace("ё", "е").translate(_HOMOGLYPHS)


def _compact(value: str) -> str:
    return re.sub(r"[^а-я0-9]+", " ", value)


def _matches_any(patterns: tuple[re.Pattern[str], ...], value: str) -> bool:
    return any(pattern.search(value) is not None for pattern in patterns)


__all__ = ["assess_deterministic_profanity"]
