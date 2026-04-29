"""Message-flow handlers and background processing for conversations."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import Message
from aiogram.utils.chat_action import ChatActionSender

from src.infrastructure.telegram.message_sender import send_text_in_chunks
from src.slices.conversation_assistant.application.history import (
    drop_processed_pending,
    is_brigadier_trigger,
    is_no_reply_response,
)
from src.slices.conversation_assistant.application.message_flow import (
    clear_processed_pending,
    count_user_direct_replies,
    decide_model_response,
    finalize_assistant_response,
    plan_direct_reply,
    plan_group_message,
    plan_inactivity_response,
    plan_name_trigger,
)
from src.services.prompt_builder import PromptPayload, build_prompt
from src.services.voidai_api import get_llm_response
from src.utils.logging_helpers import notify_console

from .constants import CONSOLE_PREFIX, MAX_HISTORY_MESSAGES
from .history_registry import register_chat
from .settings import (
    get_conversation_settings,
    get_or_create_group,
    get_role_and_goal,
    is_global_redirection_group_chat,
    reset_message_counter,
    update_message_counter_and_time,
)
from .utils import get_bot_display_name

logger = logging.getLogger(__name__)

router = Router()

# In-memory lock to prevent overlapping processing per chat
chat_processing_locks: dict[int, asyncio.Lock] = {}

REDIRECT_REPLY_MESSAGE_TEMPLATE = (
    "Давайте не будем флудить тут, предлагаю переместить наше общение в группу {redirection_group}, "
    "где я буду Вашим покорным слугой сколь душе заблагорассудится :)"
)


async def _send_text_in_chunks(
    bot: Bot,
    chat_id: int,
    text: str,
    *,
    reply_to_message_id: int | None = None,
) -> None:
    """Compatibility wrapper for the infrastructure Telegram sender."""
    await send_text_in_chunks(
        bot,
        chat_id,
        text,
        reply_to_message_id=reply_to_message_id,
    )


def _conversation_task_done(task: asyncio.Task) -> None:
    """Log any unhandled exception from background tasks."""
    try:
        task.result()
    except asyncio.CancelledError:
        logger.debug("Conversation background task cancelled")
    except Exception:
        logger.exception("Background conversation task failed")
        notify_console("Background conversation task failed; check logs.", prefix=CONSOLE_PREFIX)


def _is_brigadier_trigger(text: str | None) -> bool:
    """Return True when the text contains the brigadier keyword as a word."""
    return is_brigadier_trigger(text)


def _is_no_reply_response(text: str) -> bool:
    """Return True when the model explicitly chose not to speak."""
    return is_no_reply_response(text)


def _drop_processed_pending(
    current_pending: list[dict[str, Any]],
    processed_pending: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Remove the pending entries covered by a processed snapshot."""
    return drop_processed_pending(current_pending, processed_pending, MAX_HISTORY_MESSAGES)


async def _request_llm_response(
    bot: Bot,
    chat_id: int,
    prompt: PromptPayload,
    *,
    group_name: str | None = None,
    delay_before_request: float = 0,
) -> str | None:
    """Show typing and request a model response for a prepared prompt."""
    async with ChatActionSender(
        bot=bot,
        chat_id=chat_id,
        action=ChatAction.TYPING,
    ):
        if delay_before_request > 0:
            await asyncio.sleep(delay_before_request)
        return await get_llm_response(
            prompt.system,
            prompt.user,
            group_name=group_name,
        )


def _chat_storage_key(bot: Bot, chat_id: int) -> StorageKey:
    """Build a chat-level storage key so all participants share one context."""
    return StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=chat_id)


async def _get_chat_data(state: FSMContext, bot: Bot, chat_id: int) -> dict[str, Any]:
    """Fetch conversation data stored for the whole chat."""
    data = await state.storage.get_data(_chat_storage_key(bot, chat_id))
    return data or {}


async def _update_chat_data(state: FSMContext, bot: Bot, chat_id: int, **kwargs: Any) -> None:
    """Merge new values into the chat-level conversation data."""
    key = _chat_storage_key(bot, chat_id)
    register_chat(chat_id)
    existing = await state.storage.get_data(key) or {}
    existing.update(kwargs)
    await state.storage.set_data(key, existing)


