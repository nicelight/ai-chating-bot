"""Command handlers for managing conversation behaviour."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import ceil
from urllib.parse import urlparse

from aiogram import Bot, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import Message, User
from src.config import BOT_OWNER_USER_IDS
from src.infrastructure.deepseek_api import is_configured as is_deepseek_configured
from src.handlers.anti_spam.integration import (
    process_manual_karma_adjustment_signal,
    start_manual_report_vote_session,
)
from src.contracts.telegram import parse_public_group_username, parse_telegram_user_username
from src.infrastructure.telegram.actors import is_group_anonymous_bot_user
from src.infrastructure.telegram.message_sender import answer_command
from src.infrastructure.telegram.moderation import mute_chat_member_until
from src.slices.admin_control.application.admin_policy import (
    can_mutate_group_configuration,
    status_has_admin_rights,
)
from src.slices.participant_reputation.domain.reputation_policy import OTHER_KARMA_VIEW_THRESHOLD
from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
    GroupMemberStateRepository,
)
from src.slices.daily_quiz.infrastructure.quiz_repository import DailyQuizRepository
from src.slices.daily_quiz.application.jobs import send_daily_quiz_now

from .constants import (
    ADMIN_ONLY_MESSAGE,
    DEFAULT_SPAM_AUTO_BAN_THRESHOLD,
    DEFAULT_SPAM_VOTE_THRESHOLD,
    MAX_INACTIVITY_TIMEOUT,
    MAX_MESSAGE_PERIOD,
    MAX_REPLIES_CAP,
    MAX_SPAM_THRESHOLD_PERCENT,
    MIN_INACTIVITY_TIMEOUT,
    MIN_MESSAGE_PERIOD,
    MIN_REPLIES_CAP,
    MIN_SPAM_THRESHOLD_PERCENT,
)
from .message_context import reputation_target_label
from .settings import (
    add_allowed_client_group,
    get_conversation_settings,
    get_or_create_group,
    get_role_and_goal,
    is_client_group_allowed,
    resolve_telegram_user_id_by_username,
    reset_message_counter,
    set_auto_ban_report_enabled,
    set_conversation_status,
    set_goal,
    set_inactivity_timeout,
    set_message_period,
    set_moderation_censure_enabled,
    set_multi_agent_enabled,
    set_moderation_rules_message_url,
    set_redirection_group,
    set_replies_cap,
    set_role,
    set_spam_auto_ban_threshold,
    set_spam_vote_threshold,
)
from .utils import is_group_command_admin, is_user_admin, try_is_user_admin

router = Router()

ABOUT_TEXT = (
    "Описание и все исходники моего кода можно заюзать отсюда "
    "https://github.com/nicelight/ai-chating-bot по лицензии MIT."
)
CLIENT_GROUP_NOT_ALLOWED_MESSAGE = "Эта группа не разрешена владельцем бота."
OWNER_ONLY_MESSAGE = "Эта команда доступна только владельцу бота."


def _ensure_group_chat(message: Message) -> bool:
    """Return True when the command originates from a supported chat type."""
    return message.chat.type in {"group", "supergroup"}


async def _ensure_admin(message: Message, bot: Bot) -> bool:
    """Return True when the sender is an admin in the chat."""
    sender_chat_id = message.sender_chat.id if message.sender_chat else None
    user_id = message.from_user.id if message.from_user else None
    if can_mutate_group_configuration(
        chat_id=message.chat.id,
        sender_chat_id=sender_chat_id,
        user_id=user_id,
        user_member_status=None,
    ):
        # Commands sent on behalf of the same group/supergroup come from admins.
        return True
    if user_id is None:
        return False
    return await is_user_admin(bot, message.chat.id, user_id)


async def _ensure_allowed_client_group(message: Message, *, public: bool = True) -> bool:
    if not _ensure_group_chat(message):
        return True
    if await is_client_group_allowed(message.chat.id):
        return True
    await answer_command(message, CLIENT_GROUP_NOT_ALLOWED_MESSAGE, public=public)
    return False


def _is_owner_user(message: Message) -> bool:
    user_id = getattr(getattr(message, "from_user", None), "id", None)
    return isinstance(user_id, int) and user_id in BOT_OWNER_USER_IDS


def _parse_client_group_id(text: str | None) -> int | None:
    parts = (text or "").split()
    if len(parts) != 2:
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None


def _chat_display_name(chat: object | None, fallback_chat_id: int) -> str:
    for attr in ("title", "full_name", "username"):
        value = getattr(chat, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return str(fallback_chat_id)


def _parse_redirection_group(raw_value: str) -> str | None:
    """Extract canonical @groupname from supported input formats."""
    return parse_public_group_username(raw_value)


def _threshold_percent(value: float) -> int:
    return round(value * 100)


def _settings_vote_threshold(settings: dict) -> float:
    return settings.get("spam_vote_threshold", DEFAULT_SPAM_VOTE_THRESHOLD)


def _settings_auto_ban_threshold(settings: dict) -> float:
    return settings.get("spam_auto_ban_threshold", DEFAULT_SPAM_AUTO_BAN_THRESHOLD)


def _parse_threshold_percent(raw_value: str) -> int | None:
    try:
        value = int(raw_value)
    except ValueError:
        return None
    if not (MIN_SPAM_THRESHOLD_PERCENT <= value <= MAX_SPAM_THRESHOLD_PERCENT):
        return None
    return value


def _parse_rules_message_url(raw_value: str) -> str | None:
    normalized = raw_value.strip()
    if not 1 <= len(normalized) <= 512:
        return None
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return normalized


def _parse_on_off_argument(text: str | None) -> str | None:
    parts = (text or "").split()
    if len(parts) == 1:
        return "toggle"
    if len(parts) != 2 or parts[1].lower() not in {"on", "off"}:
        return None
    return parts[1].lower()


def _command_payload(text: str | None) -> str:
    parts = (text or "").split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def _parse_manual_karma_command(text: str | None) -> tuple[int, str | None] | None:
    parts = (text or "").split()
    if len(parts) not in {2, 3}:
        return None
    raw_value = parts[1]
    if len(raw_value) < 2 or raw_value[0] not in {"+", "-"}:
        return None
    digits = raw_value[1:]
    if not digits.isdecimal():
        return None
    value = int(raw_value)
    if value == 0:
        return None
    username = None
    if len(parts) == 3:
        username = parse_telegram_user_username(parts[2])
        if username is None:
            return None
    return value, username


def _parse_mute_duration(text: str | None) -> timedelta | None:
    parts = (text or "").split()
    if len(parts) == 1:
        return timedelta(days=1)
    if len(parts) != 2:
        return None

    raw_value = parts[1]
    if len(raw_value) < 2 or raw_value[-1] not in {"h", "d"}:
        return None

    digits = raw_value[:-1]
    if not digits.isdecimal():
        return None

    value = int(digits)
    if value < 1:
        return None

    if raw_value[-1] == "h":
        return timedelta(hours=value)
    return timedelta(days=value)


def _mute_duration_days(duration: timedelta) -> int:
    return ceil(duration.total_seconds() / 86400)


def _format_mute_duration(duration: timedelta) -> str:
    total_seconds = int(duration.total_seconds())
    if total_seconds % 86400 == 0:
        days = total_seconds // 86400
        return f"{days} {_russian_plural(days, 'день', 'дня', 'дней')}"
    hours = total_seconds // 3600
    return f"{hours} {_russian_plural(hours, 'час', 'часа', 'часов')}"


def _russian_plural(value: int, one: str, few: str, many: str) -> str:
    if value % 10 == 1 and value % 100 != 11:
        return one
    if 2 <= value % 10 <= 4 and not 12 <= value % 100 <= 14:
        return few
    return many


def _telegram_user_display_name(user: object) -> str | None:
    username = getattr(user, "username", None)
    normalized_username = None
    if isinstance(username, str) and username.strip():
        username = username.strip()
        normalized_username = username if username.startswith("@") else f"@{username}"

    full_name = getattr(user, "full_name", None)
    if isinstance(full_name, str) and full_name.strip():
        full_name = full_name.strip()
        return f"{full_name} ({normalized_username})" if normalized_username else full_name

    first_name = getattr(user, "first_name", None)
    last_name = getattr(user, "last_name", None)
    parts = [
        part.strip()
        for part in (first_name, last_name)
        if isinstance(part, str) and part.strip()
    ]
    name = " ".join(parts) if parts else None
    if name:
        return f"{name} ({normalized_username})" if normalized_username else name
    return normalized_username


def _can_initiate_report(message: Message) -> bool:
    actor = message.from_user
    if actor is None:
        return False
    if is_group_anonymous_bot_user(actor):
        return True
    return not bool(getattr(actor, "is_bot", False))


async def _resolve_raiting_display_names(
    bot: Bot,
    chat_id: int,
    user_ids: set[int],
) -> dict[int, str]:
    names: dict[int, str] = {}
    for user_id in user_ids:
        try:
            member = await bot.get_chat_member(chat_id, user_id)
        except Exception:
            continue
        display_name = _telegram_user_display_name(getattr(member, "user", None))
        if display_name:
            names[user_id] = display_name
    return names


def _reputation_display_name(
    reputation: object,
    resolved_names: dict[int, str] | None = None,
) -> str:
    telegram_user_id = getattr(reputation, "telegram_user_id")
    if resolved_names and telegram_user_id in resolved_names:
        return resolved_names[telegram_user_id]
    actor = getattr(reputation, "actor", None)
    display_name = getattr(actor, "display_name", None)
    if isinstance(display_name, str) and display_name.strip():
        return display_name.strip()
    display_name = getattr(reputation, "display_name", None)
    if isinstance(display_name, str) and display_name.strip():
        return display_name.strip()
    return f"Пользователь {telegram_user_id}"


def _format_raiting_response(
    top_reputations: list[object],
    own_reputation: object | None,
    *,
    resolved_names: dict[int, str] | None = None,
    knowledge_crumbs: dict[int, int] | None = None,
    caller_user_id: int | None = None,
) -> str:
    lines = ["Топ кармы:"]
    if top_reputations:
        for index, reputation in enumerate(top_reputations, start=1):
            telegram_user_id = getattr(reputation, "telegram_user_id")
            crumbs = (knowledge_crumbs or {}).get(telegram_user_id, 0) % 10
            lines.append(
                f"{index}. {_reputation_display_name(reputation, resolved_names)} — "
                f"{getattr(reputation, 'karma')} кармы, {crumbs} крупиц знаний"
            )
    else:
        lines.append("Пока пусто.")

    own_karma = getattr(own_reputation, "karma", 0) if own_reputation is not None else 0
    own_user_id = getattr(own_reputation, "telegram_user_id", None) or caller_user_id
    if own_user_id is not None:
        own_crumbs = (knowledge_crumbs or {}).get(own_user_id, 0) % 10
        lines.append("")
        lines.append(f"Ваша карма: {own_karma}. Крупицы знаний: {own_crumbs}.")
    return "\n".join(lines)


@router.message(Command("startconv"))
async def cmd_start_conversation(message: Message, bot: Bot) -> None:
    """Enable conversation mode in a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, True)
    await message.answer("Conversation mode enabled.")


