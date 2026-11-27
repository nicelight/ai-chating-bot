from aiogram import Bot, Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from src.handlers.conversation.utils import is_group_command_admin

router = Router()


@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot) -> None:
    """Greet the group administrator who invoked the command."""
    if await is_group_command_admin(message, bot):
        await message.answer("Hello! I am an AI assistant bot for Telegram communities.")
