"""Two-provider conversation answers and bounded, chat-local comparison votes."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
import logging
import time
from typing import Any, Awaitable, Callable

from aiogram import F, Router
from aiogram.enums import ChatAction
from aiogram.types import CallbackQuery, InaccessibleMessage, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.chat_action import ChatActionSender

from src import config
from src.infrastructure import deepseek_api, openai_api
from src.infrastructure.telegram.message_sender import SEND_DELAY_SECONDS
from src.slices.conversation_assistant.application.message_flow import decide_model_response

router = Router(name="multi_agent")
logger = logging.getLogger(__name__)
VOTE_TTL_SECONDS = 24 * 60 * 60
MAX_SESSIONS_PER_CHAT = 100
MESSAGE_CHUNK_SIZE = 4000
CompletionClient = Callable[..., Awaitable[str]]


@dataclass(frozen=True)
class MultiAgentAnswer:
    label: str
    model: str
    text: str


@dataclass(frozen=True)
class MultiAgentResponse:
    answers: tuple[MultiAgentAnswer, ...]

    @property
    def text(self) -> str:
        return "\n\n".join(
            f"Ответ {answer.label} ({answer.model}):\n{answer.text}"
            for answer in self.answers
        )


@dataclass
class VoteSession:
    created_at: float
    votes: dict[int, str] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_sessions: dict[int, OrderedDict[int, VoteSession]] = {}


def is_multi_agent_enabled(settings: dict[str, Any]) -> bool:
    return bool(settings.get("multi_agent_enabled", False) and deepseek_api.is_configured())


def build_current_focus(history: list[dict[str, Any]], *, max_messages: int = 4) -> str:
    last_assistant = max(
        (index for index, entry in enumerate(history) if entry.get("role") == "assistant"),
        default=-1,
    )
    candidates = [
        str(entry.get("content") or "").strip()
        for entry in history[last_assistant + 1 :]
        if entry.get("role") == "user" and str(entry.get("content") or "").strip()
    ]
    return "\n".join(candidates[-max_messages:])


async def build_multi_agent_response(
    *,
    system_prompt: str,
    content: str,
    current_message: str,
    mode: str,
    allows_no_reply: bool,
    group_name: str | None = None,
    openai_client: CompletionClient | None = None,
    deepseek_client: CompletionClient | None = None,
) -> MultiAgentResponse:
    if openai_api.is_billing_suspended():
        return MultiAgentResponse(())

    async def request_answer(label: str, model: str, client: CompletionClient) -> MultiAgentAnswer | None:
        if openai_api.is_billing_suspended():
            return None
        system = (
            f"{system_prompt}\n\n# Независимый ответ {label}\n"
            f"Сформулируй только свой ответ {label} на текущий запрос. "
            "Не придумывай и не оценивай ответ другой модели."
        )
        question = f"{content}\n\n# Текущий запрос\n{current_message}"
        try:
            raw = await client(
                system_prompt=system, content=question, model=model, group_name=group_name,
            )
        except Exception as exc:
            logger.warning("Multi-agent provider failed slot=%s error_type=%s", label, type(exc).__name__)
            return None
        if not isinstance(raw, str) or not raw.strip():
            return None
        decision = decide_model_response(raw, mode=mode, allows_no_reply=allows_no_reply)
        if decision.action != "send" or not decision.text:
            return None
        return MultiAgentAnswer(label=label, model=model, text=decision.text)

    answers = await asyncio.gather(
        request_answer("A", config.OPENAI_MODEL, openai_client or openai_api.get_chat_completion),
        request_answer("B", config.DEEPSEEK_MODEL, deepseek_client or deepseek_api.get_chat_completion),
    )
    return MultiAgentResponse(tuple(answer for answer in answers if answer is not None))


async def build_multi_agent_response_with_typing(*, bot: Any, chat_id: int, **kwargs: Any) -> MultiAgentResponse:
    async with ChatActionSender(bot=bot, chat_id=chat_id, action=ChatAction.TYPING):
        return await build_multi_agent_response(**kwargs)


def _prune_sessions(now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    for chat_id, sessions in list(_sessions.items()):
        for message_id, session in list(sessions.items()):
            if now - session.created_at >= VOTE_TTL_SECONDS:
                del sessions[message_id]
        while len(sessions) > MAX_SESSIONS_PER_CHAT:
            sessions.popitem(last=False)
        if not sessions:
            del _sessions[chat_id]


def register_vote_message(chat_id: int, message_id: int) -> None:
    _prune_sessions()
    sessions = _sessions.setdefault(chat_id, OrderedDict())
    sessions[message_id] = VoteSession(created_at=time.monotonic())
    sessions.move_to_end(message_id)
    _prune_sessions()


def _vote_counts(votes: dict[int, str]) -> dict[str, int]:
    return {choice: sum(value == choice for value in votes.values()) for choice in ("a", "b")}


def build_vote_keyboard(counts: dict[str, int]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"👍 Ответ A — {counts['a']}", callback_data="multiagent_vote:a"),
        InlineKeyboardButton(text=f"👍 Ответ B — {counts['b']}", callback_data="multiagent_vote:b"),
    ]])


def _telegram_chunks(text: str) -> list[str]:
    """Stay below Telegram's UTF-16 text limit, including astral characters."""
    chunks: list[str] = []
    start = 0
    units = 0
    for index, char in enumerate(text):
        char_units = 2 if ord(char) > 0xFFFF else 1
        if units + char_units > MESSAGE_CHUNK_SIZE:
            chunks.append(text[start:index])
            start = index
            units = 0
        units += char_units
    if start < len(text):
        chunks.append(text[start:])
    return chunks