@router.message(Command("stopconv"))
async def cmd_stop_conversation(message: Message, bot: Bot) -> None:
    """Disable conversation mode in a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_conversation_status(group_id, False)
    await message.answer("Conversation mode disabled.")


@router.message(Command("role"))
async def cmd_set_role(message: Message, bot: Bot) -> None:
    """Configure the bot's persona for a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    role_text = parts[1].strip() if len(parts) > 1 else ""
    if not role_text:
        await message.answer("Provide a role after the command. Example: `/role You are a cheerful moderator`.")
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_role(group_id, role_text)
    await message.answer(f"Role updated: {role_text}")


@router.message(Command("goal"))
async def cmd_set_goal(message: Message, bot: Bot) -> None:
    """Configure the conversation goal for a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    goal_text = parts[1].strip() if len(parts) > 1 else ""
    if not goal_text:
        await message.answer("Provide a goal after the command. Example: `/goal Facilitate brainstorming`.")
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_goal(group_id, goal_text)
    await message.answer("Goal updated.")


@router.message(Command("periodmsg"))
async def cmd_set_message_period(message: Message, bot: Bot) -> None:
    """Configure how often the bot may answer based on message count."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        await message.answer("Provide the number of messages. Example: `/periodmsg 5`.")
        return

    try:
        value = int(raw_value)
    except ValueError:
        await message.answer("A whole number is required. Example: `/periodmsg 5`.")
        return

    if not (MIN_MESSAGE_PERIOD <= value <= MAX_MESSAGE_PERIOD):
        await message.answer(
            f"Allowed values range from {MIN_MESSAGE_PERIOD} to {MAX_MESSAGE_PERIOD} messages."
        )
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_message_period(group_id, value)
    await reset_message_counter(group_id)
    await message.answer(f"The bot will respond after {value} messages.")


