"""Utility helpers shared by conversation handlers."""

from __future__ import annotations

import logging
from typing import Optional

from aiogram import Bot

from src.slices.admin_control.application.admin_policy import status_has_admin_rights

logger = logging.getLogger(__name__)

BOT_DISPLAY_NAME: Optional[str] = None


async def get_bot_display_name(bot: Bot) -> str:
    """Fetch and cache the bot's display name for use in history entries."""
    global BOT_DISPLAY_NAME
    if BOT_DISPLAY_NAME is None:
        me = await bot.get_me()
        BOT_DISPLAY_NAME = me.full_name or me.username or f"Bot {me.id}"
    return BOT_DISPLAY_NAME


async def is_user_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    """Return True if the given user is an admin or creator in the chat."""
    result = await try_is_user_admin(bot, chat_id, user_id)
    return bool(result)


async def try_is_user_admin(bot: Bot, chat_id: int, user_id: int) -> bool | None:
    """Return admin status, or None when Telegram lookup fails."""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except Exception:
        logger.exception(
            "Failed to retrieve chat member for admin check chat_id=%s user_id=%s",
            chat_id,
            user_id,
        )
        return None

    return status_has_admin_rights(member.status)
