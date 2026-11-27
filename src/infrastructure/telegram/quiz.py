"""Telegram inline voting helpers for daily quizzes."""

from __future__ import annotations

import re
from dataclasses import dataclass

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

_SESSION_KEY_RE = re.compile(
    r"^telegram-group:(?P<chat_id>-?[0-9]+):quiz-message:(?P<message_id>[1-9][0-9]*):daily-quiz$"
)
_CALLBACK_DATA_RE = re.compile(
    r"^quiz:(?P<chat_id>-?[0-9]+):(?P<message_id>[1-9][0-9]*):(?P<choice>[0-4])$"
)


@dataclass(frozen=True)
class QuizCallbackPayload:
    session_key: str
    telegram_chat_id: int
    quiz_message_id: int
    choice_index: int


def quiz_session_key(telegram_chat_id: int, quiz_message_id: int) -> str:
    if quiz_message_id < 1:
        raise ValueError("quiz_message_id must be positive")
    return (
        f"telegram-group:{telegram_chat_id}:quiz-message:"
        f"{quiz_message_id}:daily-quiz"
    )


def create_quiz_keyboard(session_key: str, option_count: int) -> InlineKeyboardMarkup:
    if type(option_count) is not int or not 2 <= option_count <= 5:
        raise ValueError("option_count must be between 2 and 5")
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=chr(ord("A") + index),
                    callback_data=make_quiz_callback_data(session_key, index),
                )
                for index in range(option_count)
            ]
        ]
    )


def make_quiz_callback_data(session_key: str, choice_index: int) -> str:
    if not 0 <= choice_index <= 4:
        raise ValueError("choice_index must be between 0 and 4")
    chat_id, message_id = _parse_session_key(session_key)
    return f"quiz:{chat_id}:{message_id}:{choice_index}"


def parse_quiz_callback_data(data: str) -> QuizCallbackPayload:
    match = _CALLBACK_DATA_RE.fullmatch(data)
    if not match:
        raise ValueError("invalid quiz callback data")
    chat_id = int(match.group("chat_id"))
    message_id = int(match.group("message_id"))
    return QuizCallbackPayload(
        session_key=quiz_session_key(chat_id, message_id),
        telegram_chat_id=chat_id,
        quiz_message_id=message_id,
        choice_index=int(match.group("choice")),
    )


def _parse_session_key(session_key: str) -> tuple[int, int]:
    match = _SESSION_KEY_RE.fullmatch(session_key)
    if not match:
        raise ValueError("invalid quiz session key")
    return int(match.group("chat_id")), int(match.group("message_id"))


__all__ = [
    "QuizCallbackPayload",
    "create_quiz_keyboard",
    "make_quiz_callback_data",
    "parse_quiz_callback_data",
    "quiz_session_key",
]
