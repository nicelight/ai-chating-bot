"""Telegram message sending helpers."""

from __future__ import annotations

import asyncio
from typing import Any

from aiogram.types import EphemeralMessageParameters, Message

CHUNK_SIZE = 4000
SEND_DELAY_SECONDS = 2


async def answer_command(message: Message, text: str, *, public: bool) -> None:
    """Reply publicly for an admin or ephemerally for an ordinary group user."""
    if public or message.chat.type not in {"group", "supergroup"}:
        await message.answer(text)
        return

    caller = message.from_user
    if caller is None or caller.is_bot or message.sender_chat is not None:
        return

    await message.answer(
        text,
        ephemeral_message_parameters=EphemeralMessageParameters(receiver_user_id=caller.id),
    )


async def send_text_in_chunks(
    bot: Any,
    chat_id: int,
    text: str,
    *,
    reply_to_message_id: int | None = None,
) -> None:
    """Deliver text to Telegram in fixed-size chunks with a delay between sends."""
    if not text:
        return

    chunks = [text[i : i + CHUNK_SIZE] for i in range(0, len(text), CHUNK_SIZE)]
    if not chunks:
        return

    if "```" in chunks[0]:
        if not chunks[0].endswith("\n"):
            chunks[0] += "\n"
        chunks[0] += "```"

    for idx, chunk in enumerate(chunks):
        await asyncio.sleep(SEND_DELAY_SECONDS)
        send_kwargs: dict[str, int] = {}
        if idx == 0 and reply_to_message_id is not None:
            send_kwargs["reply_to_message_id"] = reply_to_message_id
        await bot.send_message(chat_id, chunk, **send_kwargs)