@router.message(Command("stillsec"))
async def cmd_set_inactivity_timeout(message: Message, bot: Bot) -> None:
    """Configure inactivity timeout before the bot initiates a response."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        await message.answer("Provide the timeout in seconds. Example: `/stillsec 60`.")
        return

    try:
        value = int(raw_value)
    except ValueError:
        await message.answer("A whole number is required. Example: `/stillsec 60`.")
        return

    if not (MIN_INACTIVITY_TIMEOUT <= value <= MAX_INACTIVITY_TIMEOUT):
        await message.answer(
            f"Allowed values range from {MIN_INACTIVITY_TIMEOUT} to {MAX_INACTIVITY_TIMEOUT} seconds."
        )
        return

    group_id = await get_or_create_group(message.chat.id)
    await set_inactivity_timeout(group_id, value)
    await message.answer(f"Inactivity timeout updated: {value} seconds.")


@router.message(Command("statusconv"))
async def cmd_status_conversation(message: Message, bot: Bot) -> None:
    """Show current conversation configuration for a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    is_admin = await is_group_command_admin(message, bot)
    if not await _ensure_allowed_client_group(message, public=is_admin):
        return

    group_id = await get_or_create_group(message.chat.id)
    settings = await get_conversation_settings(group_id)
    role_text, goal_text = await get_role_and_goal(group_id)

    active_text = "active" if settings["is_active"] else "inactive"
    role_display = role_text.strip() if role_text and role_text.strip() else "not set"
    goal_display = goal_text.strip() if goal_text and goal_text.strip() else "not set"
    redirection_group_display = settings["redirection_group"] or "not configured"
    ban_report_display = "on" if settings["auto_ban_report_enabled"] else "off"
    multi_agent_display = "on" if settings.get("multi_agent_enabled", False) else "off"
    if multi_agent_display == "on" and not is_deepseek_configured():
        multi_agent_display += " (DeepSeek не настроен; используется обычный ответ)"
    censure_display = "on" if settings.get("moderation_censure_enabled", True) else "off"
    quiz_repository = DailyQuizRepository()
    (
        quiz_enabled,
        quiz_thematic,
        quiz_vote_time_minutes,
    ) = await quiz_repository.get_group_quiz_settings(
        message.chat.id
    )
    quiz_pin_enabled = await quiz_repository.get_group_quiz_pin_enabled(
        message.chat.id
    )
    quiz_display = "on" if quiz_enabled else "off"
    quiz_pin_display = "on" if quiz_pin_enabled else "off"
    quiz_thematic_display = quiz_thematic or "not configured"
    rules_url_display = settings.get("moderation_rules_message_url") or "not configured"
    vote_threshold_display = _threshold_percent(_settings_vote_threshold(settings))
    auto_ban_threshold_display = _threshold_percent(_settings_auto_ban_threshold(settings))

    await answer_command(
        message,
        (
            f"Bot is {active_text}.\n"
            f"Responds after: {settings['message_period']} messages.\n"
            f"Inactivity timeout: {settings['inactivity_timeout']} seconds.\n"
            f"Replies cap: {settings['replies_cap']} assistant calls per user.\n"
            f"Redirection group: {redirection_group_display}\n"
            f"Ban report: {ban_report_display}\n"
            f"Censure: {censure_display}\n"
            f"Multi-agent: {multi_agent_display}\n"
            f"Victorina: {quiz_display}\n"
            f"Victorina thematic: {quiz_thematic_display}\n"
            f"Victorina vote time: {quiz_vote_time_minutes} minutes\n"
            f"Victorina pin: {quiz_pin_display}\n"
            f"Rules URL: {rules_url_display}\n"
            f"Vote for ban level: {vote_threshold_display}%.\n"
            f"Auto-ban level: {auto_ban_threshold_display}%.\n"
            f"Current role: {role_display}\n"
            f"Current goal: {goal_display}"
        ),
        public=is_admin,
    )


