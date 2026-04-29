"""Pure conversation history helpers for the conversation assistant slice."""

from __future__ import annotations

import re
from typing import Any

BRIGADIER_TRIGGER = "бригадир"
NO_REPLY_MARKER = "__NO_REPLY__"


def is_brigadier_trigger(text: str | None) -> bool:
    """Return True when the text contains the brigadier keyword as a word."""
    if not text:
        return False
    return re.search(rf"(?<!\w){re.escape(BRIGADIER_TRIGGER)}(?!\w)", text.casefold()) is not None


def is_no_reply_response(text: str) -> bool:
    """Return True when the model explicitly chose not to speak."""
    cleaned = text.strip()
    if cleaned.startswith("```") and cleaned.endswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    cleaned = cleaned.strip("`\"'").strip()
    return cleaned == NO_REPLY_MARKER


def drop_processed_pending(
    current_pending: list[dict[str, Any]],
    processed_pending: list[dict[str, Any]],
    max_history_messages: int,
) -> list[dict[str, Any]]:
    """Remove the pending entries covered by a processed snapshot."""
    if not processed_pending:
        return current_pending[-max_history_messages:]

    if current_pending[: len(processed_pending)] == processed_pending:
        return current_pending[len(processed_pending) :][-max_history_messages:]

    remaining = list(current_pending)
    for processed_entry in processed_pending:
        try:
            remaining.remove(processed_entry)
        except ValueError:
            continue
    return remaining[-max_history_messages:]
