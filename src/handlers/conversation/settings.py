"""Database helpers for conversation settings management."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import aiosqlite

from src.config import DATABASE_PATH

from .constants import (
    DEFAULT_INACTIVITY_TIMEOUT,
    DEFAULT_MESSAGE_PERIOD,
    DEFAULT_REDIRECTION_GROUP,
    DEFAULT_REPLIES_CAP,
)


def normalize_group_username(raw_value: str | None) -> str | None:
    """Normalize a Telegram group username to canonical '@name' form."""
    if not raw_value:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    username = cleaned[1:] if cleaned.startswith("@") else cleaned
    username = username.strip()
    if not username:
        return None
    return f"@{username.casefold()}"


async def get_or_create_group(chat_id: int) -> int:
    """Get the group's internal ID, creating it if absent."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute("SELECT id FROM Groups WHERE telegram_chat_id = ?", (chat_id,))
        row = await cursor.fetchone()
        if row:
            return row[0]

        cursor = await db.execute("INSERT INTO Groups (telegram_chat_id) VALUES (?)", (chat_id,))
        await db.commit()
        return cursor.lastrowid


async def set_conversation_status(group_id: int, is_active: bool) -> None:
    """Enable or disable conversation mode for a group."""
    is_active_flag = 1 if is_active else 0
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, is_active, message_count)
            VALUES (?, ?, ?)
            ON CONFLICT(group_id)
            DO UPDATE SET is_active = excluded.is_active, message_count = excluded.message_count
            """,
            (group_id, is_active_flag, 0),
        )
        await db.execute(
            "UPDATE Groups SET is_conversation_active = ? WHERE id = ?",
            (is_active_flag, group_id),
        )
        await db.commit()


async def set_role(group_id: int, role: str) -> None:
    """Persist a custom role/persona for the group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, role)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET role = excluded.role
            """,
            (group_id, role),
        )
        await db.commit()


async def set_goal(group_id: int, goal: str) -> None:
    """Persist a goal for the group conversation."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, goal)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET goal = excluded.goal
            """,
            (group_id, goal),
        )
        await db.commit()


async def set_message_period(group_id: int, message_period: int) -> None:
    """Configure how many messages must pass before the bot may respond."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, message_period)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET message_period = excluded.message_period
            """,
            (group_id, message_period),
        )
        await db.commit()


async def set_inactivity_timeout(group_id: int, timeout_seconds: int) -> None:
    """Configure inactivity timeout for proactive responses."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, inactivity_timeout)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET inactivity_timeout = excluded.inactivity_timeout
            """,
            (group_id, timeout_seconds),
        )
        await db.commit()


async def set_replies_cap(group_id: int, replies_cap: int) -> None:
    """Configure maximum direct replies per user in local history."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, replies_cap)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET replies_cap = excluded.replies_cap
            """,
            (group_id, replies_cap),
        )
        await db.commit()


async def set_redirection_group(group_id: int, redirection_group: str) -> None:
    """Persist canonical redirection group username."""
    normalized = normalize_group_username(redirection_group)
    if not normalized:
        return
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, redirection_group)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET redirection_group = excluded.redirection_group
            """,
            (group_id, normalized),
        )
        await db.commit()


async def get_conversation_settings(group_id: int) -> dict[str, Any]:
    """Fetch conversation settings for a group with environment defaults."""
    defaults = {
        "is_active": False,
        "message_count": 0,
        "message_period": DEFAULT_MESSAGE_PERIOD,
        "inactivity_timeout": DEFAULT_INACTIVITY_TIMEOUT,
        "last_message_time": None,
        "replies_cap": DEFAULT_REPLIES_CAP,
        "redirection_group": DEFAULT_REDIRECTION_GROUP,
    }

    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            """
            SELECT
                acs.is_active,
                acs.message_count,
                acs.message_period,
                acs.inactivity_timeout,
                acs.last_message_time,
                acs.replies_cap,
                acs.redirection_group,
                g.is_conversation_active
            FROM Groups AS g
            LEFT JOIN AiConversationSettings AS acs ON acs.group_id = g.id
            WHERE g.id = ?
            """,
            (group_id,),
        )
        row = await cursor.fetchone()

    if not row:
        return defaults

    (
        stored_is_active,
        stored_message_count,
        stored_period,
        stored_timeout,
        last_message_time_raw,
        stored_replies_cap,
        stored_redirection_group,
        group_flag,
    ) = row
    is_active_value = stored_is_active if stored_is_active is not None else group_flag
    is_active = bool(is_active_value)

    if last_message_time_raw:
        try:
            last_message_time = datetime.fromisoformat(last_message_time_raw)
        except ValueError:
            last_message_time = None
    else:
        last_message_time = None

    message_period = stored_period if stored_period and stored_period > 0 else DEFAULT_MESSAGE_PERIOD
    inactivity_timeout = stored_timeout if stored_timeout and stored_timeout > 0 else DEFAULT_INACTIVITY_TIMEOUT
    message_count_value = stored_message_count if stored_message_count is not None else 0
    replies_cap = stored_replies_cap if stored_replies_cap and stored_replies_cap > 0 else DEFAULT_REPLIES_CAP
    redirection_group = (
        normalize_group_username(stored_redirection_group)
        or DEFAULT_REDIRECTION_GROUP
    )

    return {
        "is_active": is_active,
        "message_count": message_count_value,
        "message_period": message_period,
        "inactivity_timeout": inactivity_timeout,
        "last_message_time": last_message_time,
        "replies_cap": replies_cap,
        "redirection_group": redirection_group,
    }


async def get_role_and_goal(group_id: int) -> tuple[str, str]:
    """Return stored role and goal for the group with sensible defaults."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT role, goal FROM AiConversationSettings WHERE group_id = ?",
            (group_id,),
        )
        row = await cursor.fetchone()

    default_role = "You are a helpful assistant."
    role_value = row[0] if row and row[0] else default_role
    goal_value = row[1] if row and row[1] else ""
    return role_value, goal_value


async def update_message_counter_and_time(group_id: int) -> None:
    """Increment the message counter and update last-message timestamp."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            UPDATE AiConversationSettings
            SET message_count = message_count + 1, last_message_time = ?
            WHERE group_id = ?
            """,
            (datetime.now(), group_id),
        )
        await db.commit()


async def reset_message_counter(group_id: int) -> None:
    """Reset the message counter for a group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "UPDATE AiConversationSettings SET message_count = 0 WHERE group_id = ?",
            (group_id,),
        )
        await db.commit()


async def is_global_redirection_group_chat(chat_username: str | None) -> bool:
    """Return True when this chat is configured as redirection group in any group settings."""
    normalized = normalize_group_username(chat_username)
    if not normalized:
        return False
    if normalized == DEFAULT_REDIRECTION_GROUP:
        return True

    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            """
            SELECT 1
            FROM AiConversationSettings
            WHERE LOWER(redirection_group) = ?
            LIMIT 1
            """,
            (normalized,),
        )
        return await cursor.fetchone() is not None
