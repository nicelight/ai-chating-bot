from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

router = Router()

@router.message(CommandStart())
async def cmd_start(message: Message):
    """Handler for the /start command."""
    await message.answer("Hello! I am an AI assistant bot for Telegram communities.")
