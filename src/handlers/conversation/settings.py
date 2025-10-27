"""Database helpers for conversation settings management."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import aiosqlite

from src.config import DATABASE_PATH

from .constants import DEFAULT_INACTIVITY_TIMEOUT, DEFAULT_MESSAGE_PERIOD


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
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, is_active, message_count)
            VALUES (?, ?, ?)
            ON CONFLICT(group_id)
            DO UPDATE SET is_active = excluded.is_active, message_count = excluded.message_count
            """,
            (group_id, is_active, 0),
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


async def get_conversation_settings(group_id: int) -> dict[str, Any]:
    """Fetch conversation settings for a group with environment defaults."""
    defaults = {
        "is_active": False,
        "message_count": 0,
        "message_period": DEFAULT_MESSAGE_PERIOD,
        "inactivity_timeout": DEFAULT_INACTIVITY_TIMEOUT,
        "last_message_time": None,
    }

    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            """
            SELECT is_active, message_count, message_period, inactivity_timeout, last_message_time
            FROM AiConversationSettings
            WHERE group_id = ?
            """,
            (group_id,),
        )
        row = await cursor.fetchone()

    if not row:
        return defaults

    last_message_time_raw = row[4]
    if last_message_time_raw:
        try:
            last_message_time = datetime.fromisoformat(last_message_time_raw)
        except ValueError:
            last_message_time = None
    else:
        last_message_time = None

    message_period = row[2] if row[2] and row[2] > 0 else DEFAULT_MESSAGE_PERIOD
    inactivity_timeout = row[3] if row[3] and row[3] > 0 else DEFAULT_INACTIVITY_TIMEOUT

    return {
        "is_active": bool(row[0]),
        "message_count": row[1] if row[1] is not None else 0,
        "message_period": message_period,
        "inactivity_timeout": inactivity_timeout,
        "last_message_time": last_message_time,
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
