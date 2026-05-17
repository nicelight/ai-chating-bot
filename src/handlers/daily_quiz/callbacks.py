"""Telegram callback handlers for daily quiz voting."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from aiogram import F, Router
from aiogram.types import CallbackQuery

from src.infrastructure.telegram.quiz import parse_quiz_callback_data
from src.slices.daily_quiz.infrastructure.quiz_repository import DailyQuizRepository

router = Router()


@router.callback_query(F.data.startswith("quiz:"))
async def handle_daily_quiz_callback(callback_query: CallbackQuery) -> None:
    await process_daily_quiz_callback(callback_query)


async def process_daily_quiz_callback(
    callback_query: Any,
    *,
    repository: DailyQuizRepository | None = None,
    now: datetime | None = None,
) -> str | None:
    repo = repository or DailyQuizRepository()
    current_time = _as_utc(now or datetime.now(timezone.utc))
    try:
        payload = parse_quiz_callback_data(str(callback_query.data))
    except ValueError:
        await _answer(callback_query, "Некорректные данные викторины", show_alert=True)
        return None

    session = await repo.get_session(payload.session_key)
    if session is None or not _callback_matches_session(callback_query, payload):
        await _answer(callback_query, "Викторина не найдена", show_alert=True)
        return None
    if session.status != "active" or session.closes_at <= current_time:
        await _answer(callback_query, "Голосование уже закрыто", show_alert=True)
        return None

    voter = getattr(callback_query, "from_user", None)
    voter_user_id = getattr(voter, "id", None)
    if (
        voter is None
        or not isinstance(voter_user_id, int)
        or voter_user_id < 1
        or getattr(voter, "is_bot", False)
    ):
        await _answer(callback_query, "Не удалось определить участника", show_alert=True)
        return None

    outcome = await repo.record_vote(
        session_key=payload.session_key,
        voter_telegram_user_id=voter_user_id,
        choice_index=payload.choice_index,
        voted_at=current_time,
    )
    if outcome == "duplicate":
        await _answer(callback_query, "Вы уже выбрали ответ", show_alert=True)
    else:
        await _answer(callback_query, "Ответ принят")
    return outcome


def _callback_matches_session(callback_query: Any, payload: Any) -> bool:
    message = getattr(callback_query, "message", None)
    chat = getattr(message, "chat", None)
    return (
        getattr(chat, "id", None) == payload.telegram_chat_id
        and getattr(message, "message_id", None) == payload.quiz_message_id
    )


async def _answer(callback_query: Any, text: str, *, show_alert: bool = False) -> None:
    try:
        await callback_query.answer(text=text, show_alert=show_alert)
    except Exception:
        return


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


__all__ = ["process_daily_quiz_callback", "router"]