def _personal_command_caller(message: Message) -> User | None:
    caller = message.from_user
    if message.sender_chat is not None or caller is None or caller.is_bot:
        return None
    return caller


@router.message(Command("raiting"))
async def cmd_raiting(message: Message, bot: Bot) -> None:
    """Show group-local karma leaders to eligible participants."""
    if not _ensure_group_chat(message) or not await is_client_group_allowed(message.chat.id):
        return
    caller = _personal_command_caller(message)
    is_admin = await is_group_command_admin(message, bot)
    if caller is None and not is_admin:
        return

    repository = GroupMemberStateRepository()
    own_reputation = (
        await repository.get_group_member_state(message.chat.id, caller.id)
        if caller is not None else None
    )
    if not is_admin and (own_reputation is None or own_reputation.karma <= OTHER_KARMA_VIEW_THRESHOLD):
        return

    top_reputations = await repository.list_top_group_member_states(
        message.chat.id,
        limit=30,
    )
    user_ids = {reputation.telegram_user_id for reputation in top_reputations}
    if caller is not None:
        user_ids.add(caller.id)
    knowledge_crumbs = await repository.get_knowledge_crumbs(message.chat.id, user_ids)
    resolved_names = await _resolve_raiting_display_names(bot, message.chat.id, user_ids)
    if caller is not None:
        caller_name = _telegram_user_display_name(caller)
        if caller_name:
            resolved_names[caller.id] = caller_name
    await answer_command(
        message,
        _format_raiting_response(
            top_reputations,
            own_reputation,
            resolved_names=resolved_names,
            knowledge_crumbs=knowledge_crumbs,
            caller_user_id=caller.id if caller is not None else None,
        ),
        public=is_admin,
    )


async def _find_karma_member(bot: Bot, chat_id: int, username: str) -> User | None:
    user_id = await resolve_telegram_user_id_by_username(username)
    if user_id is None:
        return None
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError:
        return None

    if member.status in {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}:
        return None
    if member.status == ChatMemberStatus.RESTRICTED and not member.is_member:
        return None
    user = member.user
    if user.is_bot or parse_telegram_user_username(f"@{user.username or ''}") != username:
        return None
    return user


@router.message(Command("karma"))
async def cmd_karma(message: Message, bot: Bot) -> None:
    """Show a participant's karma in the current group."""
    if not _ensure_group_chat(message):
        await message.answer("Команда /karma доступна в групповом чате.")
        return
    caller = _personal_command_caller(message)
    is_admin = await is_group_command_admin(message, bot)
    if caller is None and not is_admin:
        return
    if not await _ensure_allowed_client_group(message, public=is_admin):
        return

    usage = "Используйте /karma @username или ответьте командой /karma на сообщение пользователя."
    parts = (message.text or "").split()
    if len(parts) > 1:
        username = parse_telegram_user_username(parts[1]) if len(parts) == 2 else None
        if username is None:
            await answer_command(message, usage, public=is_admin)
            return
        caller_username = (
            parse_telegram_user_username(f"@{caller.username or ''}") if caller is not None else None
        )
        target = (
            caller if username == caller_username
            else await _find_karma_member(bot, message.chat.id, username)
        )
        if target is None:
            await answer_command(
                message,
                f"Не удалось найти {username} в этой группе. Ответьте командой /karma на его сообщение.",
                public=is_admin,
            )
            return
    else:
        reply = message.reply_to_message
        if reply is None:
            await answer_command(message, usage, public=is_admin)
            return
        target = reply.from_user
        if reply.sender_chat is not None or target is None or target.is_bot:
            await answer_command(
                message,
                "Ответьте командой /karma на сообщение, отправленное пользователем.",
                public=is_admin,
            )
            return

    repository = GroupMemberStateRepository()
    if not is_admin and caller is not None and target.id != caller.id:
        own_reputation = await repository.get_group_member_state(message.chat.id, caller.id)
        if own_reputation is None or own_reputation.karma <= OTHER_KARMA_VIEW_THRESHOLD:
            await answer_command(
                message,
                f"Чтобы посмотреть чужую карму, ваша карма в этой группе должна быть выше {OTHER_KARMA_VIEW_THRESHOLD}.",
                public=is_admin,
            )
            return
    state = await repository.get_group_member_state(message.chat.id, target.id)
    karma = state.karma if state is not None else 0
    await answer_command(
        message,
        f"Карма {reputation_target_label(target)} в этой группе: {karma}.",
        public=is_admin,
    )


