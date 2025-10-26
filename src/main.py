#  @repogroupsBot


import asyncio
import logging
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from src.config import BOT_TOKEN
from src.database.database import initialize_db
from src.handlers import common, conversation

async def main():
    """The main function that starts the bot."""
    logging.basicConfig(level=logging.INFO)

    # Initialize the database
    await initialize_db()

    # Bot and dispatcher setup
    bot = Bot(token=BOT_TOKEN, parse_mode="HTML")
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
