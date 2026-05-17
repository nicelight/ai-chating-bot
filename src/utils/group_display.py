"""Helpers for stable human-readable group labels in logs."""

from __future__ import annotations

import aiosqlite

import src.config as config


async def resolve_group_display_name(group_name: str | None) -> str | None:
    """Resolve numeric Telegram chat labels to stored group titles when possible."""
    cleaned = _clean_label(group_name)
    if cleaned is None or not _looks_like_chat_id(cleaned):
        return cleaned

    try:
        chat_id = int(cleaned)
    except ValueError:
        return cleaned

    try:
        async with aiosqlite.connect(config.DATABASE_PATH) as db:
            cursor = await db.execute(
                """
                SELECT title, username
                FROM AllowedClientGroups
                WHERE telegram_chat_id = ?
                LIMIT 1
                """,
                (chat_id,),
            )
            row = await cursor.fetchone()
    except aiosqlite.OperationalError as exc:
        if "no such table" in str(exc) or "no such column" in str(exc):
            return cleaned
        raise

    if row is None:
        return cleaned
    return _clean_label(row[0]) or _clean_label(row[1]) or cleaned


def _clean_label(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned or None


def _looks_like_chat_id(value: str) -> bool:
    return value.startswith("-100") and value[4:].isdigit()


__all__ = ["resolve_group_display_name"]
