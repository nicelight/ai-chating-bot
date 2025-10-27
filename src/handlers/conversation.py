import aiosqlite
import asyncio
import logging
from datetime import datetime, timedelta

from aiogram import Bot, Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from src.config import DATABASE_PATH, INACTIVE_TIME_SEC, COUNT_NEW_MSG
from src.services.voidai_api import get_llm_response

router = Router()
logger = logging.getLogger(__name__)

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
            (group_id, is_active, COUNT_NEW_MSG if is_active else 0)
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

# --- Command Handlers ---

@router.message(Command("startconv"))
async def cmd_start_conversation(message: Message):
    """Handles the /startconv command."""
    if message.chat.type not in ["group", "supergroup"]:
        await message.answer("This command can only be used in groups.")
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, True)
    await message.answer("Позвольте подключиться к беседе =)")

@router.message(Command("stopconv"))
async def cmd_stop_conversation(message: Message):
    """Handles the /stopconv command."""
    if message.chat.type not in ["group", "supergroup"]:
        await message.answer("This command can only be used in groups.")
        return
        
    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, False)
    await message.answer("С Вашего позволения, откланяюсь :)")

@router.message(Command("role"))
async def cmd_set_role(message: Message):
    """Handles the /role command to set the bot's persona."""
    if message.chat.type not in ["group", "supergroup"]:
        await message.answer("This command can only be used in groups.")
        return

    role_text = message.text.split(maxsplit=1)[1] if len(message.text.split()) > 1 else ""
    if not role_text:
        await message.answer("Please provide a role description after the command. Example: `/role You are a pirate`")
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_role(group_id, role_text)
    await message.answer(f"My new role is set: **{role_text}**")

# --- Message Handling Logic ---

# In-memory lock to prevent multiple concurrent processing tasks for the same chat
chat_processing_locks = {}


@router.message(F.reply_to_message & (F.chat.type.in_({"group", "supergroup"})))
async def handle_reply_to_bot(message: Message, state: FSMContext, bot: Bot):
    """
    Handles direct replies to the bot's messages, providing an immediate response.
    """
    # Ensure the reply is to the bot itself
    if message.reply_to_message.from_user.id != bot.id:
        return

    group_id = await get_or_create_group(message.chat.id)
    is_active, _ = await get_conversation_settings(group_id)

    if not is_active:
        return

    data = await state.get_data()
    history = data.get("history", [])
    
    # Add the user's reply to the history for context
    history.append({"role": "user", "content": f"{message.from_user.full_name}: {message.text}"})
    
    # Add a special instruction for the LLM to address the user directly
    history.append({
        "role": "user",
        "content": f"[System note: Address your response directly to {message.from_user.full_name}, as they are replying to you.]"
    })

    # Get the role from the database
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT role FROM AiConversationSettings WHERE group_id = ?",
            (group_id,)
        )
        row = await cursor.fetchone()
        role = row[0] if row and row[0] else "You are a helpful assistant."

    response = await get_llm_response(history, role)

    if response:
        await message.reply(response)
    
    # Clean up the special instruction from history so it doesn't persist
    history.pop()
    await state.update_data(history=history)


async def get_conversation_settings(group_id: int) -> tuple[bool, int]:
    """Gets the conversation settings (is_active, message_count) for a group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT is_active, message_count FROM AiConversationSettings WHERE group_id = ?",
            (group_id,)
        )
        row = await cursor.fetchone()
        return (row[0], row[1]) if row else (False, 0)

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

async def conversation_processing_task(bot: Bot, chat_id: int, group_id: int, state: FSMContext):
    """The background task that waits for inactivity and processes the conversation."""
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
        history = data.get("history", [])

        if not history:
            logger.info("No history to respond with chat_id=%s", chat_id)
            return

        async with aiosqlite.connect(DATABASE_PATH) as db:
            cursor = await db.execute(
                "SELECT role FROM AiConversationSettings WHERE group_id = ?",
                (group_id,)
            )
            row = await cursor.fetchone()
            role = row[0] if row and row[0] else "You are a helpful assistant."
        
        response = await get_llm_response(history, role)

        if response:
            await bot.send_message(chat_id, response)
            await state.update_data(history=[]) # Clear history
            logger.info("Sent AI response and cleared history chat_id=%s", chat_id)
            # Reset message counter after responding
            async with aiosqlite.connect(DATABASE_PATH) as db:
                await db.execute("UPDATE AiConversationSettings SET message_count = 0 WHERE group_id = ?", (group_id,))
                await db.commit()


@router.message(F.text & (F.chat.type.in_({"group", "supergroup"})))
async def handle_group_messages(message: Message, state: FSMContext, bot: Bot):
    """Handles all text messages in groups to build conversation history."""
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

    # If the bot is on "pause", just count the message
    if msg_count < COUNT_NEW_MSG:
        logger.info("Still in pause window chat_id=%s msg_count=%s", message.chat.id, msg_count)
        await update_message_counter_and_time(group_id)
        return

    # Add message to history
    data = await state.get_data()
    history = data.get("history", [])
    history.append({"role": "user", "content": f"{message.from_user.full_name}: {message.text}"})
    await state.update_data(history=history)
    logger.info(
        "Appended message to history chat_id=%s user_id=%s history_len=%s",
        message.chat.id,
        message.from_user.id,
        len(history),
    )

    # Update timestamp. Counter is already updated or will be reset.
    await update_message_counter_and_time(group_id)

    # Manage background task
    if message.chat.id not in chat_processing_locks:
        chat_processing_locks[message.chat.id] = asyncio.Lock()
        logger.info("Created lock for chat_id=%s", message.chat.id)

    asyncio.create_task(conversation_processing_task(bot, message.chat.id, group_id, state))
