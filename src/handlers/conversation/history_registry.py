"""Track chat identifiers that have conversation history stored in FSM."""

from __future__ import annotations

import logging
from typing import Iterable, Set, Tuple

logger = logging.getLogger(__name__)

_tracked_chat_ids: Set[int] = set()


def register_chat(chat_id: int) -> None:
    """Remember that the given chat has history data to persist later."""
    before = len(_tracked_chat_ids)
    _tracked_chat_ids.add(chat_id)
    if len(_tracked_chat_ids) != before:
        logger.debug("Registered chat_id=%s for history snapshotting", chat_id)


def get_tracked_chat_ids() -> Tuple[int, ...]:
    """Return the chat identifiers that currently have tracked history."""
    return tuple(_tracked_chat_ids)


def bulk_register(chat_ids: Iterable[int]) -> None:
    """Register multiple chat identifiers at once."""
    _tracked_chat_ids.update(chat_ids)
