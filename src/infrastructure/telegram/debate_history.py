"""Observe incoming public messages before Telegram command and content routing."""

import asyncio
import logging
from weakref import WeakValueDictionary

import aiosqlite
from aiogram import BaseMiddleware
from aiogram.types import Message

from src.slices.debate_summary.history import recent_debate_messages, record_message

logger = logging.getLogger(__name__)


class DebateHistoryMiddleware(BaseMiddleware):
    def __init__(self):
        self.chat_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

    async def __call__(self, handler, event: Message, data):
        if event.chat.type not in {"group", "supergroup"}:
            return await handler(event, data)

        chat_id = event.chat.id
        text = event.text or ""
        token = text.split(maxsplit=1)
        debate_command = bool(token and token[0].split("@")[0] == "/debate_summary")
        private = event.ephemeral_message_id is not None or event.receiver_user is not None
        try:
            # Serialize ingestion only. Model requests and Telegram sends run outside this lock.
            async with self.chat_locks.setdefault(chat_id, asyncio.Lock()):
                if debate_command:
                    before_id = event.message_id or 2**63 - 1
                    data["debate_window"] = await recent_debate_messages(chat_id, before_id)
                if not private and event.message_id > 0:
                    user = event.from_user
                    eligible = (
                        user and not user.is_bot and event.sender_chat is None
                        and not event.forward_origin and text.strip() and not text.startswith("/")
                    )
                    await record_message(
                        chat_id, event.message_id, user.id if eligible else None,
                        user.full_name if eligible else "", text if eligible else "",
                    )
        except aiosqlite.Error:
            logger.exception("Could not access debate history for chat %s", chat_id)
        return await handler(event, data)
