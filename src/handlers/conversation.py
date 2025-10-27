import aiosqlite
import asyncio
import logging
from datetime import datetime, timedelta

from aiogram import Bot, Router, F
from aiogram.enums import ChatAction, ChatMemberStatus
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from aiogram.utils.chat_action import ChatActionSender

from src.config import DATABASE_PATH, INACTIVE_TIME_SEC, COUNT_NEW_MSG
from src.services.prompt_builder import build_prompt_content
from src.services.voidai_api import get_llm_response
from src.utils.logging_helpers import notify_console

router = Router()
logger = logging.getLogger(__name__)
CONSOLE_PREFIX = "Conversation"
ADMIN_STATUSES = {ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR}
ADMIN_ONLY_MESSAGE = "Эта команда доступна только администраторам."

# --- Database Helper Functions ---

async def get_or_create_group(chat_id: int) -> int:
    """Get the group's internal ID, creating it if it doesn't exist."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        # Check if group exists
        cursor = await db.execute("SELECT id FROM Groups WHERE telegram_chat_id = ?", (chat_id,))
        row = await cursor.fetchone()
        if row:
            return row[0]
        
        # If not, create it
        cursor = await db.execute("INSERT INTO Groups (telegram_chat_id) VALUES (?)", (chat_id,))
        await db.commit()
        return cursor.lastrowid

async def set_conversation_status(group_id: int, is_active: bool):
    """Sets the conversation status for a group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        # When activating, we also reset the message count to ensure it starts listening
        await db.execute(
            "INSERT INTO AiConversationSettings (group_id, is_active, message_count) VALUES (?, ?, ?) "
            "ON CONFLICT(group_id) DO UPDATE SET is_active = excluded.is_active, message_count = excluded.message_count",
            (group_id, is_active, 0)
        )
        await db.commit()

async def set_role(group_id: int, role: str):
    """Sets the role for the conversation in a group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "INSERT INTO AiConversationSettings (group_id, role) VALUES (?, ?) "
            "ON CONFLICT(group_id) DO UPDATE SET role = excluded.role",
            (group_id, role)
        )
        await db.commit()

async def set_goal(group_id: int, goal: str):
    """Sets the goal for the conversation in a group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "INSERT INTO AiConversationSettings (group_id, goal) VALUES (?, ?) "
            "ON CONFLICT(group_id) DO UPDATE SET goal = excluded.goal",
            (group_id, goal)
        )
        await db.commit()

# --- Command Handlers ---

@router.message(Command("startconv"))
async def cmd_start_conversation(message: Message, bot: Bot):
    """Handles the /startconv command."""
    if message.chat.type not in ["group", "supergroup"]:
        await message.answer("This command can only be used in groups.")
        return

    if not message.from_user or not await is_user_admin(bot, message.chat.id, message.from_user.id):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, True)
    await message.answer("Позвольте подключиться к беседе =)")

@router.message(Command("stopconv"))
async def cmd_stop_conversation(message: Message, bot: Bot):
    """Handles the /stopconv command."""
    if message.chat.type not in ["group", "supergroup"]:
        await message.answer("This command can only be used in groups.")
        return

    if not message.from_user or not await is_user_admin(bot, message.chat.id, message.from_user.id):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, False)
    await message.answer("С Вашего позволения, откланяюсь :)")

@router.message(Command("role"))
async def cmd_set_role(message: Message, bot: Bot):
    """Handles the /role command to set the bot's persona."""
    if message.chat.type not in ["group", "supergroup"]:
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
async def cmd_set_goal(message: Message, bot: Bot):
    """Handles the /goal command to set the bot's objective."""
    if message.chat.type not in ["group", "supergroup"]:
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

@router.message(Command("statusconv"))
async def cmd_status_conversation(message: Message):
    """Provides the current conversation status for the group."""
    if message.chat.type not in ["group", "supergroup"]:
        await message.answer("This command can only be used in groups.")
        return

    group_id = await get_or_create_group(message.chat.id)
    is_active, _ = await get_conversation_settings(group_id)

    active_text = "активен" if is_active else "не активен"
    await message.answer(
        (
            f"Бот {active_text} для этой группы.\n"
            f"Частота ответов: каждые {COUNT_NEW_MSG} сообщений.\n"
            f"Интервал ожидания перед ответом: {INACTIVE_TIME_SEC} секунд."
        )
    )

# --- Message Handling Logic ---

# In-memory lock to prevent multiple concurrent processing tasks for the same chat
chat_processing_locks = {}
MAX_HISTORY_MESSAGES = 50
BOT_DISPLAY_NAME: str | None = None