def _get_author_name(message: Message) -> str:
    """Determine the display name for a message sender with sensible fallbacks."""
    if message.from_user and message.from_user.full_name:
        return message.from_user.full_name
    if message.sender_chat and message.sender_chat.title:
        return message.sender_chat.title
    return "бродяга"


def _get_group_name(message: Message) -> str:
    """Return the group's title or fall back to its chat identifier."""
    chat = message.chat
    if chat and chat.title:
        return chat.title
    full_name = getattr(chat, "full_name", None) if chat else None
    if full_name:
        return full_name
    return str(chat.id if chat else "unknown")


def _get_author_id(message: Message) -> int | None:
    """Return a stable sender identifier for users and sender chats."""
    if message.from_user:
        return message.from_user.id
    if message.sender_chat:
        return message.sender_chat.id
    return None


def _extract_message_text(message: Message) -> str:
    """Extract text payload used for history and prompting."""
    if message.text:
        return message.text
    if message.caption:
        return message.caption
    return ""


def _count_user_direct_replies(history: list[dict[str, Any]], author_id: int | None) -> int:
    """Count prior direct replies to bot from the same author in current history window."""
    return count_user_direct_replies(history, author_id)


async def _handle_brigadier_trigger(
    message: Message,
    state: FSMContext,
    bot: Bot,
    group_id: int,
) -> None:
    """Send an immediate model response using the current group history."""
    try:
        data = await _get_chat_data(state, bot, message.chat.id)
        history = data.get("history") or []
        pending_history = data.get("pending_history") or []
        trigger_plan = plan_name_trigger(
            history=history,
            author_name=_get_author_name(message),
            message_text=_extract_message_text(message),
            author_id=_get_author_id(message),
            message_id=message.message_id,
            max_history_messages=MAX_HISTORY_MESSAGES,
        )
        if trigger_plan.entry is not None:
            await _update_chat_data(state, bot, message.chat.id, history=trigger_plan.history)

        await update_message_counter_and_time(group_id)

        role, goal = await get_role_and_goal(group_id)
        prompt = build_prompt(
            role=role,
            goal=goal,
            history=trigger_plan.relevant_history,
            mode=trigger_plan.prompt_mode,
        )
        bot_display_name = await get_bot_display_name(bot)

        response = await _request_llm_response(
            bot=bot,
            chat_id=message.chat.id,
            prompt=prompt,
            group_name=_get_group_name(message),
            delay_before_request=1,
        )

        response_decision = decide_model_response(
            response,
            mode=trigger_plan.prompt_mode,
            allows_no_reply=prompt.allows_no_reply,
        )

        if response_decision.action == "missing":
            logger.error("LLM returned no response for brigadier trigger chat_id=%s", message.chat.id)
            notify_console("LLM returned no response for brigadier trigger; check logs.", prefix=CONSOLE_PREFIX)
            await reset_message_counter(group_id)
            return

        if response_decision.action == "skip":
            await reset_message_counter(group_id)
            logger.info("LLM chose no reply for brigadier trigger chat_id=%s", message.chat.id)
            return

        if response_decision.used_fallback:
            logger.warning("LLM returned no-reply marker in name-trigger mode chat_id=%s", message.chat.id)
        response_text = response_decision.text or ""

        try:
            await send_text_in_chunks(
                bot,
                message.chat.id,
                response_text,
            )
        except Exception:
            logger.exception("Failed to send AI response for brigadier trigger chat_id=%s", message.chat.id)
            notify_console("Failed to send AI response for brigadier trigger; check logs.", prefix=CONSOLE_PREFIX)
            await reset_message_counter(group_id)
            return

        current_data = await _get_chat_data(state, bot, message.chat.id)
        current_history = current_data.get("history") or []
        current_pending = current_data.get("pending_history") or []
        finalization = finalize_assistant_response(
            current_history=current_history,
            current_pending=current_pending,
            processed_pending=pending_history,
            bot_display_name=bot_display_name,
            response_text=response_text,
            max_history_messages=MAX_HISTORY_MESSAGES,
        )
        await _update_chat_data(
            state,
            bot,
            message.chat.id,
            history=finalization.history,
            pending_history=finalization.pending_history,
        )
        await reset_message_counter(group_id)
        logger.info("Handled brigadier trigger chat_id=%s", message.chat.id)
    except Exception:
        logger.exception("Failed to handle brigadier trigger chat_id=%s", message.chat.id)
        notify_console("Error while handling brigadier trigger; check logs.", prefix=CONSOLE_PREFIX)


