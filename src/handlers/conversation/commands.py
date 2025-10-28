"""Command handlers for managing conversation behaviour."""

from __future__ import annotations

from aiogram import Bot, Router
from aiogram.filters import Command
from aiogram.types import Message

from .constants import (
    ADMIN_ONLY_MESSAGE,
    MAX_INACTIVITY_TIMEOUT,
    MAX_MESSAGE_PERIOD,
    MIN_INACTIVITY_TIMEOUT,
    MIN_MESSAGE_PERIOD,
)
from .settings import (
    get_conversation_settings,
    get_or_create_group,
    get_role_and_goal,
    reset_message_counter,
    set_conversation_status,
    set_goal,
    set_inactivity_timeout,
    set_message_period,
    set_role,
)
from .utils import is_user_admin

router = Router()


def _ensure_group_chat(message: Message) -> bool:
    """Return True when the command originates from a supported chat type."""
    return message.chat.type in {"group", "supergroup"}


async def _ensure_admin(message: Message, bot: Bot) -> bool:
    """Return True when the sender is an admin in the chat."""
    if not message.from_user:
        return False
    return await is_user_admin(bot, message.chat.id, message.from_user.id)


@router.message(Command("startconv"))
async def cmd_start_conversation(message: Message, bot: Bot) -> None:
    """Enable conversation mode in a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, True)
    await message.answer("Conversation mode enabled.")


@router.message(Command("stopconv"))
async def cmd_stop_conversation(message: Message, bot: Bot) -> None:
    """Disable conversation mode in a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, False)
    await message.answer("Conversation mode disabled.")


@router.message(Command("role"))
async def cmd_set_role(message: Message, bot: Bot) -> None:
    """Configure the bot's persona for a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    role_text = parts[1].strip() if len(parts) > 1 else ""
    if not role_text:
        await message.answer("Provide a role after the command. Example: `/role You are a cheerful moderator`.")
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_role(group_id, role_text)
    await message.answer(f"Role updated: {role_text}")


@router.message(Command("goal"))
async def cmd_set_goal(message: Message, bot: Bot) -> None:
    """Configure the conversation goal for a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    goal_text = parts[1].strip() if len(parts) > 1 else ""
    if not goal_text:
        await message.answer("Provide a goal after the command. Example: `/goal Facilitate brainstorming`.")
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_goal(group_id, goal_text)
    await message.answer("Goal updated.")


@router.message(Command("periodmsg"))
async def cmd_set_message_period(message: Message, bot: Bot) -> None:
    """Configure how often the bot may answer based on message count."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        await message.answer("Provide the number of messages. Example: `/periodmsg 5`.")
        return

    try:
        value = int(raw_value)
    except ValueError:
        await message.answer("A whole number is required. Example: `/periodmsg 5`.")
        return

    if not (MIN_MESSAGE_PERIOD <= value <= MAX_MESSAGE_PERIOD):
        await message.answer(
            f"Allowed values range from {MIN_MESSAGE_PERIOD} to {MAX_MESSAGE_PERIOD} messages."
        )
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_message_period(group_id, value)
    await reset_message_counter(group_id)
    await message.answer(f"The bot will respond after {value} messages.")


@router.message(Command("stillsec"))
async def cmd_set_inactivity_timeout(message: Message, bot: Bot) -> None:
    """Configure inactivity timeout before the bot initiates a response."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        await message.answer("Provide the timeout in seconds. Example: `/stillsec 60`.")
        return

    try:
        value = int(raw_value)
    except ValueError:
        await message.answer("A whole number is required. Example: `/stillsec 60`.")
        return

    if not (MIN_INACTIVITY_TIMEOUT <= value <= MAX_INACTIVITY_TIMEOUT):
        await message.answer(
            f"Allowed values range from {MIN_INACTIVITY_TIMEOUT} to {MAX_INACTIVITY_TIMEOUT} seconds."
        )
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_inactivity_timeout(group_id, value)
    await message.answer(f"Inactivity timeout updated: {value} seconds.")


@router.message(Command("statusconv"))
async def cmd_status_conversation(message: Message) -> None:
    """Show current conversation configuration for a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    group_id = await get_or_create_group(message.chat.id)
    settings = await get_conversation_settings(group_id)
    role_text, goal_text = await get_role_and_goal(group_id)

    active_text = "active" if settings["is_active"] else "inactive"
    role_display = role_text.strip() if role_text and role_text.strip() else "not set"
    goal_display = goal_text.strip() if goal_text and goal_text.strip() else "not set"

    await message.answer(
        (
            f"Bot is {active_text}.\n"
            f"Responds after: {settings['message_period']} messages.\n"
            f"Inactivity timeout: {settings['inactivity_timeout']} seconds.\n"
            f"Current role: {role_display}\n"
            f"Current goal: {goal_display}"
        )
    )