def _conversation_task_done(task: asyncio.Task) -> None:
    """Log any unexpected exceptions bubbling out of background tasks."""
    try:
        task.result()
    except Exception:
        logger.exception("Background conversation task failed")
        notify_console("Background conversation task failed; check logs.", prefix=CONSOLE_PREFIX)


@router.message(F.reply_to_message & (F.chat.type.in_({"group", "supergroup"})))
async def handle_reply_to_bot(message: Message, state: FSMContext, bot: Bot):
    """
    Handles direct replies to the bot's messages, providing an immediate response.
    """
    try:
        # Ensure the reply is to the bot itself
        if message.reply_to_message.from_user.id != bot.id:
            return

        group_id = await get_or_create_group(message.chat.id)
        is_active, _ = await get_conversation_settings(group_id)

        if not is_active:
            return

        data = await state.get_data()
        history = data.get("history") or []
        pending_history = data.get("pending_history") or []

        message_entry = {"role": "user", "content": f"{message.from_user.full_name}: {message.text}"}
        updated_history = (history + [message_entry])[-MAX_HISTORY_MESSAGES:]
        updated_pending = (pending_history + [message_entry])[-MAX_HISTORY_MESSAGES:]
        await state.update_data(history=updated_history, pending_history=updated_pending)

        await update_message_counter_and_time(group_id)

        role, goal = await get_role_and_goal(group_id)
        prompt_content = build_prompt_content(
            goal=goal,
            history=updated_history,
            mode="direct",
            reply_user=message.from_user.full_name,
        )

        bot_display_name = await get_bot_display_name(bot)

        async with ChatActionSender(
            bot=bot,
            chat_id=message.chat.id,
            action=ChatAction.TYPING,
        ):
            await asyncio.sleep(1)
            response = await get_llm_response(role, prompt_content)

        if not response:
            logger.error("LLM returned no response for direct reply chat_id=%s", message.chat.id)
            notify_console("LLM returned no response for direct reply; check logs.", prefix=CONSOLE_PREFIX)
            return

        await message.reply(response)
        assistant_entry = {"role": "assistant", "content": f"{bot_display_name}: {response}"}
        final_history = (updated_history + [assistant_entry])[-MAX_HISTORY_MESSAGES:]
        await state.update_data(history=final_history, pending_history=[])
        await reset_message_counter(group_id)
    except Exception:
        logger.exception("Failed to handle direct reply chat_id=%s", message.chat.id)
        notify_console("Error while handling direct reply; check logs.", prefix=CONSOLE_PREFIX)


async def get_conversation_settings(group_id: int) -> tuple[bool, int]:
    """Gets the conversation settings (is_active, message_count) for a group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT is_active, message_count FROM AiConversationSettings WHERE group_id = ?",
            (group_id,)
        )
        row = await cursor.fetchone()
        return (row[0], row[1]) if row else (False, 0)

async def get_role_and_goal(group_id: int) -> tuple[str, str]:
    """Gets the role and goal for a group, using defaults if unset."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT role, goal FROM AiConversationSettings WHERE group_id = ?",
            (group_id,)
        )
        row = await cursor.fetchone()

    default_role = "You are a helpful assistant."
    role_value = row[0] if row and row[0] else default_role
    goal_value = row[1] if row and row[1] else ""
    return role_value, goal_value

async def update_message_counter_and_time(group_id: int):
    """Increments the message counter and updates the timestamp for a group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            UPDATE AiConversationSettings
            SET message_count = message_count + 1, last_message_time = ?
            WHERE group_id = ?
            """,
            (datetime.now(), group_id)
        )
        await db.commit()