async def conversation_processing_task(
    bot: Bot,
    chat_id: int,
    group_id: int,
    state: FSMContext,
    initial_inactivity_timeout: int,
    *,
    group_name: str | None = None,
) -> None:
    """Background job that fires after inactivity and sends model response."""
    try:
        inactivity_timeout = max(initial_inactivity_timeout, 1)
        logger.info("Start inactivity timer chat_id=%s timeout=%s", chat_id, inactivity_timeout)
        await asyncio.sleep(inactivity_timeout)

        async with chat_processing_locks[chat_id]:
            settings = await get_conversation_settings(group_id)
            last_msg_time = settings["last_message_time"]
            current_timeout = max(settings["inactivity_timeout"], 1)

            if not last_msg_time:
                logger.info("No last_message_time recorded, aborting chat_id=%s", chat_id)
                return

            if datetime.now() - last_msg_time < timedelta(seconds=current_timeout):
                logger.info("New activity detected, aborting response chat_id=%s", chat_id)
                return

            data = await _get_chat_data(state, bot, chat_id)
            history = data.get("history") or []
            pending_history = data.get("pending_history") or []
            inactivity_plan = plan_inactivity_response(
                history=history,
                pending_history=pending_history,
                max_history_messages=MAX_HISTORY_MESSAGES,
            )

            if inactivity_plan is None:
                logger.info("No pending history to respond with chat_id=%s", chat_id)
                return

            bot_display_name = await get_bot_display_name(bot)
            role, goal = await get_role_and_goal(group_id)
            prompt = build_prompt(
                role=role,
                goal=goal,
                history=inactivity_plan.relevant_history,
                mode=inactivity_plan.prompt_mode,
            )
            response = await _request_llm_response(
                bot=bot,
                chat_id=chat_id,
                prompt=prompt,
                group_name=group_name,
            )

            response_decision = decide_model_response(
                response,
                mode=inactivity_plan.prompt_mode,
                allows_no_reply=prompt.allows_no_reply,
            )

            if response_decision.action == "missing":
                logger.error("LLM returned no response for inactivity trigger chat_id=%s", chat_id)
                notify_console("LLM returned no response for inactivity trigger; check logs.", prefix=CONSOLE_PREFIX)
                return

            latest_settings = await get_conversation_settings(group_id)
            latest_msg_time = latest_settings["last_message_time"]
            if latest_msg_time and latest_msg_time > last_msg_time:
                logger.info("New activity arrived during LLM response, aborting send chat_id=%s", chat_id)
                return

            if response_decision.action == "skip":
                current_data = await _get_chat_data(state, bot, chat_id)
                current_pending = current_data.get("pending_history") or []
                await _update_chat_data(
                    state,
                    bot,
                    chat_id,
                    pending_history=clear_processed_pending(
                        current_pending=current_pending,
                        processed_pending=inactivity_plan.processed_pending,
                        max_history_messages=MAX_HISTORY_MESSAGES,
                    ),
                )
                logger.info("LLM chose no reply for inactivity trigger chat_id=%s", chat_id)
                await reset_message_counter(group_id)
                return

            if response_decision.used_fallback:
                logger.warning("LLM returned no-reply marker in non-inactivity mode chat_id=%s", chat_id)
            response_text = response_decision.text or ""

            try:
                await send_text_in_chunks(bot, chat_id, response_text)
            except Exception:
                logger.exception("Failed to send AI response chat_id=%s", chat_id)
                notify_console("Failed to send AI response; check logs.", prefix=CONSOLE_PREFIX)
                return

            current_data = await _get_chat_data(state, bot, chat_id)
            current_history = current_data.get("history") or []
            current_pending = current_data.get("pending_history") or []
            finalization = finalize_assistant_response(
                current_history=current_history,
                current_pending=current_pending,
                processed_pending=inactivity_plan.processed_pending,
                bot_display_name=bot_display_name,
                response_text=response_text,
                max_history_messages=MAX_HISTORY_MESSAGES,
            )
            await _update_chat_data(
                state,
                bot,
                chat_id,
                history=finalization.history,
                pending_history=finalization.pending_history,
            )
            logger.info("Sent AI response and cleared pending history chat_id=%s", chat_id)
            await reset_message_counter(group_id)
    except Exception:
        logger.exception("Error in conversation processing task chat_id=%s", chat_id)
        notify_console("Error in conversation processing task; check logs.", prefix=CONSOLE_PREFIX)


