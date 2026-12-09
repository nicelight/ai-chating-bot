"""Report readiness after an actual successful Telegram long poll."""

import logging
import os
import re

from aiogram import Bot
from aiogram.methods import GetUpdates

logger = logging.getLogger(__name__)


def register_readiness_probe(bot: Bot) -> None:
    marker = os.getenv("BRIGADIR_READINESS_MARKER", "")
    if re.fullmatch(r"[0-9a-f]{32}", marker) is None:
        return

    ready = False

    @bot.session.middleware()
    async def log_first_successful_poll(make_request, telegram_bot, method):
        nonlocal ready
        result = await make_request(telegram_bot, method)
        if isinstance(method, GetUpdates) and not ready:
            ready = True
            logger.info("BRIGADIR_TELEGRAM_READY %s", marker)
        return result
