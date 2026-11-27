"""Background jobs for daily quizzes."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import aiosqlite
from aiogram.types import InputPollOption, ReplyParameters

from src.config import QUIZ_CHECK_INTERVAL_SECONDS
from src.infrastructure.telegram.quiz import quiz_session_key
from src.slices.daily_quiz.application.question_generator import (
    generate_daily_quiz_question,
)
from src.slices.daily_quiz.domain import DailyQuizQuestion, DailyQuizSession, KnowledgeAwardResult
from src.slices.daily_quiz.infrastructure.quiz_repository import DailyQuizRepository

logger = logging.getLogger(__name__)

QuestionGenerator = Callable[..., Awaitable[DailyQuizQuestion]]
Sleep = Callable[[float], Awaitable[None]]
NATIVE_CLOSE_GRACE = timedelta(minutes=2)
# A poll update can arrive before sendPoll returns its ID or just before closure.
native_quiz_lock = asyncio.Lock()


async def run_daily_quiz_once(
    bot: Any,
    *,
    repository: DailyQuizRepository | None = None,
    question_generator: QuestionGenerator = generate_daily_quiz_question,
    now: datetime | None = None,
    rng: random.Random | None = None,
    allow_native_fallback: bool = True,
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

    native_cutoff = current_time - NATIVE_CLOSE_GRACE if allow_native_fallback else None
    for session in await repo.list_expired_sessions(current_time, native_cutoff=native_cutoff):
        if session.poll_id is not None:
            await close_native_quiz(bot, repo=repo, poll_id=session.poll_id, now=current_time)
        else:
            result = await repo.close_session_and_award(session.session_key, closed_at=current_time)
            await _publish_quiz_results(bot, session, result)


async def run_daily_quiz_background_jobs(
    bot: Any,
    *,
    repository: DailyQuizRepository | None = None,
    sleep: Sleep = asyncio.sleep,
    check_interval_seconds: int = QUIZ_CHECK_INTERVAL_SECONDS,
) -> None:
    """Run daily quiz jobs until cancelled."""
    repo = repository or DailyQuizRepository()
    clock = asyncio.get_running_loop().time
    fallback_ready_at = clock() + NATIVE_CLOSE_GRACE.total_seconds()
    while True:
        try:
            await run_daily_quiz_once(
                bot, repository=repo, allow_native_fallback=clock() >= fallback_ready_at,
            )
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
    explanation = " ".join(question.knowledge_text.split())
    async with native_quiz_lock:
        sent = await bot.send_poll(
            chat_id=telegram_chat_id,
            question=question.question,
            options=[InputPollOption(text=option) for option in question.options],
            type="quiz",
            is_anonymous=False,
            allows_multiple_answers=False,
            allows_revoting=False,
            correct_option_ids=[question.correct_option_index],
            hide_results_until_closes=True,
            open_period=vote_time_minutes * 60,
            description="Ответы видны участникам после завершения викторины.",
            explanation=explanation if len(explanation) <= 200 else None,
        )
        quiz_message_id = sent.message_id
        try:
            created_at = _as_utc(getattr(sent, "date", None) or now)
            closes_at = getattr(sent.poll, "close_date", None) or (
                created_at + timedelta(minutes=vote_time_minutes)
            )
            session = await repo.create_session(
                session_key=quiz_session_key(telegram_chat_id, quiz_message_id),
                telegram_chat_id=telegram_chat_id,
                quiz_message_id=quiz_message_id,
                question=question,
                created_at=created_at,
                closes_at=_as_utc(closes_at),
                poll_id=sent.poll.id,
            )
        except Exception:
            try:
                await bot.stop_poll(chat_id=telegram_chat_id, message_id=quiz_message_id)
            except Exception:
                logger.exception("Could not stop unsaved quiz chat_id=%s message_id=%s", telegram_chat_id, quiz_message_id)
            raise
    if pin_enabled:
        await _pin_quiz_message(
            bot,
            telegram_chat_id=telegram_chat_id,
            quiz_message_id=quiz_message_id,
        )
    return session


async def close_native_quiz(
    bot: Any,
    *,
    repo: DailyQuizRepository,
    poll_id: str,
    now: datetime,
    expected_voters: int | None = None,
) -> bool:
    async with native_quiz_lock:
        session = await repo.get_session_by_poll_id(poll_id)
        if session is None or session.status != "active":
            return False
        if expected_voters is not None and await repo.count_votes(session.session_key) < expected_voters:
            # Allow late updates to be stored before the scheduler settles awards.
            return False
        result = await repo.close_session_and_award(session.session_key, closed_at=now)
    await _publish_quiz_results(bot, session, result)
    return True


async def _publish_quiz_results(
    bot: Any,
    session: DailyQuizSession,
    result: KnowledgeAwardResult,
) -> None:
    winner_names = await _resolve_quiz_winner_names(
        bot,
        telegram_chat_id=session.telegram_chat_id,
        user_ids=result.awarded_user_ids,
    )
    try:
        text = _format_closed_quiz_message(session, winner_names)
        if session.poll_id is not None:
            await bot.send_message(
                chat_id=session.telegram_chat_id,
                text=text,
                reply_parameters=ReplyParameters(
                    message_id=session.quiz_message_id, allow_sending_without_reply=True,
                ),
            )
        else:
            await bot.edit_message_text(
                chat_id=session.telegram_chat_id,
                message_id=session.quiz_message_id,
                text=text,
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


def _format_closed_quiz_message(
    session: DailyQuizSession,
    winner_names: tuple[str, ...],
) -> str:
    correct_letter = chr(ord("A") + session.question.correct_option_index)
    text = "\n".join(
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
            "Крупицу знаний получили: ",
        ]
    )
    winners = "никто" if not winner_names else ""
    for index, name in enumerate(winner_names):
        next_winner = f", {name}" if winners else name
        remaining = len(winner_names) - index
        suffix = f" и ещё {remaining}" if winners else f"{remaining} участников"
        if len(text) + len(winners) + len(next_winner) + len(suffix) + 1 > 4096:
            winners += suffix
            break
        winners += next_winner
    return f"{text}{winners}."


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