@router.message(F.reply_to_message & F.chat.type.in_({"group", "supergroup"}))
async def handle_reply_to_bot(message: Message, state: FSMContext, bot: Bot) -> None:
    """Handle direct replies to the bot with an immediate model response."""
    try:
        if (
            not message.reply_to_message
            or not message.reply_to_message.from_user
            or message.reply_to_message.from_user.id != bot.id
        ):
            return

        group_id = await get_or_create_group(message.chat.id)
        settings = await get_conversation_settings(group_id)

        if not settings["is_active"]:
            return

        data = await _get_chat_data(state, bot, message.chat.id)
        history = data.get("history") or []

        message_text = _extract_message_text(message)
        if not message_text.strip():
            logger.info(
                "Direct reply without text/caption ignored chat_id=%s msg_id=%s",
                message.chat.id,
                message.message_id,
            )
            return

        author_id = _get_author_id(message)
        author_name = _get_author_name(message)
        is_global_redirection_chat = await is_global_redirection_group_chat(message.chat.username)
        direct_plan = plan_direct_reply(
            history=history,
            author_name=author_name,
            message_text=message_text,
            author_id=author_id,
            message_id=message.message_id,
            replies_cap=settings["replies_cap"],
            is_redirection_group_chat=is_global_redirection_chat,
            max_history_messages=MAX_HISTORY_MESSAGES,
        )

        if direct_plan.action == "redirect":
            redirect_message = REDIRECT_REPLY_MESSAGE_TEMPLATE.format(
                redirection_group=settings["redirection_group"]
            )
            await send_text_in_chunks(
                bot,
                message.chat.id,
                redirect_message,
                reply_to_message_id=message.message_id,
            )
            logger.info(
                "Direct reply blocked by replies_cap chat_id=%s author_id=%s previous_direct_replies=%s cap=%s",
                message.chat.id,
                author_id,
                direct_plan.previous_direct_replies,
                settings["replies_cap"],
            )
            return

        await _update_chat_data(
            state,
            bot,
            message.chat.id,
            history=direct_plan.history,
        )

        await update_message_counter_and_time(group_id)

        role, goal = await get_role_and_goal(group_id)
        prompt = build_prompt(
            role=role,
            goal=goal,
            history=direct_plan.history,
            mode=direct_plan.prompt_mode,
            reply_user=direct_plan.reply_user,
        )

        bot_display_name = await get_bot_display_name(bot)

        response = await _request_llm_response(
            bot=bot,
            chat_id=message.chat.id,
            prompt=prompt,
            group_name=_get_group_name(message),
            delay_before_request=1,
        )

        response_decision = decide_model_response(
            response,
            mode=direct_plan.prompt_mode,
            allows_no_reply=prompt.allows_no_reply,
        )

        if response_decision.action == "missing":
            logger.error("LLM returned no response for direct reply chat_id=%s", message.chat.id)
            notify_console("LLM returned no response for direct reply; check logs.", prefix=CONSOLE_PREFIX)
            await reset_message_counter(group_id)
            return

        if response_decision.used_fallback:
            logger.warning("LLM returned no-reply marker in direct mode chat_id=%s", message.chat.id)
        response_text = response_decision.text or ""

        try:
            await send_text_in_chunks(
                bot,
                message.chat.id,
                response_text,
                reply_to_message_id=message.message_id,
            )
        except Exception:
            logger.exception("Failed to send AI response chat_id=%s", message.chat.id)
            notify_console("Failed to send AI response; check logs.", prefix=CONSOLE_PREFIX)
            await reset_message_counter(group_id)
            return
        current_data = await _get_chat_data(state, bot, message.chat.id)
        current_history = current_data.get("history") or []
        finalization = finalize_assistant_response(
            current_history=current_history,
            bot_display_name=bot_display_name,
            response_text=response_text,
            max_history_messages=MAX_HISTORY_MESSAGES,
        )
        await _update_chat_data(
            state,
            bot,
            message.chat.id,
            history=finalization.history,
        )
        await reset_message_counter(group_id)
    except Exception:
        logger.exception("Failed to handle direct reply chat_id=%s", message.chat.id)
        notify_console("Error while handling direct reply; check logs.", prefix=CONSOLE_PREFIX)