@router.message(Command("report"))
async def cmd_report(message: Message, bot: Bot) -> None:
    """Start a manual spam vote for the message this command replies to."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not _can_initiate_report(message):
        await message.answer("Не могу определить пользователя для жалобы.")
        return

    reply = message.reply_to_message
    if reply is None:
        await message.answer(
            "Ответьте командой /report на сообщение, которое нужно проверить."
        )
        return

    group_id = await get_or_create_group(message.chat.id)
    settings = await get_conversation_settings(group_id)
    if not settings.get("is_active", False):
        await message.answer(
            "Жалобы доступны только при включенном разговорном режиме."
        )
        return

    if getattr(reply, "sender_chat", None) is not None:
        await message.answer("На это сообщение нельзя пожаловаться.")
        return

    target_author = getattr(reply, "from_user", None)
    target_user_id = getattr(target_author, "id", None)
    if (
        target_author is None
        or not isinstance(target_user_id, int)
        or target_user_id < 1
    ):
        await message.answer("На это сообщение нельзя пожаловаться.")
        return

    target_is_admin = await try_is_user_admin(bot, message.chat.id, target_user_id)
    if target_is_admin is None:
        await message.answer("Не удалось проверить автора сообщения.")
        return
    if target_is_admin:
        await message.answer("На это сообщение нельзя пожаловаться.")
        return

    await start_manual_report_vote_session(message, bot)


@router.message(Command("carma"))
async def cmd_adjust_carma(message: Message, bot: Bot) -> None:
    """Adjust a replied user's global karma by an admin-supplied signed integer."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    parsed = _parse_manual_karma_command(message.text)
    if parsed is None:
        await message.answer("Используйте `/carma +N`, `/carma -N` или `/carma +N @username`.")
        return
    karma_delta, target_username = parsed

    reply = message.reply_to_message
    replied_message_id: int | None = getattr(reply, "message_id", None)
    if target_username is not None:
        target_user_id = await resolve_telegram_user_id_by_username(target_username)
        if target_user_id is None:
            await message.answer(
                f"Не знаю пользователя {target_username}. Используйте /carma reply на его сообщение."
            )
            return
    elif reply is None:
        await message.answer("Ответьте командой /carma на сообщение пользователя.")
        return
    else:
        if getattr(reply, "sender_chat", None) is not None:
            await message.answer("Карму можно менять только пользователям.")
            return

        target_author = getattr(reply, "from_user", None)
        target_user_id = getattr(target_author, "id", None)
        if (
            target_author is None
            or not isinstance(target_user_id, int)
            or target_user_id < 1
            or getattr(target_author, "is_bot", False)
        ):
            await message.answer("Карму можно менять только пользователям.")
            return

    actor_user_id = getattr(getattr(message, "from_user", None), "id", None)
    if not isinstance(actor_user_id, int) or actor_user_id < 1:
        await message.answer("Не могу определить администратора для изменения кармы.")
        return

    result = await process_manual_karma_adjustment_signal(
        telegram_chat_id=message.chat.id,
        command_message_id=message.message_id,
        actor_user_id=actor_user_id,
        target_user_id=target_user_id,
        replied_message_id=replied_message_id,
        karma_delta=karma_delta,
    )
    if not result.processed or result.event is None:
        await message.answer("Не удалось изменить карму.")
        return

    if getattr(result.event, "outcome", None) == "influence_rejected":
        await message.answer("Нельзя менять собственную карму.")
        return
    if getattr(result.event, "outcome", None) == "duplicate_event":
        return
    target_label = target_username or reputation_target_label(
        getattr(reply, "from_user", None), user_id=target_user_id,
        display_name=getattr(result.reputation, "display_name", None),
    )
    current_karma = getattr(result.reputation, "karma", None)
    suffix = f" Текущая карма: {current_karma}." if current_karma is not None else ""
    await message.answer(f"Карма {target_label} изменена на {karma_delta:+d}.{suffix}")


@router.message(Command("mute"))
async def cmd_mute(message: Message, bot: Bot) -> None:
    """Mute a replied user for an admin-supplied duration."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    duration = _parse_mute_duration(message.text)
    if duration is None:
        await message.answer("Используйте `/mute`, `/mute 3h` или `/mute 2d`.")
        return

    reply = message.reply_to_message
    if reply is None:
        await message.answer("Ответьте командой /mute на сообщение пользователя.")
        return
    if getattr(reply, "sender_chat", None) is not None:
        await message.answer("Мутить можно только пользователей.")
        return

    target_author = getattr(reply, "from_user", None)
    target_user_id = getattr(target_author, "id", None)
    if (
        target_author is None
        or not isinstance(target_user_id, int)
        or target_user_id < 1
        or getattr(target_author, "is_bot", False)
    ):
        await message.answer("Мутить можно только пользователей.")
        return

    target_is_admin = await try_is_user_admin(bot, message.chat.id, target_user_id)
    if target_is_admin is None:
        await message.answer("Не удалось проверить пользователя.")
        return
    if target_is_admin:
        await message.answer("Администраторов мутить нельзя.")
        return

    penalty_days = _mute_duration_days(duration) if duration > timedelta(days=1) else 0
    actor_user_id = getattr(getattr(message, "from_user", None), "id", None)
    if penalty_days and (not isinstance(actor_user_id, int) or actor_user_id < 1):
        await message.answer("Не могу определить администратора для изменения кармы.")
        return

    mute_until = datetime.now(timezone.utc) + duration
    mute_result = await mute_chat_member_until(
        bot,
        message.chat.id,
        target_user_id,
        mute_until,
    )
    if not mute_result.succeeded:
        if mute_result.status == "failed_missing_permissions":
            await message.answer("Не удалось замутить пользователя: у бота нет прав.")
            return
        await message.answer("Не удалось замутить пользователя.")
        return

    duration_text = _format_mute_duration(duration)
    if not penalty_days:
        await message.answer(f"пользователь сможет писать в чат через {duration_text}.")
        return

    result = await process_manual_karma_adjustment_signal(
        telegram_chat_id=message.chat.id,
        command_message_id=message.message_id,
        actor_user_id=actor_user_id,
        target_user_id=target_user_id,
        replied_message_id=getattr(reply, "message_id", None),
        karma_delta=-penalty_days,
    )
    if not result.processed or result.event is None:
        await message.answer(
            f"пользователь сможет писать в чат через {duration_text}. Не удалось изменить рейтинг."
        )
        return

    current_karma = getattr(result.reputation, "karma", 0)
    day_word = _russian_plural(penalty_days, "день", "дня", "дней")
    await message.answer(
        f"пользователь сможет писать в чат через {penalty_days} {day_word}. "
        f"Теперь его рейтинг {current_karma}"
    )


@router.message(Command("multiagent"))
async def cmd_multiagent(message: Message, bot: Bot) -> None:
    """Enable, disable, or toggle two-provider answers in an allowed group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return
    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return
    mode = _parse_on_off_argument(message.text)
    if mode is None:
        await message.answer("Используйте /multiagent, /multiagent on или /multiagent off.")
        return
    group_id = await get_or_create_group(message.chat.id)
    settings = await get_conversation_settings(group_id)
    enabled = not settings.get("multi_agent_enabled", False) if mode == "toggle" else mode == "on"
    if enabled and not is_deepseek_configured():
        await message.answer("Режим двух ответов недоступен: второй провайдер DeepSeek ещё не настроен.")
        return
    await set_multi_agent_enabled(group_id, enabled)
    await message.answer(f"Режим двух ответов {'включён' if enabled else 'выключен'}.")


