"""Application-level Telegram router composition."""

from aiogram import Router

from src.handlers import anti_spam, common, conversation, daily_quiz, debate, multi_agent, source_work
from .debate_history import DebateHistoryMiddleware


def build_application_router() -> Router:
    """Build the Telegram application router from feature routers."""
    router = Router(name="application")
    router.startup.register(source_work.start_source_work)
    router.shutdown.register(source_work.stop_source_work)
    router.message.outer_middleware(DebateHistoryMiddleware())
    router.include_router(common.router)
    router.include_router(debate.router)
    router.include_router(multi_agent.router)
    router.include_router(conversation.router)
    router.include_router(anti_spam.router)
    router.include_router(daily_quiz.router)
    return router


__all__ = ["build_application_router"]