@router.message(F.text & F.chat.type.in_({"group", "supergroup"}))
async def handle_group_messages(message: Message, state: FSMContext, bot: Bot) -> None:
    """Collect group messages and trigger AI responses when conditions are met."""
    try:
        group_id = await get_or_create_group(message.chat.id)
        settings = await get_conversation_settings(group_id)
        is_active = settings["is_active"]
        msg_count = settings["message_count"]
        message_period = max(settings["message_period"], 1)
        author_id = _get_author_id(message)
        logger.info(
            "Group message received chat_id=%s user_id=%s msg_id=%s is_active=%s msg_count=%s period=%s",
            message.chat.id,
            author_id,
            message.message_id,
            is_active,
            msg_count,
            message_period,
        )

        if not is_active:
            logger.info("Conversation mode inactive, ignoring chat_id=%s", message.chat.id)
            return

        if (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.id == bot.id
        ):
            logger.info("Direct reply detected; handled in dedicated handler chat_id=%s", message.chat.id)
            return

        if _is_brigadier_trigger(message.text):
            await _handle_brigadier_trigger(message, state, bot, group_id)
            return

        data = await _get_chat_data(state, bot, message.chat.id)
        history = data.get("history") or []
        pending_history = data.get("pending_history") or []

        message_text = _extract_message_text(message)
        message_plan = plan_group_message(
            history=history,
            pending_history=pending_history,
            author_name=_get_author_name(message),
            message_text=message_text,
            author_id=author_id,
            message_id=message.message_id,
            max_history_messages=MAX_HISTORY_MESSAGES,
        )
        if message_plan.action == "ignore_empty":
            logger.info(
                "Group message without text/caption ignored chat_id=%s msg_id=%s",
                message.chat.id,
                message.message_id,
            )
            return

        await _update_chat_data(
            state,
            bot,
            message.chat.id,
            history=message_plan.history,
            pending_history=message_plan.pending_history,
        )
        logger.info(
            "Appended message to history chat_id=%s user_id=%s history_len=%s",
            message.chat.id,
            author_id,
            len(message_plan.history),
        )

        await update_message_counter_and_time(group_id)

        if msg_count + 1 < message_period:
            logger.info(
                "Still in pause window chat_id=%s msg_count=%s threshold=%s",
                message.chat.id,
                msg_count + 1,
                message_period,
            )
            return

        if message.chat.id not in chat_processing_locks:
            chat_processing_locks[message.chat.id] = asyncio.Lock()
            logger.info("Created lock for chat_id=%s", message.chat.id)

        inactivity_timeout = max(settings["inactivity_timeout"], 1)
        task = asyncio.create_task(
            conversation_processing_task(
                bot,
                message.chat.id,
                group_id,
                state,
                inactivity_timeout,
                group_name=_get_group_name(message),
            )
        )
        task.add_done_callback(_conversation_task_done)
    except Exception:
        logger.exception(
            "Failed to handle incoming group message chat_id=%s msg_id=%s",
            message.chat.id,
            message.message_id,
        )
        notify_console("Error while handling group message; check logs.", prefix=CONSOLE_PREFIX)
