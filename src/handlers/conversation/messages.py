"""Message-flow handlers and background processing for conversations."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, MessageReactionUpdated
from aiogram.utils.chat_action import ChatActionSender

from src.infrastructure.telegram.actors import reputation_reaction_actor_user_id
from src.handlers import multi_agent, source_work
from src.infrastructure.telegram.message_sender import send_text_in_chunks
from src.handlers.anti_spam.integration import (
    attach_message_observation_metadata,
    process_reaction_reputation_signal,
    process_reputation_signal,
    reaction_update_adds_reputation_reaction,
    recent_observations_from_history,
    record_group_member_message,
    review_message_for_spam,
)
from src.slices.admin_control.application.admin_policy import sender_chat_has_admin_rights
from src.slices.anti_spam.application.policy_decisions import SpamReviewThresholds
from src.slices.conversation_assistant.application.history import (
    drop_processed_pending,
    is_brigadier_trigger,
    is_no_reply_response,
)
from src.slices.conversation_assistant.application.message_flow import (
    clear_processed_pending,
    decide_model_response,
    finalize_assistant_response,
    plan_direct_reply,
    plan_group_message,
    plan_inactivity_response,
    plan_name_trigger,
)
from src.services.prompt_builder import PromptPayload, build_prompt
from src.services.openai_api import get_llm_response
from src.utils.logging_helpers import notify_console

from .chat_state import (
    chat_storage_key as _chat_storage_key,
    get_chat_data as _get_chat_data,
    update_chat_data as _update_chat_data,
)
from .constants import (
    CONSOLE_PREFIX,
    DEFAULT_SPAM_AUTO_BAN_THRESHOLD,
    DEFAULT_SPAM_VOTE_THRESHOLD,
    MAX_HISTORY_MESSAGES,
)
from .message_context import (
    extract_message_text as _extract_message_text,
    find_message_author_id as _find_message_author_id,
    get_author_id as _get_author_id,
    get_author_name as _get_author_name,
    get_group_name as _get_group_name,
    reaction_debug_payload as _reaction_debug_payload,
    reputation_confirmation_text as _reputation_confirmation_text,
    reputation_target_label,
)
from .settings import (
    get_conversation_settings,
    get_or_create_group,
    get_role_and_goal,
    is_client_group_allowed,
    record_assistant_call,
    remember_telegram_user,
    reset_message_counter,
    update_message_counter_and_time,
)
from .utils import get_bot_display_name, try_is_user_admin

logger = logging.getLogger(__name__)

router = Router()

# In-memory lock to prevent overlapping processing per chat
chat_processing_locks: dict[int, asyncio.Lock] = {}

REDIRECT_REPLY_MESSAGE_TEMPLATE = (
    "Давайте не будем флудить тут, предлагаю переместить наше общение в группу {redirection_group}, "
    "где я буду Вашим покорным слугой сколь душе заблагорассудится :)"
)
CAP_NO_REDIRECT_REPLY_MESSAGE = "об этом можем поговорить завтра"
VISUAL_MEDIA_DIRECT_REPLY = (
    "Если хочешь, чтобы я распознавал твои изображения, "
    "можно задонатить на эту привелегию. За вопросами к @ustoelectro"
)


def _spam_review_thresholds_from_settings(settings: dict[str, Any]) -> SpamReviewThresholds:
    return SpamReviewThresholds(
        vote_threshold=settings.get("spam_vote_threshold", DEFAULT_SPAM_VOTE_THRESHOLD),
        auto_ban_threshold=settings.get(
            "spam_auto_ban_threshold",
            DEFAULT_SPAM_AUTO_BAN_THRESHOLD,
        ),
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


def _has_attached_visual_media(message: Message) -> bool:
    for attr in ("photo", "video", "animation", "sticker", "video_note"):
        if getattr(message, attr, None):
            return True
    document = getattr(message, "document", None)
    mime_type = getattr(document, "mime_type", None)
    return isinstance(mime_type, str) and (
        mime_type.startswith("image/") or mime_type.startswith("video/")
    )


async def _reply_attached_visual_media_direct_reply(bot: Bot, message: Message) -> None:
    await send_text_in_chunks(
        bot,
        message.chat.id,
        VISUAL_MEDIA_DIRECT_REPLY,
        reply_to_message_id=message.message_id,
    )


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


async def _send_reputation_confirmation(
    bot: Bot,
    chat_id: int,
    result: Any,
    *,
    reply_to_message_id: int | None = None,
    target_user: Any = None,
) -> bool:
    """Send a short visible confirmation for successful reputation increments."""
    event = getattr(result, "event", None)
    if getattr(event, "outcome", None) not in {"karma_incremented", "karma_decremented"}:
        return False
    target_id = getattr(event, "target_user_id", None)
    if target_user is None and isinstance(target_id, int):
        try:
            member = await bot.get_chat_member(chat_id, target_id)
            target_user = member.user
        except Exception:
            logger.debug("Unable to resolve karma target username chat_id=%s user_id=%s", chat_id, target_id)
    label = reputation_target_label(target_user, user_id=target_id,
        display_name=getattr(getattr(result, "reputation", None), "display_name", None))
    text = _reputation_confirmation_text(result, label)
    if text is None:
        return False
    await send_text_in_chunks(
        bot,
        chat_id,
        text,
        reply_to_message_id=reply_to_message_id,
    )
    return True


async def _is_user_admin_for_anti_spam(bot: Bot, chat_id: int, user_id: int | None) -> bool:
    """Return fail-safe admin status for anti-spam moderation decisions."""
    if user_id is None:
        return False
    result = await try_is_user_admin(bot, chat_id, user_id)
    if result is None:
        logger.warning(
            "Skipping anti-spam punishment because admin lookup failed chat_id=%s user_id=%s",
            chat_id,
            user_id,
        )
        return True
    return result


async def _confirmed_karma_admin(message: Message, bot: Bot) -> bool:
    """Grant influence privileges only after a successful Telegram admin lookup."""
    from src.slices.participant_reputation.domain.reputation_policy import is_thank_you_text
    user_id = getattr(getattr(message, "from_user", None), "id", None)
    if user_id is None or getattr(message, "reply_to_message", None) is None:
        return False
    if not is_thank_you_text(_extract_message_text(message)):
        return False
    return await try_is_user_admin(bot, message.chat.id, user_id) is True


def _assistant_call_cap_reply(redirection_group: str | None) -> str:
    """Build visible reply for assistant-call cap suppression."""
    if redirection_group:
        return REDIRECT_REPLY_MESSAGE_TEMPLATE.format(redirection_group=redirection_group)
    return CAP_NO_REDIRECT_REPLY_MESSAGE


async def _allow_or_reply_to_assistant_call_cap(
    *,
    bot: Bot,
    message: Message,
    group_id: int,
    author_id: int | None,
    replies_cap: int,
    call_type: str,
    redirection_group: str | None,
    observed_at: datetime,
) -> bool:
    """Record a counted assistant call and send a cap reply when blocked."""
    if author_id is None or sender_chat_has_admin_rights(
        chat_id=message.chat.id,
        sender_chat_id=getattr(getattr(message, "sender_chat", None), "id", None),
    ):
        return True

    limit_result = await record_assistant_call(
        group_id,
        author_id,
        max_calls=replies_cap,
        call_type=call_type,
        now=observed_at,
    )
    if limit_result["allowed"]:
        return True

    await send_text_in_chunks(
        bot,
        message.chat.id,
        _assistant_call_cap_reply(redirection_group),
        reply_to_message_id=message.message_id,
    )
    logger.info(
        "Assistant call blocked by replies_cap chat_id=%s author_id=%s count=%s cap=%s lockout_until=%s",
        message.chat.id,
        author_id,
        limit_result.get("assistant_call_count"),
        replies_cap,
        limit_result.get("lockout_until"),
    )
    return False


async def _multi_agent_group_is_active(chat_id: int, group_id: int) -> bool:
    if not await is_client_group_allowed(chat_id):
        return False
    return bool((await get_conversation_settings(group_id))["is_active"])


async def _handle_brigadier_trigger(
    message: Message,
    state: FSMContext,
    bot: Bot,
    group_id: int,
    settings: dict[str, Any],
    observed_at: datetime,
) -> None:
    """Send an immediate model response using the current group history."""
    try:
        if not await _allow_or_reply_to_assistant_call_cap(
            bot=bot,
            message=message,
            group_id=group_id,
            author_id=_get_author_id(message),
            replies_cap=settings["replies_cap"],
            call_type="name_trigger",
            redirection_group=settings["redirection_group"],
            observed_at=observed_at,
        ):
            return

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
            attach_message_observation_metadata(
                trigger_plan.history,
                message_id=message.message_id,
                raw_text=_extract_message_text(message),
                observed_at=observed_at,
            )
            await _update_chat_data(state, bot, message.chat.id, history=trigger_plan.history)

        await update_message_counter_and_time(group_id)

        if await source_work.maybe_handle_source_work(message, bot, _extract_message_text(message)):
            return

        role, goal = await get_role_and_goal(group_id)
        prompt = build_prompt(
            role=role,
            goal=goal,
            history=trigger_plan.relevant_history,
            mode=trigger_plan.prompt_mode,
        )
        bot_display_name = await get_bot_display_name(bot)

        comparison = None
        if multi_agent.is_multi_agent_enabled(settings):
            if not await _multi_agent_group_is_active(message.chat.id, group_id):
                await reset_message_counter(group_id)
                return
            comparison = await multi_agent.build_multi_agent_response_with_typing(
                bot=bot,
                chat_id=message.chat.id,
                system_prompt=prompt.system,
                content=prompt.user,
                current_message=multi_agent.build_current_focus(trigger_plan.relevant_history),
                mode=trigger_plan.prompt_mode,
                allows_no_reply=prompt.allows_no_reply,
                group_name=_get_group_name(message),
            )
            response = comparison.text or None
        else:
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
            if comparison is not None:
                if not await _multi_agent_group_is_active(message.chat.id, group_id):
                    await reset_message_counter(group_id)
                    return
                await multi_agent.send_multi_agent_response(bot, message.chat.id, comparison)
            else:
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
        logger.info(
            'Handled brigadier trigger group="%s" from="%s" to="assistant" chat_id=%s',
            _get_group_name(message),
            _get_author_name(message),
            message.chat.id,
        )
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
            request_settings = await get_conversation_settings(group_id)
            if not request_settings["is_active"] or not await is_client_group_allowed(chat_id):
                logger.info("Conversation disabled or group access revoked, aborting request chat_id=%s", chat_id)
                return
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
            if not latest_settings["is_active"] or not await is_client_group_allowed(chat_id):
                logger.info("Conversation disabled or group access revoked, aborting send chat_id=%s", chat_id)
                return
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
        if not await is_client_group_allowed(message.chat.id):
            logger.info(
                "Ignoring direct reply in non-allowed client group chat_id=%s",
                message.chat.id,
            )
            return
        if (
            not message.reply_to_message
            or not message.reply_to_message.from_user
            or message.reply_to_message.from_user.id != bot.id
        ):
            await handle_group_messages(message, state, bot)
            return

        group_id = await get_or_create_group(message.chat.id)
        settings = await get_conversation_settings(group_id)

        if not settings["is_active"]:
            return

        if _has_attached_visual_media(message):
            await _reply_attached_visual_media_direct_reply(bot, message)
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

        observed_at = datetime.now(timezone.utc)
        author_id = _get_author_id(message)
        author_name = _get_author_name(message)
        recent_messages = recent_observations_from_history(history, now=observed_at)
        is_admin = False
        if message.from_user is not None:
            is_admin = await _is_user_admin_for_anti_spam(bot, message.chat.id, author_id)
        await record_group_member_message(
            message,
            is_admin=is_admin,
            observed_at=observed_at,
        )
        direct_reputation_result = await process_reputation_signal(
            message,
            conversation_mode_active=settings["is_active"],
            actor_is_admin=await _confirmed_karma_admin(message, bot),
            now=observed_at,
        )
        await _send_reputation_confirmation(
            bot, message.chat.id, direct_reputation_result,
            reply_to_message_id=message.message_id,
            target_user=getattr(getattr(message, "reply_to_message", None), "from_user", None),
        )
        spam_result = await review_message_for_spam(
            message,
            bot,
            conversation_mode_active=settings["is_active"],
            recent_messages=recent_messages,
            is_admin=is_admin,
            auto_ban_report_enabled=settings["auto_ban_report_enabled"],
            moderation_censure_enabled=settings.get("moderation_censure_enabled", True),
            moderation_rules_message_url=settings.get("moderation_rules_message_url"),
            spam_review_thresholds=_spam_review_thresholds_from_settings(settings),
            now=observed_at,
        )
        if spam_result.stopped_message_flow:
            logger.info(
                "Anti-spam stopped direct reply flow chat_id=%s msg_id=%s",
                message.chat.id,
                message.message_id,
            )
            return

        if not await _allow_or_reply_to_assistant_call_cap(
            bot=bot,
            message=message,
            group_id=group_id,
            author_id=author_id,
            replies_cap=settings["replies_cap"],
            call_type="direct_reply_to_bot",
            redirection_group=settings["redirection_group"],
            observed_at=observed_at,
        ):
            return

        direct_plan = plan_direct_reply(
            history=history,
            author_name=author_name,
            message_text=message_text,
            author_id=author_id,
            message_id=message.message_id,
            max_history_messages=MAX_HISTORY_MESSAGES,
        )

        attach_message_observation_metadata(
            direct_plan.history,
            message_id=message.message_id,
            raw_text=message_text,
            observed_at=observed_at,
        )
        await _update_chat_data(
            state,
            bot,
            message.chat.id,
            history=direct_plan.history,
        )

        await update_message_counter_and_time(group_id)

        if await source_work.maybe_handle_source_work(message, bot, _extract_message_text(message)):
            return

        role, goal = await get_role_and_goal(group_id)
        prompt = build_prompt(
            role=role,
            goal=goal,
            history=direct_plan.history,
            mode=direct_plan.prompt_mode,
            reply_user=direct_plan.reply_user,
        )

        bot_display_name = await get_bot_display_name(bot)

        comparison = None
        if multi_agent.is_multi_agent_enabled(settings):
            if not await _multi_agent_group_is_active(message.chat.id, group_id):
                await reset_message_counter(group_id)
                return
            comparison = await multi_agent.build_multi_agent_response_with_typing(
                bot=bot,
                chat_id=message.chat.id,
                system_prompt=prompt.system,
                content=prompt.user,
                current_message=multi_agent.build_current_focus(direct_plan.history),
                mode=direct_plan.prompt_mode,
                allows_no_reply=prompt.allows_no_reply,
                group_name=_get_group_name(message),
            )
            response = comparison.text or None
        else:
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
            if comparison is not None:
                if not await _multi_agent_group_is_active(message.chat.id, group_id):
                    await reset_message_counter(group_id)
                    return
                await multi_agent.send_multi_agent_response(
                    bot, message.chat.id, comparison,
                    reply_to_message_id=message.message_id,
                )
            else:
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
        logger.info(
            'Handled direct reply group="%s" from="%s" to="assistant" chat_id=%s',
            _get_group_name(message),
            author_name,
            message.chat.id,
        )
    except Exception:
        logger.exception("Failed to handle direct reply chat_id=%s", message.chat.id)
        notify_console("Error while handling direct reply; check logs.", prefix=CONSOLE_PREFIX)


@router.message_reaction(F.chat.type.in_({"group", "supergroup"}))
async def handle_group_message_reaction(
    reaction_update: MessageReactionUpdated,
    bot: Bot,
    state: FSMContext | None = None,
) -> None:
    """Update reputation when a user newly adds a supported reaction to a known message."""
    try:
        if not await is_client_group_allowed(reaction_update.chat.id):
            logger.info(
                "Ignoring reaction in non-allowed client group chat_id=%s msg_id=%s",
                reaction_update.chat.id,
                reaction_update.message_id,
            )
            return
        if not reaction_update_adds_reputation_reaction(reaction_update):
            logger.debug(
                "Reputation reaction ignored: no newly-added supported reaction chat_id=%s msg_id=%s old=%s new=%s",
                reaction_update.chat.id,
                reaction_update.message_id,
                _reaction_debug_payload(getattr(reaction_update, "old_reaction", ())),
                _reaction_debug_payload(getattr(reaction_update, "new_reaction", ())),
            )
            return

        actor_user_id = reputation_reaction_actor_user_id(reaction_update)
        if actor_user_id is None:
            logger.info(
                "Skipping reputation reaction without supported actor chat_id=%s msg_id=%s user_id=%s actor_chat_id=%s",
                reaction_update.chat.id,
                reaction_update.message_id,
                getattr(getattr(reaction_update, "user", None), "id", None),
                getattr(getattr(reaction_update, "actor_chat", None), "id", None),
            )
            return

        group_id = await get_or_create_group(reaction_update.chat.id)
        settings = await get_conversation_settings(group_id)
        if not settings["is_active"]:
            logger.info(
                "Conversation mode inactive, ignoring reaction chat_id=%s msg_id=%s",
                reaction_update.chat.id,
                reaction_update.message_id,
            )
            return

        if state is None:
            logger.info(
                "Skipping reputation reaction without FSM state chat_id=%s msg_id=%s actor_user_id=%s",
                reaction_update.chat.id,
                reaction_update.message_id,
                actor_user_id,
            )
            return

        data = await _get_chat_data(state, bot, reaction_update.chat.id)
        history = data.get("history") or []
        pending_history = data.get("pending_history") or []
        target_author_id = _find_message_author_id(
            history,
            pending_history,
            reaction_update.message_id,
        )
        if target_author_id is None:
            logger.info(
                "Skipping reputation reaction because target author is unknown chat_id=%s msg_id=%s actor_user_id=%s",
                reaction_update.chat.id,
                reaction_update.message_id,
                actor_user_id,
            )
            logger.debug(
                "Reputation reaction history lookup failed chat_id=%s msg_id=%s history_len=%s pending_len=%s",
                reaction_update.chat.id,
                reaction_update.message_id,
                len(history),
                len(pending_history),
            )
            return

        logger.debug(
            "Reputation reaction candidate chat_id=%s msg_id=%s actor_user_id=%s target_user_id=%s old=%s new=%s",
            reaction_update.chat.id,
            reaction_update.message_id,
            actor_user_id,
            target_author_id,
            _reaction_debug_payload(getattr(reaction_update, "old_reaction", ())),
            _reaction_debug_payload(getattr(reaction_update, "new_reaction", ())),
        )
        actor_chat = getattr(reaction_update, "actor_chat", None)
        actor_is_group_actor = getattr(actor_chat, "id", None) == reaction_update.chat.id
        actor_is_admin = actor_is_group_actor
        if not actor_is_group_actor:
            actor_is_admin = bool(
                await try_is_user_admin(bot, reaction_update.chat.id, actor_user_id)
            )
        result = await process_reaction_reputation_signal(
            reaction_update,
            target_author_user_id=target_author_id,
            conversation_mode_active=settings["is_active"],
            actor_is_admin=actor_is_admin,
            actor_is_group_actor=actor_is_group_actor,
        )
        if result.processed and result.event is not None:
            logger.info(
                "Processed reputation reaction chat_id=%s msg_id=%s actor_user_id=%s target_user_id=%s outcome=%s",
                reaction_update.chat.id,
                reaction_update.message_id,
                actor_user_id,
                target_author_id,
                result.event.outcome,
            )
            await _send_reputation_confirmation(
                bot,
                reaction_update.chat.id,
                result,
                reply_to_message_id=reaction_update.message_id,
            )
    except Exception:
        logger.exception(
            "Failed to handle message reaction chat_id=%s msg_id=%s",
            reaction_update.chat.id,
            reaction_update.message_id,
        )
        notify_console("Error while handling message reaction; check logs.", prefix=CONSOLE_PREFIX)


@router.message(F.text & F.chat.type.in_({"group", "supergroup"}))
async def handle_group_messages(message: Message, state: FSMContext, bot: Bot) -> None:
    """Collect group messages and trigger AI responses when conditions are met."""
    try:
        if not await is_client_group_allowed(message.chat.id):
            logger.info(
                "Ignoring group message in non-allowed client group chat_id=%s",
                message.chat.id,
            )
            return
        group_id = await get_or_create_group(message.chat.id)
        settings = await get_conversation_settings(group_id)
        is_active = settings["is_active"]
        msg_count = settings["message_count"]
        message_period = max(settings["message_period"], 1)
        author_id = _get_author_id(message)
        await remember_telegram_user(getattr(message, "from_user", None))
        logger.info(
            'Group message received group="%s" from="%s" chat_id=%s user_id=%s msg_id=%s is_active=%s msg_count=%s period=%s',
            _get_group_name(message),
            _get_author_name(message),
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

        if _has_attached_visual_media(message):
            logger.info(
                "Ignoring visual media group message chat_id=%s msg_id=%s",
                message.chat.id,
                message.message_id,
            )
            return

        observed_at = datetime.now(timezone.utc)
        data = await _get_chat_data(state, bot, message.chat.id)
        history = data.get("history") or []
        recent_messages = recent_observations_from_history(history, now=observed_at)
        is_admin = False
        if author_id is not None and message.from_user is not None:
            is_admin = await _is_user_admin_for_anti_spam(bot, message.chat.id, author_id)
        await record_group_member_message(
            message,
            is_admin=is_admin,
            observed_at=observed_at,
        )
        logger.debug(
            "Reputation reply candidate chat_id=%s msg_id=%s user_id=%s reply_msg_id=%s reply_user_id=%s reply_sender_chat_id=%s text_len=%s",
            message.chat.id,
            message.message_id,
            getattr(getattr(message, "from_user", None), "id", None),
            getattr(getattr(message, "reply_to_message", None), "message_id", None),
            getattr(
                getattr(getattr(message, "reply_to_message", None), "from_user", None),
                "id",
                None,
            ),
            getattr(
                getattr(getattr(message, "reply_to_message", None), "sender_chat", None),
                "id",
                None,
            ),
            len(_extract_message_text(message)),
        )
        reputation_result = await process_reputation_signal(
            message,
            conversation_mode_active=is_active,
            actor_is_admin=await _confirmed_karma_admin(message, bot),
            now=observed_at,
        )
        logger.debug(
            "Reputation reply result chat_id=%s msg_id=%s processed=%s outcome=%s karma=%s",
            message.chat.id,
            message.message_id,
            reputation_result.processed,
            getattr(getattr(reputation_result, "event", None), "outcome", None),
            getattr(getattr(reputation_result, "reputation", None), "karma", None),
        )
        if reputation_result.processed:
            await _send_reputation_confirmation(
                bot,
                message.chat.id,
                reputation_result,
                reply_to_message_id=message.message_id,
                target_user=getattr(getattr(message, "reply_to_message", None), "from_user", None),
            )
            logger.info(
                "Reputation signal handled chat_id=%s msg_id=%s",
                message.chat.id,
                message.message_id,
            )
            return
        spam_result = await review_message_for_spam(
            message,
            bot,
            conversation_mode_active=is_active,
            recent_messages=recent_messages,
            is_admin=is_admin,
            auto_ban_report_enabled=settings["auto_ban_report_enabled"],
            moderation_censure_enabled=settings.get("moderation_censure_enabled", True),
            moderation_rules_message_url=settings.get("moderation_rules_message_url"),
            spam_review_thresholds=_spam_review_thresholds_from_settings(settings),
            now=observed_at,
        )
        logger.debug(
            "Anti-spam review result chat_id=%s msg_id=%s stopped=%s verdict=%s gate=%s checked=%s signals=%s",
            message.chat.id,
            message.message_id,
            spam_result.stopped_message_flow,
            getattr(getattr(spam_result, "review", None), "verdict", None),
            getattr(getattr(getattr(spam_result, "review", None), "eligibility", None), "karma_gate", None),
            getattr(getattr(getattr(spam_result, "review", None), "eligibility", None), "checked", None),
            getattr(getattr(getattr(spam_result, "review", None), "eligibility", None), "high_risk_signals", None),
        )
        if spam_result.stopped_message_flow:
            logger.info(
                "Anti-spam stopped conversation flow chat_id=%s msg_id=%s",
                message.chat.id,
                message.message_id,
            )
            return

        if _is_brigadier_trigger(message.text):
            await _handle_brigadier_trigger(message, state, bot, group_id, settings, observed_at)
            return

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

        attach_message_observation_metadata(
            message_plan.history,
            message_id=message.message_id,
            raw_text=message_text,
            observed_at=observed_at,
        )
        attach_message_observation_metadata(
            message_plan.pending_history,
            message_id=message.message_id,
            raw_text=message_text,
            observed_at=observed_at,
        )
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

        if await source_work.maybe_handle_source_work(
            message,
            bot,
            message_text,
            follow_up=True,
            admit=partial(
                _allow_or_reply_to_assistant_call_cap,
                bot=bot,
                message=message,
                group_id=group_id,
                author_id=author_id,
                replies_cap=settings["replies_cap"],
                call_type="source_follow_up",
                redirection_group=settings["redirection_group"],
                observed_at=observed_at,
            ),
        ):
            return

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
