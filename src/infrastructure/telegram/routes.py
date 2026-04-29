"""Application-level Telegram router composition."""

from aiogram import Router

from src.handlers import anti_spam, common, conversation


def build_application_router() -> Router:
    """Build the Telegram application router from feature routers."""
    router = Router(name="application")
    router.include_router(common.router)
    router.include_router(conversation.router)
    router.include_router(anti_spam.router)
    return router


__all__ = ["build_application_router"]
