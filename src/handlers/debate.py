"""Group debate command, private explanations, and individual reward claims."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone
from weakref import WeakValueDictionary

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery, EphemeralMessageParameters, InaccessibleMessage, InlineKeyboardButton,
    InlineKeyboardMarkup, Message, Update,
)

from src.handlers.conversation.settings import (
    get_conversation_settings, get_or_create_group, is_client_group_allowed,
)
from src.handlers.conversation.utils import is_user_admin
from src.infrastructure.telegram.message_sender import answer_command, telegram_chunks
from src.slices.debate_summary.assessment import assess_debate
from src.slices.debate_summary.history import recent_debate_messages
from src.slices.debate_summary.repository import DebateEntry, DebateRepository, DebateRun

router = Router(name="debate_summary")
logger = logging.getLogger(__name__)
_chat_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

_DENIALS = {
    "low_karma": "С радостью помогу, когда твоя карма в этой группе достигнет 10.",
    "daily_limit": "Ты уже вызывал разбор сегодня. Следующий вызов доступен после полуночи по UTC.",
}


async def _enabled(chat_id: int) -> bool:
    if not await is_client_group_allowed(chat_id):
        return False
    group_id = await get_or_create_group(chat_id)
    return (await get_conversation_settings(group_id))["is_active"]


def _button(label: str, action: str, chat_id: int, run_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=label, callback_data=f"debate:{action}:{chat_id}:{run_id}")
    ]])


async def _publish(message: Message, db: DebateRepository, run: DebateRun) -> None:
    chat_id = message.chat.id
    if not run.scores_sent:
        scores = [f"{p.name} · {p.score} из 10" for p in run.participants]
        await message.answer(
            "Солидность аргументов\n" + "\n".join(scores), parse_mode=None,
            reply_markup=_button("Подробности", "details", chat_id, run.id),
        )
        await db.mark_sent(chat_id, run.id, "scores")
    if not run.awards_sent:
        awards = [f"{p.name} · {p.award}" for p in run.participants]
        await message.answer(
            "Крупицы к получению\n" + "\n".join(awards), parse_mode=None,
            reply_markup=_button("Забрать крупицы", "claim", chat_id, run.id),
        )
        await db.mark_sent(chat_id, run.id, "awards")


@router.message(Command("debate_summary"))
async def cmd_debate_summary(
    message: Message, bot: Bot, event_update: Update | None = None,
    debate_window: list[dict] | None = None,
) -> None:
    if message.chat.type not in {"group", "supergroup"}:
        await message.answer("Разбор беседы доступен в группе.")
        return
    chat_id = message.chat.id
    sender = message.from_user
    anonymous_admin = bool(message.sender_chat and message.sender_chat.id == chat_id)
    if not anonymous_admin and (message.sender_chat or not sender or sender.is_bot):
        return
    if not await _enabled(chat_id):
        await answer_command(message, "Разбор доступен в авторизованной группе с включённым разговорным режимом.", public=False)
        return

    command_id = message.message_id
    if command_id == 0:
        if event_update is None or message.ephemeral_message_id is None:
            return
        # Ephemeral message IDs can be reused. The update ID is stable on redelivery.
        command_id = -1 - event_update.update_id
    history = debate_window
    if history is None:
        history = await recent_debate_messages(chat_id, message.message_id or 2**63 - 1)
    caller_id = chat_id if anonymous_admin else sender.id
    admin = anonymous_admin or await is_user_admin(bot, chat_id, caller_id)
    day = datetime.now(timezone.utc).date().isoformat()
    db = DebateRepository()
    access = await db.access(chat_id, caller_id, admin, day)
    if access == "low_karma":
        await answer_command(message, _DENIALS[access], public=False)
        return

    lock = _chat_locks.setdefault(chat_id, asyncio.Lock())
    queued = lock.locked()
    async with lock:
        existing = await db.get_by_command(chat_id, command_id)
        if existing and existing.scores_sent and existing.awards_sent:
            return
        if queued:
            access = await db.access(chat_id, caller_id, admin, day)
        if access != "low_karma":
            pending = existing or await db.get_unpublished(chat_id, caller_id)
            if pending:
                await _publish(message, db, pending)
                return
        if access != "ok":
            await answer_command(message, _DENIALS[access], public=False)
            return
        message_ids: dict[int, list[int]] = defaultdict(list)
        names: dict[int, str] = {}
        for row in history:
            author = row.get("author_id")
            if author is None or not row.get("text"):
                continue
            message_ids[author].append(row["message_id"])
            name = " ".join((row.get("name") or "").split())
            names[author] = name[:48] or f"Участник {author}"
        participants = {author: name for author, name in names.items() if len(message_ids[author]) >= 2}
        if not participants:
            await message.answer("В последних 50 сообщениях нет участников с двумя текстовыми репликами для оценки.")
            return
        await message.answer("Разберу последние 50 сообщений и оценю доводы каждого, кто написал хотя бы две текстовые реплики.")
        try:
            assessments = await assess_debate(history, participants)
        except Exception:
            logger.exception("Debate assessment failed chat=%s command=%s", chat_id, command_id)
            await message.answer("Не удалось завершить разбор. Дневной вызов сохранён.")
            return
        if not await _enabled(chat_id):
            return
        if not assessments:
            await message.answer("В этой беседе недостаточно контекста для оценки. Дневной вызов сохранён.")
            return
        entries = [
            DebateEntry(author, participants[author], *assessment)
            for author, assessment in assessments.items()
        ]
        run = await db.save(
            chat_id, command_id, caller_id, admin, day,
            max(row["message_id"] for row in history), entries,
        )
        if run is None:
            await answer_command(message, "Доступ к разбору изменился. Попробуй вызвать команду позже.", public=False)
            return
        await _publish(message, db, run)


@router.callback_query(F.data.startswith("debate:"))
async def debate_callback(query: CallbackQuery) -> None:
    message = query.message
    parts = (query.data or "").split(":")
    if (message is None or isinstance(message, InaccessibleMessage)
            or message.chat.type not in {"group", "supergroup"} or query.from_user.is_bot
            or len(parts) != 4 or parts[1] not in {"details", "claim"}
            or parts[2] != str(message.chat.id) or not parts[3].isascii()
            or not parts[3].isdigit() or len(parts[3]) > 18):
        await query.answer("Разбор недоступен.", show_alert=True)
        return
    chat_id, run_id, user_id = message.chat.id, int(parts[3]), query.from_user.id
    if not await _enabled(chat_id):
        await query.answer("Разбор недоступен в этой группе.", show_alert=True)
        return
    db = DebateRepository()
    if parts[1] == "claim":
        receipt = await db.claim(chat_id, run_id, user_id)
        if receipt is None:
            await query.answer("В этом разборе для тебя нет крупиц к получению.", show_alert=True)
            return
        if receipt.already_claimed:
            await query.answer("Ты уже забрал крупицы за этот разбор.", show_alert=True)
            return
        before = (receipt.total_crumbs - receipt.amount) % 10
        await query.answer(
            f"Получено крупиц: {receipt.amount}. Было {before}, стало {before + receipt.amount}. "
            f"Карма +{receipt.karma_gain}, остаток крупиц: {receipt.total_crumbs % 10}. "
            "Поздравляем! Спасибо за хорошее общение в чате.", show_alert=True,
        )
        return
    if await db.karma(chat_id, user_id) < 0:
        await query.answer("Рассуждения доступны при карме от нуля.", show_alert=True)
        return
    run = await db.get(chat_id, run_id)
    if run is None:
        await query.answer("Разбор не найден.", show_alert=True)
        return
    details = "\n\n".join(f"{p.name} · {p.score} из 10\n{p.reason}" for p in run.participants)
    await query.answer()
    for chunk in telegram_chunks(details):
        await message.answer(
            chunk, parse_mode=None,
            ephemeral_message_parameters=EphemeralMessageParameters(
                receiver_user_id=user_id, callback_query_id=query.id,
            ),
        )