@router.message(Command("victorina"))
async def cmd_set_victorina(message: Message, bot: Bot) -> None:
    """Enable, disable, or toggle scheduled daily quizzes for a group."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    mode = _parse_on_off_argument(message.text)
    if mode is None:
        await message.answer("Используйте `/victorina`, `/victorina on` или `/victorina off`.")
        return

    repository = DailyQuizRepository()
    current_enabled, _thematic, _vote_time = await repository.get_group_quiz_settings(
        message.chat.id
    )
    enabled = not current_enabled if mode == "toggle" else mode == "on"
    group_id = await get_or_create_group(message.chat.id)
    await repository.set_group_quiz_enabled(group_id=group_id, enabled=enabled)
    await message.answer(f"Викторина {'включена' if enabled else 'выключена'}.")


@router.message(Command("ask"))
async def cmd_ask_quiz(message: Message, bot: Bot) -> None:
    """Start one daily-quiz-style poll immediately."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    try:
        await send_daily_quiz_now(bot, telegram_chat_id=message.chat.id)
    except Exception:
        await message.answer("Не удалось запустить викторину.")
        return


@router.message(Command("victorinathematic"))
async def cmd_set_victorina_thematic(message: Message, bot: Bot) -> None:
    """Show or update the thematic hint used for quiz question generation."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    repository = DailyQuizRepository()
    thematic = _command_payload(message.text)
    if not thematic:
        _enabled, current_thematic, _vote_time = await repository.get_group_quiz_settings(
            message.chat.id
        )
        await message.answer(
            f"Текущая тематика викторины: {current_thematic or 'не задана'}."
        )
        return
    if len(thematic) > 512:
        await message.answer("Тематика викторины должна быть не длиннее 512 символов.")
        return

    group_id = await get_or_create_group(message.chat.id)
    await repository.set_group_quiz_thematic(group_id=group_id, thematic=thematic)
    await message.answer(f"Тематика викторины обновлена: {thematic}")


@router.message(Command("victorinavotetime"))
async def cmd_set_victorina_vote_time(message: Message, bot: Bot) -> None:
    """Show or update the quiz voting window in minutes."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    repository = DailyQuizRepository()
    payload = _command_payload(message.text)
    if not payload:
        _enabled, _thematic, vote_time_minutes = (
            await repository.get_group_quiz_settings(message.chat.id)
        )
        await message.answer(
            f"Текущее время голосования викторины: {vote_time_minutes} минут."
        )
        return

    parts = payload.split()
    if len(parts) != 1:
        await message.answer(
            "Используйте `/victorinavotetime 10`, число минут от 1 до 300."
        )
        return
    try:
        vote_time_minutes = int(parts[0])
    except ValueError:
        await message.answer(
            "Используйте `/victorinavotetime 10`, число минут от 1 до 300."
        )
        return
    if not 1 <= vote_time_minutes <= 300:
        await message.answer(
            "Используйте `/victorinavotetime 10`, число минут от 1 до 300."
        )
        return

    group_id = await get_or_create_group(message.chat.id)
    await repository.set_group_quiz_vote_time_minutes(
        group_id=group_id,
        vote_time_minutes=vote_time_minutes,
    )
    await message.answer(
        f"Время голосования викторины обновлено: {vote_time_minutes} минут."
    )


@router.message(Command("victorinapin"))
async def cmd_set_victorina_pin(message: Message, bot: Bot) -> None:
    """Show or update active quiz message pinning."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    repository = DailyQuizRepository()
    payload = _command_payload(message.text)
    if not payload:
        pin_enabled = await repository.get_group_quiz_pin_enabled(message.chat.id)
        await message.answer(
            f"Закрепление викторины: {'on' if pin_enabled else 'off'}."
        )
        return

    parts = payload.split()
    if len(parts) != 1 or parts[0].lower() not in {"on", "off"}:
        await message.answer("Используйте `/victorinapin on` или `/victorinapin off`.")
        return

    pin_enabled = parts[0].lower() == "on"
    group_id = await get_or_create_group(message.chat.id)
    await repository.set_group_quiz_pin_enabled(
        group_id=group_id,
        enabled=pin_enabled,
    )
    await message.answer(
        f"Закрепление викторины {'включено' if pin_enabled else 'выключено'}."
    )


@router.message(Command("repliescap"))
async def cmd_set_replies_cap(message: Message, bot: Bot) -> None:
    """Configure per-user assistant-call cap before redirect/fallback appears."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        settings = await get_conversation_settings(group_id)
        await message.answer(
            f"Current replies cap is {settings['replies_cap']}. Use `/repliescap <{MIN_REPLIES_CAP}-{MAX_REPLIES_CAP}>`."
        )
        return

    try:
        replies_cap = int(raw_value)
    except ValueError:
        await message.answer(f"A whole number is required. Example: `/repliescap {MIN_REPLIES_CAP}`.")
        return

    if not (MIN_REPLIES_CAP <= replies_cap <= MAX_REPLIES_CAP):
        await message.answer(
            f"Allowed values range from {MIN_REPLIES_CAP} to {MAX_REPLIES_CAP}."
        )
        return

    await set_replies_cap(group_id, replies_cap)
    await message.answer(f"Replies cap updated: {replies_cap}.")


