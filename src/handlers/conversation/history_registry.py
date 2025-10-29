"""Track chat identifiers that have conversation history stored in FSM."""

from __future__ import annotations

from typing import Iterable, Set, Tuple

_tracked_chat_ids: Set[int] = set()


def register_chat(chat_id: int) -> None:
    """Remember that the given chat has history data to persist later."""
    _tracked_chat_ids.add(chat_id)


def get_tracked_chat_ids() -> Tuple[int, ...]:
    """Return the chat identifiers that currently have tracked history."""
    return tuple(_tracked_chat_ids)


def bulk_register(chat_ids: Iterable[int]) -> None:
    """Register multiple chat identifiers at once."""
    _tracked_chat_ids.update(chat_ids)

