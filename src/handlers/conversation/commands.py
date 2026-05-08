"""Command handlers for managing conversation behaviour."""

from __future__ import annotations

from aiogram import Bot, Router
from aiogram.filters import Command
from aiogram.types import Message
from src.contracts.telegram import parse_public_group_username
from src.slices.admin_control.application.admin_policy import (
    can_mutate_group_configuration,
    status_has_admin_rights,
)

from .constants import (
    ADMIN_ONLY_MESSAGE,
    MAX_INACTIVITY_TIMEOUT,
    MAX_MESSAGE_PERIOD,
    MAX_REPLIES_CAP,
    MIN_INACTIVITY_TIMEOUT,
    MIN_MESSAGE_PERIOD,
    MIN_REPLIES_CAP,
)
from .settings import (
    get_conversation_settings,
    get_or_create_group,
    get_role_and_goal,
    reset_message_counter,
    set_auto_ban_report_enabled,
    set_conversation_status,
    set_goal,
    set_inactivity_timeout,
    set_message_period,
    set_redirection_group,
    set_replies_cap,
    set_role,
)
from .utils import is_user_admin

router = Router()


def _ensure_group_chat(message: Message) -> bool:
    """Return True when the command originates from a supported chat type."""
    return message.chat.type in {"group", "supergroup"}


async def _ensure_admin(message: Message, bot: Bot) -> bool:
    """Return True when the sender is an admin in the chat."""
    sender_chat_id = message.sender_chat.id if message.sender_chat else None
    user_id = message.from_user.id if message.from_user else None
    if can_mutate_group_configuration(
        chat_id=message.chat.id,
        sender_chat_id=sender_chat_id,
        user_id=user_id,
        user_member_status=None,
    ):
        # Commands sent on behalf of the same group/supergroup come from admins.
        return True
    if user_id is None:
        return False
    return await is_user_admin(bot, message.chat.id, user_id)


def _parse_redirection_group(raw_value: str) -> str | None:
    """Extract canonical @groupname from supported input formats."""
    return parse_public_group_username(raw_value)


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
    redirection_group_display = settings["redirection_group"] or "not configured"
    ban_report_display = "on" if settings["auto_ban_report_enabled"] else "off"

    await message.answer(
        (
            f"Bot is {active_text}.\n"
            f"Responds after: {settings['message_period']} messages.\n"
            f"Inactivity timeout: {settings['inactivity_timeout']} seconds.\n"
            f"Replies cap: {settings['replies_cap']} assistant calls per user.\n"
            f"Redirection group: {redirection_group_display}\n"
            f"Ban report: {ban_report_display}\n"
            f"Current role: {role_display}\n"
            f"Current goal: {goal_display}"
        )
    )


@router.message(Command("repliescap"))
async def cmd_set_replies_cap(message: Message, bot: Bot) -> None:
    """Configure per-user assistant-call cap before redirect/fallback appears."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        settings = await get_conversation_settings(group_id)
        await message.answer(
            f"Current replies cap is {settings['replies_cap']}. Use `/repliescap <{MIN_REPLIES_CAP}-{MAX_REPLIES_CAP}>`."
        )
        return

    try:
        replies_cap = int(raw_value)
    except ValueError:
        await message.answer(f"A whole number is required. Example: `/repliescap {MIN_REPLIES_CAP}`.")
        return

    if not (MIN_REPLIES_CAP <= replies_cap <= MAX_REPLIES_CAP):
        await message.answer(
            f"Allowed values range from {MIN_REPLIES_CAP} to {MAX_REPLIES_CAP}."
        )
        return

    await set_replies_cap(group_id, replies_cap)
    await message.answer(f"Replies cap updated: {replies_cap}.")


@router.message(Command("redirgroup", "redirectgroup"))
async def cmd_set_redirection_group(message: Message, bot: Bot) -> None:
    """Configure public redirection group used by anti-flood direct-reply rule."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        settings = await get_conversation_settings(group_id)
        await message.answer(
            (
                f"Current redirection group: {settings['redirection_group'] or 'not configured'}.\n"
                "Use `/redirgroup @groupname`, `/redirectgroup https://t.me/groupname` "
                "or `/redirgroup https://web.telegram.org/k/#@groupname`."
            )
        )
        return

    redirection_group = _parse_redirection_group(raw_value)
    if not redirection_group:
        await message.answer(
            "Invalid format. Use @groupname, https://t.me/groupname or https://web.telegram.org/k/#@groupname."
        )
        return

    try:
        target_chat = await bot.get_chat(redirection_group)
    except Exception:
        await message.answer(
            f"Failed to access {redirection_group}. Make sure this public group exists and the bot is a member."
        )
        return

    if target_chat.type not in {"group", "supergroup"}:
        await message.answer(f"{redirection_group} is not a group or supergroup.")
        return

    try:
        me = await bot.get_me()
        bot_member = await bot.get_chat_member(target_chat.id, me.id)
    except Exception:
        await message.answer(
            f"Failed to verify bot permissions in {redirection_group}. Make sure the bot is an admin there."
        )
        return

    if not status_has_admin_rights(bot_member.status):
        await message.answer(f"The bot must be an admin in {redirection_group}.")
        return

    try:
        await bot.send_message(target_chat.id, "я тут за старшего")
    except Exception:
        await message.answer(
            f"The bot cannot send messages in {redirection_group}. Check group permissions."
        )
        return

    await set_redirection_group(group_id, redirection_group)
    await message.answer(f"Redirection group updated: {redirection_group}.")


@router.message(Command("banreport"))
async def cmd_set_ban_report(message: Message, bot: Bot) -> None:
    """Configure whether automatic ban reports are visible in the group chat."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip().lower() if len(parts) > 1 else ""
    if not raw_value:
        settings = await get_conversation_settings(group_id)
        current = "on" if settings["auto_ban_report_enabled"] else "off"
        await message.answer(f"Current ban report is {current}. Use `/banreport on` or `/banreport off`.")
        return

    if raw_value not in {"on", "off"}:
        await message.answer("Use `/banreport on` or `/banreport off`.")
        return

    enabled = raw_value == "on"
    await set_auto_ban_report_enabled(group_id, enabled)
    await message.answer(f"Ban report {raw_value}.")


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    """Show command reference for conversation mode configuration."""
    await message.answer(
        (
            "Commands:\n"
            "/start - basic bot greeting.\n"
            "/startconv (admin) - enable conversation mode.\n"
            "/stopconv (admin) - disable conversation mode.\n"
            "/role <persona> (admin) - set role/persona.\n"
            "/goal <text> (admin) - set conversation goal.\n"
            "/periodmsg <n> (admin) - respond after n messages.\n"
            "/stillsec <seconds> (admin) - inactivity timeout before proactive reply.\n"
            "/repliescap <2..20> (admin) - assistant-call cap per user.\n"
            "/redirgroup or /redirectgroup <target> (admin) - set redirect group by @groupname or supported links.\n"
            "/banreport on|off (admin) - show or hide automatic ban messages.\n"
            "/statusconv - show current conversation settings.\n"
            "/help - show this help."
        )
    )