@router.message(Command("redirgroup", "redirectgroup"))
async def cmd_set_redirection_group(message: Message, bot: Bot) -> None:
    """Configure public redirection group used by anti-flood direct-reply rule."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        settings = await get_conversation_settings(group_id)
        await message.answer(
            (
                f"Current redirection group: {settings['redirection_group'] or 'not configured'}.\n"
                "Use `/redirgroup @groupname`, `/redirectgroup https://t.me/groupname` "
                "or `/redirgroup https://web.telegram.org/k/#@groupname`."
            )
        )
        return

    redirection_group = _parse_redirection_group(raw_value)
    if not redirection_group:
        await message.answer(
            "Invalid format. Use @groupname, https://t.me/groupname or https://web.telegram.org/k/#@groupname."
        )
        return

    try:
        target_chat = await bot.get_chat(redirection_group)
    except Exception:
        await message.answer(
            f"Failed to access {redirection_group}. Make sure this public group exists and the bot is a member."
        )
        return

    if target_chat.type not in {"group", "supergroup"}:
        await message.answer(f"{redirection_group} is not a group or supergroup.")
        return

    try:
        me = await bot.get_me()
        bot_member = await bot.get_chat_member(target_chat.id, me.id)
    except Exception:
        await message.answer(
            f"Failed to verify bot permissions in {redirection_group}. Make sure the bot is an admin there."
        )
        return

    if not status_has_admin_rights(bot_member.status):
        await message.answer(f"The bot must be an admin in {redirection_group}.")
        return

    try:
        await bot.send_message(target_chat.id, "я тут за старшего")
    except Exception:
        await message.answer(
            f"The bot cannot send messages in {redirection_group}. Check group permissions."
        )
        return

    await set_redirection_group(group_id, redirection_group)
    await message.answer(f"Redirection group updated: {redirection_group}.")


@router.message(Command("banreport"))
async def cmd_set_ban_report(message: Message, bot: Bot) -> None:
    """Configure whether automatic ban reports are visible in the group chat."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip().lower() if len(parts) > 1 else ""
    if not raw_value:
        settings = await get_conversation_settings(group_id)
        current = "on" if settings["auto_ban_report_enabled"] else "off"
        await message.answer(f"Current ban report is {current}. Use `/banreport on` or `/banreport off`.")
        return

    if raw_value not in {"on", "off"}:
        await message.answer("Use `/banreport on` or `/banreport off`.")
        return

    enabled = raw_value == "on"
    await set_auto_ban_report_enabled(group_id, enabled)
    await message.answer(f"Ban report {raw_value}.")


@router.message(Command("censure"))
async def cmd_set_censure(message: Message, bot: Bot) -> None:
    """Configure whether profanity moderation actions are enabled."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip().lower() if len(parts) > 1 else ""
    if not raw_value:
        settings = await get_conversation_settings(group_id)
        current = "on" if settings.get("moderation_censure_enabled", True) else "off"
        await message.answer(f"Current censure is {current}. Use `/censure on` or `/censure off`.")
        return

    if raw_value not in {"on", "off"}:
        await message.answer("Use `/censure on` or `/censure off`.")
        return

    enabled = raw_value == "on"
    await set_moderation_censure_enabled(group_id, enabled)
    await message.answer(f"Censure {raw_value}.")


@router.message(Command("rulesurl"))
async def cmd_set_rules_url(message: Message, bot: Bot) -> None:
    """Configure the public group rules message URL for moderation warnings."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        settings = await get_conversation_settings(group_id)
        current = settings.get("moderation_rules_message_url") or "not configured"
        await message.answer(f"Current rules URL: {current}. Use `/rulesurl <url>`.")
        return

    rules_url = _parse_rules_message_url(raw_value)
    if rules_url is None:
        await message.answer("Use a valid http or https URL. Example: `/rulesurl https://t.me/group/123`.")
        return

    await set_moderation_rules_message_url(group_id, rules_url)
    await message.answer(f"Rules URL updated: {rules_url}.")


