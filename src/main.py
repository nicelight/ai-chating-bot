#   @dela_serg_bot

import asyncio
import logging
import sys
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage

# Ensure the project root is on sys.path when the file is executed directly
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.config import BOT_TOKEN
from src.database.database import initialize_db
from src.handlers import common, conversation

async def main():
    """The main function that starts the bot."""
    logging.basicConfig(level=logging.INFO)

    # Initialize the database
    await initialize_db()

    # Bot and dispatcher setup
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
    storage = MemoryStorage()
    # Pass the bot instance to the dispatcher so it's available in handlers
    dp = Dispatcher(storage=storage, bot=bot)

    # Register handlers (routers)
    dp.include_router(common.router)
    dp.include_router(conversation.router)

    # Start polling
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
