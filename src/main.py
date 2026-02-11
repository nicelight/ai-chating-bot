#  Узнать, сколько строк в самых больших файлах проекта:
# git ls-files | % { if(Test-Path $_){ $fi=Get-Item $_; try{$l=([System.IO.File]::ReadLines($fi.FullName) | Measure-Object).Count}catch{$l=$null}; [pscustomobject]@{Lines=[int]$l; SizeMB=[math]::Round($fi.Length/1MB,2); Path=$fi.FullName} } } | Sort-Object @{Expression='Lines';Descending=$true}, @{Expression='SizeMB';Descending=$true} | Select-Object -First 10 | Format-Table -AutoSize


# никнейм бота 
#   @dela_serg_bot

import asyncio
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

# Ensure the project root is on sys.path when the file is executed directly
ROOT_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT_DIR / "logs"
LOG_FILE = LOG_DIR / "bot.log"
FINAL_PROMPT_FILE = LOG_DIR / "final_prompt.md"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

logger = logging.getLogger(__name__)
BOOTSTRAP_PREFIX = "Bootstrap"

from src.config import BOT_TOKEN
from src.database.database import initialize_db
from src.handlers import common, conversation
from src.handlers.conversation.history_registry import get_tracked_chat_ids
from src.services.history_snapshot import dump_history_to_disk, load_history_from_disk
from src.utils.file_utils import trim_file_lines
from src.utils.logging_helpers import notify_console


def setup_logging() -> None:
    """Configure logging to emit to both console and file, with fallback to console-only."""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
            handlers=[
                logging.StreamHandler(),
                logging.FileHandler(LOG_FILE, encoding="utf-8"),
            ],
            force=True,
        )
    except Exception:
        logging.basicConfig(level=logging.INFO, force=True)
        logging.exception("Failed to configure file logging at %s", LOG_FILE)
        notify_console("Failed to configure file logging; using console output only.", prefix=BOOTSTRAP_PREFIX)

async def main():
    """The main function that starts the bot."""
    setup_logging()
    try:
        with LOG_FILE.open("a", encoding="utf-8") as log_file:
            log_file.write("\n" * 5 + f"Bot boot at {datetime.now().strftime('%Y-%m-%d %H:%M')}\n")
    except Exception:
        logger.exception("Failed to write boot banner to log file")
    logger.info("Starting bot runtime")

    bot: Optional[Bot] = None
    storage: Optional[MemoryStorage] = None
    try:
        # Initialize the database
        await initialize_db()

        # Bot and dispatcher setup
        bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties())
        # bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.MARKDOWN)) не работает, когда бот отправляет код. 
        await bot.get_me()
        storage = MemoryStorage()
        await load_history_from_disk(bot, storage)
        trim_file_lines(FINAL_PROMPT_FILE, 500)
        trim_file_lines(LOG_FILE, 500)
        # Pass the bot instance to the dispatcher so it's available in handlers
        dp = Dispatcher(storage=storage, bot=bot)

        # Register handlers (routers)
        dp.include_router(common.router)
        dp.include_router(conversation.router)

        # Start polling
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    except Exception:
        logger.exception("Fatal error during bot runtime")
        notify_console("Bot encountered a fatal error; check logs.", prefix=BOOTSTRAP_PREFIX)
        raise
    finally:
        if bot and storage:
            chat_ids = get_tracked_chat_ids()
            if chat_ids:
                logger.info("Dumping history for chats: %s", chat_ids)
                await dump_history_to_disk(bot, storage, chat_ids)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user via keyboard interrupt")
        notify_console("Bot stopped by user.", prefix=BOOTSTRAP_PREFIX)
