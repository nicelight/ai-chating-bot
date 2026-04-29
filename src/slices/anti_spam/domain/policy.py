"""Pure anti-spam policy primitives."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from typing import Literal


HighRiskSignal = Literal[
    "contains_url",
    "contains_telegram_invite",
    "repeated_same_text_by_author_within_10_min",
    "contains_scam_keyword",
]


SCAM_KEYWORDS: tuple[str, ...] = (
    "airdrop",
    "giveaway",
    "free money",
    "казино",
    "ставки",
    "заработок",
    "подработка",
    "пишите в лс",
    "инвестиции",
    "доход",
    "крипта",
    "быстрый заработок",
)

REPEAT_WINDOW = timedelta(minutes=10)

_URL_RE = re.compile(
    r"(?i)\b(?:https?://|www\.)\S+|\b[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+(?:/[^\s]*)?"
)
_TELEGRAM_INVITE_RE = re.compile(
    r"(?i)(?:https?://)?(?:t\.me|telegram\.me)/(?:joinchat/|\+)[A-Za-z0-9_-]+"
    r"|tg://join\?invite=[A-Za-z0-9_-]+"
)
_SPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class RecentMessageObservation:
    """Storage-free input for comparing recent messages by one author."""

    telegram_user_id: int
    text: str
    observed_at: datetime
    telegram_message_id: int | None = None


def detect_high_risk_signals(
    *,
    message_text: str,
    telegram_user_id: int | None,
    observed_at: datetime,
    recent_messages: tuple[RecentMessageObservation, ...] = (),
) -> tuple[HighRiskSignal, ...]:
    """Return deterministic high-risk signals in policy order."""

    signals: list[HighRiskSignal] = []
    normalized_text = _normalize_message_text(message_text)
    lowered_text = normalized_text.lower()

    if _URL_RE.search(message_text):
        signals.append("contains_url")
    if _TELEGRAM_INVITE_RE.search(message_text):
        signals.append("contains_telegram_invite")
    if telegram_user_id is not None and _has_recent_repeat(
        telegram_user_id=telegram_user_id,
        normalized_text=normalized_text,
        observed_at=observed_at,
        recent_messages=recent_messages,
    ):
        signals.append("repeated_same_text_by_author_within_10_min")
    if any(keyword in lowered_text for keyword in SCAM_KEYWORDS):
        signals.append("contains_scam_keyword")

    return tuple(signals)


def _has_recent_repeat(
    *,
    telegram_user_id: int,
    normalized_text: str,
    observed_at: datetime,
    recent_messages: tuple[RecentMessageObservation, ...],
) -> bool:
    if not normalized_text:
        return False

    window_start = observed_at - REPEAT_WINDOW
    for observation in recent_messages:
        if observation.telegram_user_id != telegram_user_id:
            continue
        if not window_start <= observation.observed_at <= observed_at:
            continue
        if _normalize_message_text(observation.text) == normalized_text:
            return True
    return False


def _normalize_message_text(text: str) -> str:
    return _SPACE_RE.sub(" ", text.strip()).casefold()
