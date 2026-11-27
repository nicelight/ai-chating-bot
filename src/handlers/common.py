from aiogram import Bot, Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from src.handlers.conversation.utils import is_user_admin
from src.infrastructure.telegram.message_sender import answer_command_privately

router = Router()

@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot) -> None:
    """Greet the group administrator who invoked the command."""
    if message.chat.type not in {"group", "supergroup"} or message.sender_chat is not None:
        return
    caller = message.from_user
    if caller is None or caller.is_bot or not await is_user_admin(bot, message.chat.id, caller.id):
        return

    await answer_command_privately(message, "Hello! I am an AI assistant bot for Telegram communities.")
