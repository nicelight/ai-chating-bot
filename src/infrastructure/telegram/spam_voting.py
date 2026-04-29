"""Telegram inline voting adapters for spam review sessions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

SpamVoteChoice = Literal["spam", "not_spam"]
CallbackAnswerStatus = Literal["ok", "failed_provider_error"]

_SESSION_KEY_RE = re.compile(
    r"^telegram-group:(?P<chat_id>-?[0-9]+):message:(?P<message_id>[1-9][0-9]*):spam-vote$"
)
_CALLBACK_DATA_RE = re.compile(
    r"^spam_vote:(?P<choice>spam|not_spam):(?P<chat_id>-?[0-9]+):(?P<message_id>[1-9][0-9]*)$"
)


@dataclass(frozen=True)
class SpamVoteCallbackPayload:
    vote_session_key: str
    choice: SpamVoteChoice
    telegram_chat_id: int
    telegram_message_id: int


@dataclass(frozen=True)
class CallbackAnswerResult:
    status: CallbackAnswerStatus
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status == "ok"


def create_spam_vote_keyboard(vote_session_key: str) -> InlineKeyboardMarkup:
    """Build the inline keyboard used for community spam voting."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Спам",
                    callback_data=make_spam_vote_callback_data(
                        vote_session_key,
                        "spam",
                    ),
                ),
                InlineKeyboardButton(
                    text="Не спам",
                    callback_data=make_spam_vote_callback_data(
                        vote_session_key,
                        "not_spam",
                    ),
                ),
            ]
        ]
    )


def make_spam_vote_callback_data(
    vote_session_key: str,
    choice: SpamVoteChoice,
) -> str:
    """Create compact Telegram callback data for a spam vote choice."""
    if choice not in ("spam", "not_spam"):
        raise ValueError("choice must be 'spam' or 'not_spam'")

    chat_id, message_id = _parse_vote_session_key(vote_session_key)
    return f"spam_vote:{choice}:{chat_id}:{message_id}"


def parse_spam_vote_callback_data(data: str) -> SpamVoteCallbackPayload:
    """Parse Telegram callback data back to the public vote callback shape."""
    match = _CALLBACK_DATA_RE.fullmatch(data)
    if not match:
        raise ValueError("invalid spam vote callback data")

    choice = match.group("choice")
    chat_id = int(match.group("chat_id"))
    message_id = int(match.group("message_id"))
    return SpamVoteCallbackPayload(
        vote_session_key=_vote_session_key(chat_id, message_id),
        choice=_coerce_choice(choice),
        telegram_chat_id=chat_id,
        telegram_message_id=message_id,
    )


async def answer_callback(
    callback_query: Any,
    text: str,
    *,
    show_alert: bool = False,
) -> CallbackAnswerResult:
    """Answer a Telegram callback query and map provider failures."""
    try:
        await callback_query.answer(text=text, show_alert=show_alert)
    except Exception as exc:  # noqa: BLE001 - fake callback objects use plain errors.
        return CallbackAnswerResult(
            status="failed_provider_error",
            error=str(exc),
        )
    return CallbackAnswerResult(status="ok")


async def answer_vote_accepted(callback_query: Any) -> CallbackAnswerResult:
    return await answer_callback(callback_query, "Голос принят")


async def answer_vote_changed(callback_query: Any) -> CallbackAnswerResult:
    return await answer_callback(callback_query, "Голос обновлен")


async def answer_vote_rejected(
    callback_query: Any,
    text: str,
) -> CallbackAnswerResult:
    return await answer_callback(callback_query, text, show_alert=True)


def _parse_vote_session_key(vote_session_key: str) -> tuple[int, int]:
    match = _SESSION_KEY_RE.fullmatch(vote_session_key)
    if not match:
        raise ValueError("invalid spam vote session key")
    return int(match.group("chat_id")), int(match.group("message_id"))


def _vote_session_key(chat_id: int, message_id: int) -> str:
    return f"telegram-group:{chat_id}:message:{message_id}:spam-vote"


def _coerce_choice(choice: str) -> SpamVoteChoice:
    if choice == "spam":
        return "spam"
    if choice == "not_spam":
        return "not_spam"
    raise ValueError("choice must be 'spam' or 'not_spam'")


__all__ = [
    "CallbackAnswerResult",
    "CallbackAnswerStatus",
    "SpamVoteCallbackPayload",
    "SpamVoteChoice",
    "answer_callback",
    "answer_vote_accepted",
    "answer_vote_changed",
    "answer_vote_rejected",
    "create_spam_vote_keyboard",
    "make_spam_vote_callback_data",
    "parse_spam_vote_callback_data",
]
