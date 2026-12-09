"""Utility helpers shared by conversation handlers."""

from __future__ import annotations

import logging
from typing import Optional

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.types import Message

from src.slices.admin_control.application.admin_policy import (
    sender_chat_has_admin_rights,
    status_has_admin_rights,
)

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


async def is_group_creator(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except Exception:
        logger.warning("Failed to verify Telegram group creator chat_id=%s", chat_id)
        return False
    return member.status == ChatMemberStatus.CREATOR


async def is_group_command_admin(message: Message, bot: Bot) -> bool:
    if message.chat.type not in {"group", "supergroup"}:
        return False
    if message.sender_chat is not None:
        return sender_chat_has_admin_rights(
            chat_id=message.chat.id,
            sender_chat_id=message.sender_chat.id,
        )
    caller = message.from_user
    return caller is not None and not caller.is_bot and await is_user_admin(
        bot, message.chat.id, caller.id
    )
