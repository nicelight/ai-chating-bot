"""Telegram actor helpers shared by handlers."""

from __future__ import annotations

from typing import Any


GROUP_ANONYMOUS_BOT_USER_ID = 1087968824


def is_group_anonymous_bot_user(user: Any) -> bool:
    """Return True for Telegram's anonymous group admin service user."""
    return (
        getattr(user, "id", None) == GROUP_ANONYMOUS_BOT_USER_ID
        and bool(getattr(user, "is_bot", False))
    )


def reputation_reaction_actor_user_id(reaction_update: Any) -> int | None:
    """Return the stable actor id used for reputation reaction idempotency."""
    user = getattr(reaction_update, "user", None)
    user_id = getattr(user, "id", None)
    if isinstance(user_id, int) and user_id > 0 and not getattr(user, "is_bot", False):
        return user_id

    actor_chat = getattr(reaction_update, "actor_chat", None)
    actor_chat_id = getattr(actor_chat, "id", None)
    chat = getattr(reaction_update, "chat", None)
    chat_id = getattr(chat, "id", None)
    if isinstance(actor_chat_id, int) and actor_chat_id == chat_id:
        return GROUP_ANONYMOUS_BOT_USER_ID
    return None