@router.message(Command("banlevel"))
async def cmd_set_ban_level(message: Message, bot: Bot) -> None:
    """Configure the spam probability percent that triggers automatic banning."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    settings = await get_conversation_settings(group_id)
    current_vote_level = _threshold_percent(_settings_vote_threshold(settings))
    current_ban_level = _threshold_percent(_settings_auto_ban_threshold(settings))
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        await message.answer(
            f"Current ban level is {current_ban_level}%. Use `/banlevel <0-100>`."
        )
        return

    value = _parse_threshold_percent(raw_value)
    if value is None:
        await message.answer("A whole percent from 0 to 100 is required. Example: `/banlevel 80`.")
        return

    if value <= current_vote_level:
        await message.answer(
            f"Ban level must be greater than vote-for-ban level ({current_vote_level}%)."
        )
        return

    await set_spam_auto_ban_threshold(group_id, value / 100)
    await message.answer(f"Ban level updated: {value}%.")


@router.message(Command("voteforbanlevel"))
async def cmd_set_vote_for_ban_level(message: Message, bot: Bot) -> None:
    """Configure the spam probability percent that starts community voting."""
    if not _ensure_group_chat(message):
        await message.answer("This command is only available in group chats.")
        return
    if not await _ensure_allowed_client_group(message):
        return

    if not await _ensure_admin(message, bot):
        await message.answer(ADMIN_ONLY_MESSAGE)
        return

    group_id = await get_or_create_group(message.chat.id)
    settings = await get_conversation_settings(group_id)
    current_vote_level = _threshold_percent(_settings_vote_threshold(settings))
    current_ban_level = _threshold_percent(_settings_auto_ban_threshold(settings))
    parts = (message.text or "").split(maxsplit=1)
    raw_value = parts[1].strip() if len(parts) > 1 else ""
    if not raw_value:
        await message.answer(
            f"Current vote-for-ban level is {current_vote_level}%. Use `/voteforbanlevel <0-100>`."
        )
        return

    value = _parse_threshold_percent(raw_value)
    if value is None:
        await message.answer(
            "A whole percent from 0 to 100 is required. Example: `/voteforbanlevel 30`."
        )
        return

    if value >= current_ban_level:
        await message.answer(
            f"Vote-for-ban level must be lower than ban level ({current_ban_level}%)."
        )
        return

    await set_spam_vote_threshold(group_id, value / 100)
    await message.answer(f"Vote-for-ban level updated: {value}%.")


@router.message(Command("help"))
async def cmd_help(message: Message, bot: Bot) -> None:
    """Show the command reference to the group."""
    if not await is_group_command_admin(message, bot):
        return

    await message.answer(
        (
            "Команды:\n"
            "/help - показать эту справку.\n"
            "/about - ссылка на исходники и лицензию проекта.\n"
            "/statusconv - показать текущие настройки группы.\n"
            f"/raiting - показать топ-30 по карме и вашу карму, доступно админам и участникам с кармой выше {OTHER_KARMA_VIEW_THRESHOLD}.\n"
            "/karma @username или /karma ответом на сообщение - показать карму пользователя. "
            f"Участникам для просмотра чужой кармы нужно больше {OTHER_KARMA_VIEW_THRESHOLD} кармы. Админам доступна любая карма.\n"
            "/debate_summary - вызвать Бригадира на оценку чата.\n"
            "/report - пожаловаться на сообщение ответом на него.\n"
            "\n"
            "Команды владельца бота:\n"
            "/addclientgroup <group_id> - разрешить боту работать в группе.\n"
            "\n"
            "Команды администратора:\n"
            "/carma +N, /carma -N или /carma +N @username - изменить карму пользователя.\n"
            "/mute, /mute 3h или /mute 2d - временно запретить писать пользователю ответом на его сообщение.\n"
            "/ask - сразу запустить один вопрос викторины.\n"
            "/victorina, /victorina on или /victorina off - переключить ежедневную викторину.\n"
            "/victorinathematic [текст] - задать или посмотреть тематику вопросов викторины.\n"
            "/victorinavotetime [минуты] - задать или посмотреть время голосования викторины.\n"
            "/victorinapin [on|off] - включить или выключить закрепление викторины.\n"
            "/multiagent [on|off] - два независимых ответа и голосование.\n"
            "/startconv - включить разговорный режим.\n"
            "/stopconv - выключить разговорный режим.\n"
            "/role <текст> - задать роль и стиль бота.\n"
            "/goal <текст> - задать цель общения в группе.\n"
            "/periodmsg <число> - отвечать после указанного числа сообщений.\n"
            "/stillsec <секунды> - ждать тишину перед инициативным ответом.\n"
            "/repliescap <2..20> - лимит обращений к боту на пользователя.\n"
            "/redirgroup или /redirectgroup <цель> - задать группу для переноса долгих диалогов.\n"
            "/banreport on|off - показывать или скрывать сообщения об автоматических банах.\n"
            "/censure on|off - включить или выключить муты и штраф кармы за мат.\n"
            "/rulesurl <url> - задать ссылку на сообщение с правилами группы.\n"
            "/banlevel <0..100> - процент спама, выше которого пользователь банится автоматически.\n"
            "/voteforbanlevel <0..100> - процент спама, с которого запускается голосование."
        )
    )


@router.message(Command("about"))
async def cmd_about(message: Message, bot: Bot) -> None:
    """Show source repository and license information."""
    await answer_command(message, ABOUT_TEXT, public=await is_group_command_admin(message, bot))


@router.message(Command("addclientgroup"))
async def cmd_add_client_group(message: Message, bot: Bot) -> None:
    """Allow the bot to serve one Telegram group."""
    if not _is_owner_user(message):
        await message.answer(OWNER_ONLY_MESSAGE)
        return

    group_chat_id = _parse_client_group_id(message.text)
    if group_chat_id is None:
        await message.answer("Используйте `/addclientgroup group_id`.")
        return

    chat = None
    try:
        chat = await bot.get_chat(group_chat_id)
    except Exception:
        chat = None

    await add_allowed_client_group(
        group_chat_id,
        title=getattr(chat, "title", None),
        username=getattr(chat, "username", None),
        added_by_user_id=message.from_user.id,
    )
    await message.answer(
        f"хорошо теперь вы можете добавить меня в группу {_chat_display_name(chat, group_chat_id)}"
    )
