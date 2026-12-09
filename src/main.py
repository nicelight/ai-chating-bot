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
from aiogram.types import BotCommand, BotCommandScopeAllChatAdministrators, BotCommandScopeAllGroupChats

# Ensure the project root is on sys.path when the file is executed directly
ROOT_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT_DIR / "logs"
LOG_FILE = LOG_DIR / "bot.log"
FINAL_PROMPT_FILE = LOG_DIR / "final_prompt.md"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

logger = logging.getLogger(__name__)
BOOTSTRAP_PREFIX = "Bootstrap"
from src.config import BOT_TOKEN, DATABASE_PATH, DEBUG
from src.database.database import initialize_db
from src.infrastructure.telegram.history import get_tracked_chat_ids
from src.infrastructure.telegram.moderation import (
    delete_message,
    permanently_ban_chat_member,
)
from src.infrastructure.telegram.readiness import register_readiness_probe
from src.infrastructure.telegram.routes import build_application_router
from src.services.history_snapshot import dump_history_to_disk, load_history_from_disk
from src.slices.anti_spam.application.spam_vote_lifecycle import (
    ModerationActionResult,
    run_anti_spam_background_jobs,
)
from src.slices.daily_quiz.application.jobs import run_daily_quiz_background_jobs
from src.slices.participant_reputation.domain.reputation_policy import OTHER_KARMA_VIEW_THRESHOLD
from src.utils.file_utils import trim_file_lines
from src.utils.logging_helpers import (
    VERBOSE_LOG_FORMAT,
    make_console_handler,
    notify_console,
)


class TelegramSpamModerationPort:
    def __init__(self, bot: Bot) -> None:
        self.bot = bot

    async def delete_message(
        self,
        chat_id: int,
        message_id: int,
    ) -> ModerationActionResult:
        result = await delete_message(self.bot, chat_id, message_id)
        return ModerationActionResult(status=result.status, error=result.error)

    async def ban_chat_member(
        self,
        chat_id: int,
        user_id: int,
    ) -> ModerationActionResult:
        result = await permanently_ban_chat_member(self.bot, chat_id, user_id)
        return ModerationActionResult(status=result.status, error=result.error)

    async def send_public_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_to_message_id: int | None = None,
    ) -> ModerationActionResult:
        try:
            kwargs: dict[str, int] = {}
            if reply_to_message_id is not None:
                kwargs["reply_to_message_id"] = reply_to_message_id
            await self.bot.send_message(chat_id, text, **kwargs)
        except Exception as exc:  # noqa: BLE001 - Telegram client types vary.
            return ModerationActionResult(status="failed_provider_error", error=str(exc))
        return ModerationActionResult(status="ok")


def setup_logging() -> None:
    """Configure logging to emit to both console and file, with fallback to console-only."""
    log_level = logging.DEBUG if DEBUG else logging.INFO
    console_handler = make_console_handler(debug=DEBUG)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(VERBOSE_LOG_FORMAT))
        logging.basicConfig(
            level=log_level,
            handlers=[
                console_handler,
                file_handler,
            ],
            force=True,
        )
    except Exception:
        logging.basicConfig(level=log_level, handlers=[console_handler], force=True)
        logging.exception("Failed to configure file logging at %s", LOG_FILE)
        notify_console("Failed to configure file logging; using console output only.", prefix=BOOTSTRAP_PREFIX)

async def run_telegram_runtime_once() -> None:
    """Run Telegram once per process; deployment handles escaped failures."""
    bot: Optional[Bot] = None
    storage: Optional[MemoryStorage] = None
    anti_spam_background_task: Optional[asyncio.Task[None]] = None
    daily_quiz_background_task: Optional[asyncio.Task[None]] = None
    try:
        # Bot and dispatcher setup
        bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties())
        register_readiness_probe(bot)
        # bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.MARKDOWN)) не работает, когда бот отправляет код. 
        await bot.get_me()
        multiagent_command = BotCommand(command="multiagent", description="Два ответа и голосование")
        group_commands = [
            BotCommand(command="about", description="О боте, исходный код и лицензия"),
            BotCommand(command="statusconv", description="Показать настройки бота в группе"),
            BotCommand(
                command="karma",
                description=f"Карма по @username или ответом. Чужая: админам или при карме выше {OTHER_KARMA_VIEW_THRESHOLD}",
            ),
            BotCommand(
                command="raiting",
                description=f"Топ-30 по карме для админов и участников с кармой выше {OTHER_KARMA_VIEW_THRESHOLD}",
            ),
            BotCommand(command="debate_summary", description="Вызвать Бригадира на оценку чата", is_ephemeral=True),
            BotCommand(command="report", description="Пожаловаться на спам ответом на сообщение"),
        ]
        await bot.set_my_commands([multiagent_command])
        await bot.set_my_commands(group_commands, scope=BotCommandScopeAllGroupChats())
        await bot.set_my_commands(
            [
                *group_commands,
                BotCommand(command="start", description="Запустить Бригадира"),
                BotCommand(command="help", description="Справка по командам для администратора"),
                multiagent_command,
            ],
            scope=BotCommandScopeAllChatAdministrators(),
        )
        storage = MemoryStorage()
        await load_history_from_disk(bot, storage)
        trim_file_lines(FINAL_PROMPT_FILE, 500)
        trim_file_lines(LOG_FILE, 500)
        # Pass the bot instance to the dispatcher so it's available in handlers
        dp = Dispatcher(storage=storage, bot=bot)

        # Register handlers (routers)
        dp.include_router(build_application_router())
        anti_spam_background_task = asyncio.create_task(
            run_anti_spam_background_jobs(
                moderation=TelegramSpamModerationPort(bot),
            ),
            name="anti-spam-background-jobs",
        )
        daily_quiz_background_task = asyncio.create_task(
            run_daily_quiz_background_jobs(bot),
            name="daily-quiz-background-jobs",
        )

        # Start polling
        await bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(bot)
    finally:
        if daily_quiz_background_task is not None:
            daily_quiz_background_task.cancel()
            try:
                await daily_quiz_background_task
            except asyncio.CancelledError:
                pass
        if anti_spam_background_task is not None:
            anti_spam_background_task.cancel()
            try:
                await anti_spam_background_task
            except asyncio.CancelledError:
                pass
        if bot and storage:
            chat_ids = get_tracked_chat_ids()
            if chat_ids:
                logger.info("Dumping history for chats: %s", chat_ids)
                await dump_history_to_disk(bot, storage, chat_ids)
        if bot is not None:
            await bot.session.close()


async def main():
    """The main function that starts the bot."""
    setup_logging()
    try:
        with LOG_FILE.open("a", encoding="utf-8") as log_file:
            log_file.write("\n" * 5 + f"Bot boot at {datetime.now().strftime('%Y-%m-%d %H:%M')}\n")
    except Exception:
        logger.exception("Failed to write boot banner to log file")
    logger.info("Starting bot runtime debug=%s database_path=%s", DEBUG, DATABASE_PATH)

    try:
        # Initialize the database once; database/config failures are fatal.
        await initialize_db()
        await run_telegram_runtime_once()
    except Exception:
        logger.exception("Fatal error during bot runtime")
        notify_console("Bot encountered a fatal error; check logs.", prefix=BOOTSTRAP_PREFIX)
        raise

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user via keyboard interrupt")
        notify_console("Bot stopped by user.", prefix=BOOTSTRAP_PREFIX)
