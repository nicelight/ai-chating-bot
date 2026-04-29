"""Chat-level FSM state helpers for shared conversation context."""

from __future__ import annotations

from typing import Any

from aiogram import Bot
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey

from .history_registry import register_chat


def chat_storage_key(bot: Bot, chat_id: int) -> StorageKey:
    """Build a chat-level storage key so all participants share one context."""
    return StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=chat_id)


async def get_chat_data(state: FSMContext, bot: Bot, chat_id: int) -> dict[str, Any]:
    """Fetch conversation data stored for the whole chat."""
    data = await state.storage.get_data(chat_storage_key(bot, chat_id))
    return data or {}


async def update_chat_data(
    state: FSMContext,
    bot: Bot,
    chat_id: int,
    **kwargs: Any,
) -> None:
    """Merge new values into the chat-level conversation data."""
    key = chat_storage_key(bot, chat_id)
    register_chat(chat_id)
    existing = await state.storage.get_data(key) or {}
    existing.update(kwargs)
    await state.storage.set_data(key, existing)


__all__ = [
    "chat_storage_key",
    "get_chat_data",
    "update_chat_data",
]
