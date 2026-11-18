"""Background jobs for daily quizzes."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import aiosqlite

from src.config import QUIZ_CHECK_INTERVAL_SECONDS
from src.infrastructure.telegram.quiz import create_quiz_keyboard, quiz_session_key
from src.slices.daily_quiz.application.question_generator import (
    generate_daily_quiz_question,
)
from src.slices.daily_quiz.domain import DailyQuizQuestion, DailyQuizSession
from src.slices.daily_quiz.infrastructure.quiz_repository import DailyQuizRepository

logger = logging.getLogger(__name__)

QuestionGenerator = Callable[..., Awaitable[DailyQuizQuestion]]
Sleep = Callable[[float], Awaitable[None]]


async def run_daily_quiz_once(
    bot: Any,
    *,
    repository: DailyQuizRepository | None = None,
    question_generator: QuestionGenerator = generate_daily_quiz_question,
    now: datetime | None = None,
    rng: random.Random | None = None,
) -> None:
    """Plan, send, and close due quiz sessions once."""
    repo = repository or DailyQuizRepository()
    current_time = _as_utc(now or datetime.now(timezone.utc))
    random_source = rng or random.Random()

    await _ensure_today_schedules(repo, current_time, random_source)
    for schedule in await repo.list_due_schedules(current_time):
        claimed_schedule = await repo.claim_schedule_for_sending(
            schedule.id,
            now=current_time,
        )
        if claimed_schedule is None:
            continue
        try:
            _enabled, thematic, vote_time_minutes = await repo.get_group_quiz_settings(
                claimed_schedule.telegram_chat_id
            )
            pin_enabled = await repo.get_group_quiz_pin_enabled(
                claimed_schedule.telegram_chat_id
            )
            if not await repo.is_scheduled_quiz_allowed(claimed_schedule.telegram_chat_id):
                await repo.mark_schedule_skipped(claimed_schedule.id)
                continue
            question = await question_generator(
                group_name=str(claimed_schedule.telegram_chat_id),
                thematic=thematic,
            )
            if not await repo.is_scheduled_quiz_allowed(claimed_schedule.telegram_chat_id):
                await repo.mark_schedule_skipped(claimed_schedule.id)
                continue
            await _send_scheduled_quiz(
                bot,
                repo=repo,
                telegram_chat_id=claimed_schedule.telegram_chat_id,
                schedule_id=claimed_schedule.id,
                question=question,
                vote_time_minutes=vote_time_minutes,
                pin_enabled=pin_enabled,
                now=current_time,
            )
        except aiosqlite.OperationalError:
            raise
        except Exception:
            logger.exception(
                "Failed to send daily quiz chat_id=%s schedule_id=%s",
                claimed_schedule.telegram_chat_id,
                claimed_schedule.id,
            )
            await repo.mark_schedule_skipped(claimed_schedule.id)

    for session in await repo.list_expired_sessions(current_time):
        await _close_quiz(bot, repo=repo, session=session, now=current_time)


async def run_daily_quiz_background_jobs(
    bot: Any,
    *,
    repository: DailyQuizRepository | None = None,
    sleep: Sleep = asyncio.sleep,
    check_interval_seconds: int = QUIZ_CHECK_INTERVAL_SECONDS,
) -> None:
    """Run daily quiz jobs until cancelled."""
    repo = repository or DailyQuizRepository()
    while True:
        try:
            await run_daily_quiz_once(bot, repository=repo)
        except aiosqlite.OperationalError as exc:
            error_code = getattr(exc, "sqlite_errorcode", None)
            if error_code is not None:
                # Extended SQLite result codes retain the primary code in the low byte.
                transient = (error_code & 0xFF) in {5, 6}  # SQLITE_BUSY / SQLITE_LOCKED
            else:
                # Python 3.10 does not expose sqlite_errorcode.
                transient = str(exc) in {
                    "database is locked",
                    "database is busy",
                    "database table is locked",
                    "database schema is locked",
                }
            if not transient:
                raise
            logger.warning("Daily quiz database is busy; retrying next interval: %s", exc)
        await sleep(check_interval_seconds)


async def send_daily_quiz_now(
    bot: Any,
    *,
    telegram_chat_id: int,
    repository: DailyQuizRepository | None = None,
    question_generator: QuestionGenerator = generate_daily_quiz_question,
    now: datetime | None = None,
) -> DailyQuizSession:
    """Generate and send one quiz immediately for an admin command."""
    repo = repository or DailyQuizRepository()
    current_time = _as_utc(now or datetime.now(timezone.utc))
    _enabled, thematic, vote_time_minutes = await repo.get_group_quiz_settings(
        telegram_chat_id
    )
    pin_enabled = await repo.get_group_quiz_pin_enabled(telegram_chat_id)
    question = await question_generator(
        group_name=str(telegram_chat_id),
        thematic=thematic,
    )
    return await _publish_quiz(
        bot,
        repo=repo,
        telegram_chat_id=telegram_chat_id,
        question=question,
        vote_time_minutes=vote_time_minutes,
        pin_enabled=pin_enabled,
        now=current_time,
    )


async def _ensure_today_schedules(
    repo: DailyQuizRepository,
    now: datetime,
    rng: random.Random,
) -> None:
    quiz_date = now.date().isoformat()
    for chat_id, _thematic in await repo.list_active_quiz_chats():
        scheduled_at = _random_time_until_end_of_day(now, rng)
        await repo.ensure_schedule(
            telegram_chat_id=chat_id,
            quiz_date=quiz_date,
            scheduled_at=scheduled_at,
            created_at=now,
        )


def _random_time_until_end_of_day(now: datetime, rng: random.Random) -> datetime:
    day_end = (now + timedelta(days=1)).replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )
    seconds = max(0, int((day_end - now).total_seconds()))
    return now + timedelta(seconds=rng.randint(0, seconds))


async def _send_scheduled_quiz(
    bot: Any,
    *,
    repo: DailyQuizRepository,
    telegram_chat_id: int,
    schedule_id: int,
    question: DailyQuizQuestion,
    vote_time_minutes: int,
    pin_enabled: bool,
    now: datetime,
) -> None:
    session = await _publish_quiz(
        bot,
        repo=repo,
        telegram_chat_id=telegram_chat_id,
        question=question,
        vote_time_minutes=vote_time_minutes,
        pin_enabled=pin_enabled,
        now=now,
    )
    await repo.mark_schedule_sent(schedule_id, quiz_message_id=session.quiz_message_id)


async def _publish_quiz(
    bot: Any,
    *,
    repo: DailyQuizRepository,
    telegram_chat_id: int,
    question: DailyQuizQuestion,
    vote_time_minutes: int,
    pin_enabled: bool,
    now: datetime,
) -> DailyQuizSession:
    text = _format_quiz_message(question, vote_time_minutes=vote_time_minutes)
    sent = await bot.send_message(telegram_chat_id, text)
    quiz_message_id = int(getattr(sent, "message_id"))
    session_key = quiz_session_key(telegram_chat_id, quiz_message_id)
    await bot.edit_message_reply_markup(
        chat_id=telegram_chat_id,
        message_id=quiz_message_id,
        reply_markup=create_quiz_keyboard(session_key, len(question.options)),
    )
    if pin_enabled:
        await _pin_quiz_message(
            bot,
            telegram_chat_id=telegram_chat_id,
            quiz_message_id=quiz_message_id,
        )
    return await repo.create_session(
        session_key=session_key,
        telegram_chat_id=telegram_chat_id,
        quiz_message_id=quiz_message_id,
        question=question,
        created_at=now,
        closes_at=now + timedelta(minutes=vote_time_minutes),
    )


async def _close_quiz(
    bot: Any,
    *,
    repo: DailyQuizRepository,
    session: DailyQuizSession,
    now: datetime,
) -> None:
    result = await repo.close_session_and_award(session.session_key, closed_at=now)
    winner_names = await _resolve_quiz_winner_names(
        bot,
        telegram_chat_id=session.telegram_chat_id,
        user_ids=result.awarded_user_ids,
    )
    try:
        await bot.edit_message_text(
            chat_id=session.telegram_chat_id,
            message_id=session.quiz_message_id,
            text=_format_closed_quiz_message(session, winner_names),
            reply_markup=None,
        )
    except Exception:
        logger.exception(
            "Failed to close daily quiz message chat_id=%s message_id=%s",
            session.telegram_chat_id,
            session.quiz_message_id,
        )
    await _unpin_quiz_message(
        bot,
        telegram_chat_id=session.telegram_chat_id,
        quiz_message_id=session.quiz_message_id,
    )


def _format_quiz_message(
    question: DailyQuizQuestion,
    *,
    vote_time_minutes: int,
) -> str:
    lines = [
        "Ежедневная викторина",
        "",
        question.question,
        "",
    ]
    for index, option in enumerate(question.options):
        lines.append(f"{chr(ord('A') + index)}. {option}")
    lines.append("")
    lines.append(f"На голосование есть {vote_time_minutes} минут.")
    return "\n".join(lines)


def _format_closed_quiz_message(
    session: DailyQuizSession,
    winner_names: tuple[str, ...],
) -> str:
    correct_letter = chr(ord("A") + session.question.correct_option_index)
    winners_text = ", ".join(winner_names) if winner_names else "никто"
    return "\n".join(
        [
            "Викторина завершена",
            "",
            session.question.question,
            "",
            f"Правильный ответ: {correct_letter}. "
            f"{session.question.options[session.question.correct_option_index]}",
            "",
            f"Крупица знаний: {session.question.knowledge_text}",
            "",
            f"Крупицу знаний получили: {winners_text}.",
        ]
    )


async def _pin_quiz_message(
    bot: Any,
    *,
    telegram_chat_id: int,
    quiz_message_id: int,
) -> None:
    try:
        await bot.pin_chat_message(
            chat_id=telegram_chat_id,
            message_id=quiz_message_id,
            disable_notification=True,
        )
    except Exception as exc:
        logger.info(
            "Daily quiz message was not pinned chat_id=%s message_id=%s error=%s",
            telegram_chat_id,
            quiz_message_id,
            exc,
        )


async def _unpin_quiz_message(
    bot: Any,
    *,
    telegram_chat_id: int,
    quiz_message_id: int,
) -> None:
    try:
        await bot.unpin_chat_message(
            chat_id=telegram_chat_id,
            message_id=quiz_message_id,
        )
    except Exception as exc:
        logger.info(
            "Daily quiz message was not unpinned chat_id=%s message_id=%s error=%s",
            telegram_chat_id,
            quiz_message_id,
            exc,
        )


async def _resolve_quiz_winner_names(
    bot: Any,
    *,
    telegram_chat_id: int,
    user_ids: tuple[int, ...],
) -> tuple[str, ...]:
    names: list[str] = []
    for user_id in user_ids:
        names.append(await _resolve_quiz_winner_name(bot, telegram_chat_id, user_id))
    return tuple(names)


async def _resolve_quiz_winner_name(
    bot: Any,
    telegram_chat_id: int,
    user_id: int,
) -> str:
    try:
        member = await bot.get_chat_member(telegram_chat_id, user_id)
    except Exception:
        logger.exception(
            "Failed to resolve daily quiz winner name chat_id=%s user_id=%s",
            telegram_chat_id,
            user_id,
        )
        return f"user {user_id}"
    user = getattr(member, "user", None)
    username = str(getattr(user, "username", "") or "").strip()
    if username:
        return username if username.startswith("@") else f"@{username}"
    full_name = str(getattr(user, "full_name", "") or "").strip()
    if full_name:
        return full_name
    first_name = str(getattr(user, "first_name", "") or "").strip()
    last_name = str(getattr(user, "last_name", "") or "").strip()
    name = " ".join(part for part in (first_name, last_name) if part)
    return name or f"user {user_id}"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


__all__ = [
    "run_daily_quiz_background_jobs",
    "run_daily_quiz_once",
    "send_daily_quiz_now",
]
