"""Stateless message context helpers for conversation handlers."""

from __future__ import annotations

from typing import Any

from aiogram.types import Message


def get_author_name(message: Message) -> str:
    """Determine the display name for a message sender with sensible fallbacks."""
    if message.from_user and message.from_user.full_name:
        return message.from_user.full_name
    if message.sender_chat and message.sender_chat.title:
        return message.sender_chat.title
    return "бродяга"


def get_group_name(message: Message) -> str:
    """Return the group's title or fall back to its chat identifier."""
    chat = message.chat
    if chat and chat.title:
        return chat.title
    full_name = getattr(chat, "full_name", None) if chat else None
    if full_name:
        return full_name
    return str(chat.id if chat else "unknown")


def get_author_id(message: Message) -> int | None:
    """Return a stable sender identifier for users and sender chats."""
    if message.from_user:
        return message.from_user.id
    if message.sender_chat:
        return message.sender_chat.id
    return None


def extract_message_text(message: Message) -> str:
    """Extract text payload used for history and prompting."""
    if message.text:
        return message.text
    if message.caption:
        return message.caption
    return ""


def find_message_author_id(
    history: list[dict[str, Any]],
    pending_history: list[dict[str, Any]],
    message_id: int,
) -> int | None:
    """Find a user author id previously stored in conversation history metadata."""
    for entry in [*reversed(history), *reversed(pending_history)]:
        if entry.get("message_id") != message_id:
            continue
        author_id = entry.get("author_id")
        if isinstance(author_id, int) and author_id > 0:
            return author_id
        return None
    return None


def reaction_debug_payload(reactions: Any) -> tuple[str, ...]:
    """Return compact reaction payload for DEBUG logs."""
    if reactions is None:
        return ()
    emojis: list[str] = []
    for reaction in reactions:
        emoji = getattr(reaction, "emoji", None)
        reaction_type = getattr(reaction, "type", None)
        if isinstance(emoji, str):
            emojis.append(emoji)
        elif reaction_type is not None:
            emojis.append(str(reaction_type))
        else:
            emojis.append(type(reaction).__name__)
    return tuple(emojis)


def reputation_target_label(user: Any = None, *, user_id: int | None = None, display_name: str | None = None) -> str:
    username = getattr(user, "username", None)
    if isinstance(username, str) and username.strip():
        return "@" + username.strip().lstrip("@")
    name = getattr(user, "full_name", None) or display_name
    if isinstance(name, str) and name.strip():
        return name.strip()
    return str(user_id if user_id is not None else "неизвестный пользователь")


def reputation_confirmation_text(result: Any, target_label: str | None = None) -> str | None:
    """Build public confirmation only for a fresh reputation change."""
    event = getattr(result, "event", None)
    outcome = getattr(event, "outcome", None)
    if event is None or outcome not in {"karma_incremented", "karma_decremented"}:
        return None
    reputation = getattr(result, "reputation", None)
    karma = getattr(reputation, "karma", None)
    label = target_label or reputation_target_label(
        user_id=getattr(event, "target_user_id", None),
        display_name=getattr(reputation, "display_name", None),
    )
    delta = getattr(event, "karma_delta", -1 if outcome == "karma_decremented" else 1)
    text = f"Карма {label} изменена на {delta:+d}."
    if isinstance(karma, int):
        text += f" Текущая карма: {karma}."
    return text


__all__ = [
    "extract_message_text",
    "find_message_author_id",
    "get_author_id",
    "get_author_name",
    "get_group_name",
    "reaction_debug_payload",
    "reputation_confirmation_text",
    "reputation_target_label",
]
