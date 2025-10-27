"""Conversation handlers package exposing a unified router."""

from aiogram import Router

from . import commands, messages

router = Router()
router.include_router(commands.router)
router.include_router(messages.router)

__all__ = ["router"]
