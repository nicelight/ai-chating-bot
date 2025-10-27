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
    reset_message_counter,
    set_conversation_status,
    set_goal,
    set_inactivity_timeout,
    set_message_period,
    set_role,
)
from .utils import is_user_admin

router = Router()


@router.message(Command("startconv"))
async def cmd_start_conversation(message: Message, bot: Bot) -> None:
    """Enable conversation mode in a group."""
    if message.chat.type not in {"group", "supergroup"}:
        await message.answer("This command can only be used in groups.")
        return

    if not message.from_user or not await is_user_admin(bot, message.chat.id, message.from_user.id):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, True)
    await message.answer("Позвольте подключиться к беседе =)")


@router.message(Command("stopconv"))
async def cmd_stop_conversation(message: Message, bot: Bot) -> None:
    """Disable conversation mode in a group."""
    if message.chat.type not in {"group", "supergroup"}:
        await message.answer("This command can only be used in groups.")
        return

    if not message.from_user or not await is_user_admin(bot, message.chat.id, message.from_user.id):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, False)
    await message.answer("С вашего позволения, откланяюсь :)")


@router.message(Command("role"))
async def cmd_set_role(message: Message, bot: Bot) -> None:
    """Configure the bot's persona for a group."""
    if message.chat.type not in {"group", "supergroup"}:
        await message.answer("This command can only be used in groups.")
        return

    if not message.from_user or not await is_user_admin(bot, message.chat.id, message.from_user.id):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    role_text = parts[1].strip() if len(parts) > 1 else ""
    if not role_text:
        await message.answer("Please provide a role description after the command. Example: `/role You are a pirate`")
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_role(group_id, role_text)
    await message.answer(f"My new role is set: **{role_text}**")


@router.message(Command("goal"))
async def cmd_set_goal(message: Message, bot: Bot) -> None:
    """Configure the conversation goal for a group."""
    if message.chat.type not in {"group", "supergroup"}:
        await message.answer("This command can only be used in groups.")
        return

    if not message.from_user or not await is_user_admin(bot, message.chat.id, message.from_user.id):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    goal_text = parts[1].strip() if len(parts) > 1 else ""
    if not goal_text:
        await message.answer("Please provide a goal description after the command. Example: `/goal Facilitate productive debate`")
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_goal(group_id, goal_text)
    await message.answer("Goal updated successfully.")


@router.message(Command("periodmsg"))
async def cmd_set_message_period(message: Message, bot: Bot) -> None:
    """Configure how often the bot may answer based on message count."""
    if message.chat.type not in {"group", "supergroup"}:
        await message.answer("This command can only be used in groups.")
        return

    if not message.from_user or not await is_user_admin(bot, message.chat.id, message.from_user.id):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        await message.answer("Укажите количество сообщений после команды. Пример: `/periodmsg 5`")
        return

    try:
        value = int(raw_value)
    except ValueError:
        await message.answer("Нужно указать целое число. Пример: `/periodmsg 5`")
        return

    if not (MIN_MESSAGE_PERIOD <= value <= MAX_MESSAGE_PERIOD):
        await message.answer(f"Допустимое значение от {MIN_MESSAGE_PERIOD} до {MAX_MESSAGE_PERIOD} сообщений.")
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_message_period(group_id, value)
    await reset_message_counter(group_id)
    await message.answer(f"Теперь буду отвечать каждые {value} сообщений.")


@router.message(Command("stillsec"))
async def cmd_set_inactivity_timeout(message: Message, bot: Bot) -> None:
    """Configure inactivity timeout before the bot initiates a response."""
    if message.chat.type not in {"group", "supergroup"}:
        await message.answer("This command can only be used in groups.")
        return

    if not message.from_user or not await is_user_admin(bot, message.chat.id, message.from_user.id):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        await message.answer("Укажите количество секунд после команды. Пример: `/stillsec 60`")
        return

    try:
        value = int(raw_value)
    except ValueError:
        await message.answer("Нужно указать целое число. Пример: `/stillsec 60`")
        return

    if not (MIN_INACTIVITY_TIMEOUT <= value <= MAX_INACTIVITY_TIMEOUT):
        await message.answer(
            f"Допустимое значение от {MIN_INACTIVITY_TIMEOUT} до {MAX_INACTIVITY_TIMEOUT} секунд."
        )
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_inactivity_timeout(group_id, value)
    await message.answer(f"Таймер ожидания обновлён: {value} секунд.")


@router.message(Command("statusconv"))
async def cmd_status_conversation(message: Message) -> None:
    """Show current conversation configuration for a group."""
    if message.chat.type not in {"group", "supergroup"}:
        await message.answer("This command can only be used in groups.")
        return

    group_id = await get_or_create_group(message.chat.id)
    settings = await get_conversation_settings(group_id)

    active_text = "активен" if settings["is_active"] else "не активен"
    await message.answer(
        (
            f"Бот {active_text} для этой группы.\n"
            f"Частота ответов: каждые {settings['message_period']} сообщений.\n"
            f"Интервал ожидания перед ответом: {settings['inactivity_timeout']} секунд."
        )
    )