async def reset_message_counter(group_id: int):
    """Resets the message counter for a group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "UPDATE AiConversationSettings SET message_count = 0 WHERE group_id = ?",
            (group_id,)
        )
        await db.commit()

async def conversation_processing_task(bot: Bot, chat_id: int, group_id: int, state: FSMContext):
    """The background task that waits for inactivity and processes the conversation."""
    try:
        logger.info("Start inactivity timer chat_id=%s", chat_id)
        await asyncio.sleep(INACTIVE_TIME_SEC)

        async with chat_processing_locks[chat_id]:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                cursor = await db.execute(
                    "SELECT last_message_time FROM AiConversationSettings WHERE group_id = ?",
                    (group_id,)
                )
                row = await cursor.fetchone()
                if not row:
                    return

                last_msg_time = datetime.fromisoformat(row[0])
                
                # If a new message arrived while we were sleeping, abort
                if datetime.now() - last_msg_time < timedelta(seconds=INACTIVE_TIME_SEC):
                    logger.info("New activity detected, aborting response chat_id=%s", chat_id)
                    return

            # Inactivity confirmed, process the messages
            data = await state.get_data()
            history = data.get("history") or []
            pending_history = data.get("pending_history") or []

            if not pending_history:
                logger.info("No pending history to respond with chat_id=%s", chat_id)
                return

            relevant_history = history[-MAX_HISTORY_MESSAGES:]

            bot_display_name = await get_bot_display_name(bot)
            role, goal = await get_role_and_goal(group_id)
            prompt_content = build_prompt_content(goal=goal, history=relevant_history, mode="initiative")
            async with ChatActionSender(
                bot=bot,
                chat_id=chat_id,
                action=ChatAction.TYPING,
            ):
                response = await get_llm_response(role, prompt_content)

            if not response:
                logger.error("LLM returned no response for inactivity trigger chat_id=%s", chat_id)
                notify_console("LLM returned no response for inactivity trigger; check logs.", prefix=CONSOLE_PREFIX)
                return

            try:
                await bot.send_message(chat_id, response)
            except Exception:
                logger.exception("Failed to send AI response chat_id=%s", chat_id)
                notify_console("Failed to send AI response; check logs.", prefix=CONSOLE_PREFIX)
                return

            assistant_entry = {"role": "assistant", "content": f"{bot_display_name}: {response}"}
            updated_history = (history + [assistant_entry])[-MAX_HISTORY_MESSAGES:]
            await state.update_data(history=updated_history, pending_history=[])
            logger.info("Sent AI response and cleared pending history chat_id=%s", chat_id)
            await reset_message_counter(group_id)
    except Exception:
        logger.exception("Error in conversation processing task chat_id=%s", chat_id)
        notify_console("Error in conversation processing task; check logs.", prefix=CONSOLE_PREFIX)


@router.message(F.text & (F.chat.type.in_({"group", "supergroup"})))
async def handle_group_messages(message: Message, state: FSMContext, bot: Bot):
    """Handles all text messages in groups to build conversation history."""
    try:
        group_id = await get_or_create_group(message.chat.id)
        is_active, msg_count = await get_conversation_settings(group_id)
        logger.info(
            "Group message received chat_id=%s user_id=%s msg_id=%s is_active=%s msg_count=%s",
            message.chat.id,
            message.from_user.id,
            message.message_id,
            is_active,
            msg_count,
        )
        
        if not is_active:
            logger.info("Conversation mode inactive, ignoring chat_id=%s", message.chat.id)
            return

        if (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.id == bot.id
        ):
            logger.info("Direct reply detected; handled in dedicated handler chat_id=%s", message.chat.id)
            return

        data = await state.get_data()
        history = data.get("history") or []
        pending_history = data.get("pending_history") or []

        message_entry = {"role": "user", "content": f"{message.from_user.full_name}: {message.text}"}
        updated_history = (history + [message_entry])[-MAX_HISTORY_MESSAGES:]
        updated_pending = (pending_history + [message_entry])[-MAX_HISTORY_MESSAGES:]
        await state.update_data(history=updated_history, pending_history=updated_pending)
        logger.info(
            "Appended message to history chat_id=%s user_id=%s history_len=%s",
            message.chat.id,
            message.from_user.id,
            len(updated_history),
        )

        await update_message_counter_and_time(group_id)

        if msg_count + 1 < COUNT_NEW_MSG:
            logger.info(
                "Still in pause window chat_id=%s msg_count=%s threshold=%s",
                message.chat.id,
                msg_count + 1,
                COUNT_NEW_MSG,
            )
            return

        # Manage background task
        if message.chat.id not in chat_processing_locks:
            chat_processing_locks[message.chat.id] = asyncio.Lock()
            logger.info("Created lock for chat_id=%s", message.chat.id)

        task = asyncio.create_task(conversation_processing_task(bot, message.chat.id, group_id, state))
        task.add_done_callback(_conversation_task_done)
    except Exception:
        logger.exception(
            "Failed to handle incoming group message chat_id=%s msg_id=%s",
            message.chat.id,
            message.message_id,
        )
        notify_console("Error while handling group message; check logs.", prefix=CONSOLE_PREFIX)
async def get_bot_display_name(bot: Bot) -> str:
    """Fetch and cache the bot's display name for history entries."""
    global BOT_DISPLAY_NAME
    if BOT_DISPLAY_NAME is None:
        me = await bot.get_me()
        BOT_DISPLAY_NAME = me.full_name or me.username or f"Bot {me.id}"
    return BOT_DISPLAY_NAME
async def is_user_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    """Checks whether the given user is an administrator of the chat."""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except Exception:
        logger.exception("Failed to retrieve chat member for admin check chat_id=%s user_id=%s", chat_id, user_id)
        return False

    return member.status in ADMIN_STATUSES
