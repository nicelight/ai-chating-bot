"""Daily quiz Telegram handlers package."""

from aiogram import Router

from . import callbacks

router = Router()
router.include_router(callbacks.router)

__all__ = ["router"]