async def send_multi_agent_response(
    bot: Any,
    chat_id: int,
    response: MultiAgentResponse,
    *,
    reply_to_message_id: int | None = None,
) -> None:
    if not response.answers:
        return
    has_vote = len(response.answers) == 2
    text = response.text + ("\n\nГолосование: какой ответ лучше?" if has_vote else "")
    chunks = _telegram_chunks(text)
    for index, chunk in enumerate(chunks):
        kwargs: dict[str, Any] = {"parse_mode": None}
        if index == 0 and reply_to_message_id is not None:
            kwargs["reply_to_message_id"] = reply_to_message_id
        if index == len(chunks) - 1 and has_vote:
            kwargs["reply_markup"] = build_vote_keyboard({"a": 0, "b": 0})
        await asyncio.sleep(SEND_DELAY_SECONDS)
        sent = await bot.send_message(chat_id, chunk, **kwargs)
        if index == len(chunks) - 1 and has_vote:
            register_vote_message(chat_id, sent.message_id)


async def _active_allowed_group(chat_id: int) -> bool:
    # Lazy import avoids a cycle through conversation's router package.
    from src.handlers.conversation.settings import (
        get_conversation_settings, get_or_create_group, is_client_group_allowed,
    )
    if not await is_client_group_allowed(chat_id):
        return False
    group_id = await get_or_create_group(chat_id)
    return bool((await get_conversation_settings(group_id))["is_active"])


@router.callback_query(F.data.startswith("multiagent_vote:"))
async def handle_multi_agent_vote(callback_query: CallbackQuery) -> None:
    message = getattr(callback_query, "message", None)
    chat = getattr(message, "chat", None)
    chat_id = getattr(chat, "id", None)
    message_id = getattr(message, "message_id", None)
    edit = getattr(message, "edit_reply_markup", None)
    if (
        message is None or isinstance(message, InaccessibleMessage)
        or getattr(chat, "type", None) not in {"group", "supergroup"}
        or type(chat_id) is not int or type(message_id) is not int or message_id < 1
        or not callable(edit)
    ):
        await callback_query.answer("Голосование недоступно.", show_alert=True)
        return
    parts = str(callback_query.data).split(":")
    if len(parts) == 2 and parts[0] == "multiagent_vote":
        choice = parts[1]
    elif len(parts) == 3 and parts[0] == "multiagent_vote" and parts[1] == str(message_id):
        choice = parts[2]
    else:
        choice = None
    actor = getattr(callback_query, "from_user", None)
    user_id = getattr(actor, "id", None)
    if choice not in {"a", "b"} or type(user_id) is not int or user_id < 1 or getattr(actor, "is_bot", False):
        await callback_query.answer("Некорректный голос.", show_alert=True)
        return
    _prune_sessions()
    session = _sessions.get(chat_id, {}).get(message_id)
    if session is None:
        await callback_query.answer("Голосование завершено или устарело.", show_alert=True)
        return
    async with session.lock:
        _prune_sessions()
        if _sessions.get(chat_id, {}).get(message_id) is not session:
            await callback_query.answer("Голосование завершено или устарело.", show_alert=True)
            return
        if not await _active_allowed_group(chat_id):
            await callback_query.answer("Голосование недоступно в этой группе.", show_alert=True)
            return
        if session.votes.get(user_id) != choice:
            votes = {**session.votes, user_id: choice}
            try:
                await edit(reply_markup=build_vote_keyboard(_vote_counts(votes)))
            except Exception as exc:
                logger.warning("Multi-agent vote display failed error_type=%s", type(exc).__name__)
                await callback_query.answer("Не удалось обновить голосование. Попробуйте ещё раз.", show_alert=True)
                return
            session.votes = votes
        await callback_query.answer("Голос принят")
