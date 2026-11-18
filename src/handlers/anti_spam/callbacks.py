"""Telegram callback handlers for community spam voting."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import logging
from typing import Any, Callable

from aiogram import F, Router
from aiogram.types import CallbackQuery

from src.infrastructure.telegram.message_sender import send_text_in_chunks
from src.infrastructure.telegram.moderation import (
    TelegramModerationResult,
    delete_message,
    permanently_ban_chat_member,
)
from src.infrastructure.telegram.actors import GROUP_ANONYMOUS_BOT_USER_ID
from src.infrastructure.telegram.spam_voting import (
    SpamVoteCallbackPayload,
    answer_vote_accepted,
    answer_vote_changed,
    answer_vote_rejected,
    parse_spam_vote_callback_data,
)
from src.slices.admin_control.application.admin_policy import status_has_admin_rights
from src.slices.anti_spam.application.spam_resolution_actions import (
    AuditEvent,
    NOT_SPAM_APOLOGY,
    build_action_event as _action_event,
    claim_pending_resolution_action as _claim_pending_resolution_action,
    mark_confirmed_spam as _mark_confirmed_spam,
    merge_action_status as _merge_action_status,
    missing_permission_warning,
    moderation_error_code as _error_code,
    moderation_status as _moderation_status,
    review_key_for_session as _review_key,
    serialize_spam_vote_operation,
)
from src.slices.anti_spam.application.spam_vote_sessions import (
    CastSpamVoteCommand,
    SpamVoteSessionResult,
    cast_spam_vote,
)
from src.utils.logging_helpers import log_audit_event

logger = logging.getLogger(__name__)
router = Router()

AuditSink = Callable[[AuditEvent], None]


class _VoterContext:
    def __init__(
        self,
        *,
        telegram_user_id: int | None,
        sender_chat_id: int | None,
        display_name: str | None,
        is_admin: bool,
    ) -> None:
        self.telegram_user_id = telegram_user_id
        self.sender_chat_id = sender_chat_id
        self.display_name = display_name
        self.is_admin = is_admin

    @property
    def is_group_sender_chat(self) -> bool:
        return self.sender_chat_id is not None

    @property
    def is_privileged(self) -> bool:
        return self.is_admin or self.is_group_sender_chat

    @property
    def voter_key(self) -> str | None:
        if self.sender_chat_id is not None:
            return f"sender_chat:{self.sender_chat_id}"
        if self.telegram_user_id is not None:
            return f"user:{self.telegram_user_id}"
        return None

    @property
    def voter_kind(self) -> str:
        if self.sender_chat_id is not None:
            return "group_sender_chat"
        if self.is_admin:
            return "admin"
        return "user"


class _SingleSessionStore:
    def __init__(self, session) -> None:
        self.session = session

    def get_vote_session(self, vote_session_key: str):
        if self.session and self.session.vote_session_key == vote_session_key:
            return self.session
        return None

    def save_vote_session(self, session):
        self.session = session
        return session


@router.callback_query(F.data.startswith("spam_vote:"))
async def handle_spam_vote_callback(callback_query: CallbackQuery, bot: Any) -> None:
    """Route Telegram spam vote callbacks from inline keyboards."""
    await process_spam_vote_callback(callback_query, bot)


@serialize_spam_vote_operation
async def process_spam_vote_callback(
    callback_query: Any,
    bot: Any,
    *,
    repository: Any | None = None,
    review_repository: Any | None = None,
    now: datetime | None = None,
    audit_sink: AuditSink | None = None,
) -> tuple[AuditEvent, ...]:
    """Process one spam-vote callback with repository and Telegram adapters."""
    created_at = now or datetime.now(timezone.utc)
    if repository is None:
        from src.slices.anti_spam.infrastructure.spam_vote_repository import (
            SpamVoteSessionRepository,
        )
        from src.slices.anti_spam.infrastructure.spam_review_repository import (
            SpamReviewRepository,
        )

        repo = SpamVoteSessionRepository()
        review_repo = review_repository or SpamReviewRepository()
    else:
        repo = repository
        review_repo = review_repository
    try:
        payload = parse_spam_vote_callback_data(str(callback_query.data))
    except ValueError:
        await answer_vote_rejected(callback_query, "Некорректные данные голосования")
        return ()

    existing = await repo.get_session(payload.vote_session_key)
    if existing is None:
        await answer_vote_rejected(callback_query, "Голосование не найдено")
        return ()
    if not _callback_matches_session(callback_query, payload, existing):
        await answer_vote_rejected(callback_query, "Некорректные данные голосования")
        return ()

    voter_context = await _resolve_voter_context(callback_query, bot, payload.telegram_chat_id)
    if voter_context.voter_key is None:
        await answer_vote_rejected(callback_query, "Не удалось определить участника")
        return ()

    result, atomic_vote = await _cast_vote(
        repo=repo,
        existing=existing,
        payload=payload,
        voter_context=voter_context,
        created_at=created_at,
    )

    events: list[AuditEvent] = []
    session = result.session
    if result.outcome == "session_not_found":
        await answer_vote_rejected(callback_query, "Голосование не найдено")
        return ()
    if session is None:
        return ()

    if result.outcome == "rejected_author":
        await answer_vote_rejected(callback_query, "Нельзя голосовать за свое сообщение")
        event = _vote_event(
            session,
            created_at=created_at,
            event_type="spam_vote_rejected",
            outcome="rejected_author_vote",
            voter_context=voter_context,
            choice=payload.choice,
        )
        _emit(audit_sink, event)
        return (event,)

    if result.outcome in {"session_closed", "expired"}:
        await answer_vote_rejected(callback_query, "Голосование уже закрыто")
        if result.outcome == "expired" and not atomic_vote:
            await repo.save_session(session)
        event = _vote_event(
            session,
            created_at=created_at,
            event_type="spam_vote_rejected",
            outcome="rejected_closed_session"
            if result.outcome == "session_closed"
            else "expired",
            voter_context=voter_context,
            choice=payload.choice,
        )
        _emit(audit_sink, event)
        return (event,)

    saved_session = session if atomic_vote else await repo.save_session(session)
    if result.outcome == "changed":
        await answer_vote_changed(callback_query)
    else:
        await answer_vote_accepted(callback_query)

    vote_event = _vote_event(
        saved_session,
        created_at=created_at,
        event_type="spam_vote_recorded",
        outcome="vote_changed" if result.outcome == "changed" else "vote_accepted",
        voter_context=voter_context,
        choice=payload.choice,
    )
    events.append(vote_event)
    _emit(audit_sink, vote_event)

    if saved_session.status in {"resolved_spam", "resolved_not_spam"}:
        claimed_session = await _claim_pending_resolution_action(
            repo,
            saved_session,
            claimed_at=created_at,
        )
        if claimed_session is None:
            return tuple(events)
        await _mark_confirmed_spam(
            claimed_session,
            observed_at=created_at,
            database_path=getattr(repo, "database_path", None),
        )
        resolved_session, action_events = await _apply_resolution_actions(
            bot=bot,
            session=claimed_session,
            created_at=created_at,
            review_repository=review_repo or (repo if hasattr(repo, "get_review") else None),
        )
        saved_session = await repo.save_session(resolved_session)
        events.extend(action_events)
        for event in action_events:
            _emit(audit_sink, event)
        resolved_event = _vote_event(
            saved_session,
            created_at=created_at,
            event_type="spam_vote_resolved",
            outcome=saved_session.status,
            voter_context=voter_context,
            choice=payload.choice,
        )
        events.append(resolved_event)
        _emit(audit_sink, resolved_event)

    return tuple(events)


async def _cast_vote(
    *,
    repo: Any,
    existing: Any,
    payload: SpamVoteCallbackPayload,
    voter_context: _VoterContext,
    created_at: datetime,
) -> tuple[SpamVoteSessionResult, bool]:
    if hasattr(repo, "cast_vote"):
        return (
            await repo.cast_vote(
                payload.vote_session_key,
                voter_telegram_user_id=voter_context.telegram_user_id,
                sender_chat_id=voter_context.sender_chat_id,
                display_name=voter_context.display_name,
                is_admin=voter_context.is_admin,
                is_privileged=voter_context.is_privileged,
                choice=payload.choice,
                voted_at=created_at,
            ),
            True,
        )

    store = _SingleSessionStore(existing)
    return (
        cast_spam_vote(
            CastSpamVoteCommand(
                vote_session_key=payload.vote_session_key,
                voter_telegram_user_id=voter_context.telegram_user_id,
                sender_chat_id=voter_context.sender_chat_id,
                display_name=voter_context.display_name,
                is_admin=voter_context.is_admin,
                is_privileged=voter_context.is_privileged,
                choice=payload.choice,
            ),
            store,
            now=created_at,
        ),
        False,
    )


def _callback_matches_session(
    callback_query: Any,
    payload: SpamVoteCallbackPayload,
    session: Any,
) -> bool:
    message = getattr(callback_query, "message", None)
    chat = getattr(message, "chat", None)
    callback_chat_id = getattr(chat, "id", None)
    callback_message_id = getattr(message, "message_id", None)
    if callback_chat_id != payload.telegram_chat_id:
        return False
    if payload.telegram_chat_id != session.owner.telegram_chat_id:
        return False
    if payload.telegram_chat_id != session.target_message.telegram_chat_id:
        return False
    if payload.telegram_message_id != session.target_message.telegram_message_id:
        return False
    voting_message_id = session.target_message.voting_message_id
    if voting_message_id is not None and callback_message_id != voting_message_id:
        return False
    return True


async def _resolve_voter_context(
    callback_query: Any,
    bot: Any,
    chat_id: int,
) -> _VoterContext:
    sender_chat = getattr(callback_query, "sender_chat", None)
    sender_chat_id = getattr(sender_chat, "id", None)
    if isinstance(sender_chat_id, int):
        return _VoterContext(
            telegram_user_id=None,
            sender_chat_id=sender_chat_id,
            display_name=_sender_chat_display_name(sender_chat),
            is_admin=False,
        )

    voter = getattr(callback_query, "from_user", None)
    voter_user_id = getattr(voter, "id", None)
    if voter_user_id == GROUP_ANONYMOUS_BOT_USER_ID:
        message = getattr(callback_query, "message", None)
        chat = getattr(message, "chat", None)
        return _VoterContext(
            telegram_user_id=None,
            sender_chat_id=chat_id,
            display_name=getattr(chat, "title", None),
            is_admin=False,
        )

    if not isinstance(voter_user_id, int) or voter_user_id < 1:
        return _VoterContext(
            telegram_user_id=None,
            sender_chat_id=None,
            display_name=None,
            is_admin=False,
        )

    return _VoterContext(
        telegram_user_id=voter_user_id,
        sender_chat_id=None,
        display_name=_user_display_name(voter),
        is_admin=await _is_voter_admin(bot, chat_id, voter_user_id),
    )


async def _is_voter_admin(bot: Any, chat_id: int, user_id: int) -> bool:
    getter = getattr(bot, "get_chat_member", None)
    if not callable(getter):
        return False
    try:
        member = await getter(chat_id, user_id)
    except Exception:
        logger.exception(
            "Failed to check spam vote voter admin status chat_id=%s user_id=%s",
            chat_id,
            user_id,
        )
        return False
    return status_has_admin_rights(getattr(member, "status", None))


def _user_display_name(user: Any) -> str | None:
    username = getattr(user, "username", None)
    if isinstance(username, str) and username.strip():
        username = username.strip()
        return username if username.startswith("@") else f"@{username}"
    full_name = getattr(user, "full_name", None)
    if isinstance(full_name, str) and full_name.strip():
        return full_name.strip()
    return None


def _sender_chat_display_name(sender_chat: Any) -> str | None:
    username = getattr(sender_chat, "username", None)
    if isinstance(username, str) and username.strip():
        username = username.strip()
        return username if username.startswith("@") else f"@{username}"
    title = getattr(sender_chat, "title", None)
    if isinstance(title, str) and title.strip():
        return title.strip()
    return None


async def _apply_resolution_actions(
    *,
    bot: Any,
    session,
    created_at: datetime,
    review_repository: Any | None = None,
):
    events: list[AuditEvent] = []
    status = "succeeded"
    failure_error_code = None

    if session.target_message.voting_message_id is not None:
        delete_vote = await delete_message(
            bot,
            session.target_message.telegram_chat_id,
            session.target_message.voting_message_id,
        )
        events.append(
            _action_event(
                session,
                created_at=created_at,
                action="delete_voting_message",
                status=_moderation_status(delete_vote),
                target_message_id=session.target_message.voting_message_id,
                error_code=_error_code(delete_vote),
            )
        )
        status, failure_error_code = _merge_action_status(
            status,
            failure_error_code,
            delete_vote,
        )

    if session.status == "resolved_not_spam":
        apology_result = await _send_public_message(
            bot,
            chat_id=session.target_message.telegram_chat_id,
            text=NOT_SPAM_APOLOGY,
            reply_to_message_id=session.target_message.telegram_message_id,
        )
        events.append(
            _action_event(
                session,
                created_at=created_at,
                action="send_apology",
                status=_moderation_status(apology_result),
                visible_reply=NOT_SPAM_APOLOGY,
                error_code=_error_code(apology_result),
            )
        )
        status, failure_error_code = _merge_action_status(
            status,
            failure_error_code,
            apology_result,
        )
        return (
            replace(
                session,
                resolution_action_status=status,
                failure_error_code=failure_error_code,
            ),
            events,
        )

    delete_reviewed = await delete_message(
        bot,
        session.target_message.telegram_chat_id,
        session.target_message.telegram_message_id,
    )
    events.append(
        _action_event(
            session,
            created_at=created_at,
            action="delete_reviewed_message",
            status=_moderation_status(delete_reviewed),
            error_code=_error_code(delete_reviewed),
        )
    )
    status, failure_error_code = _merge_action_status(
        status,
        failure_error_code,
        delete_reviewed,
    )

    ban_author = await permanently_ban_chat_member(
        bot,
        session.target_message.telegram_chat_id,
        session.author.telegram_user_id,
    )
    events.append(
        _action_event(
            session,
            created_at=created_at,
            action="ban_author",
            status=_moderation_status(ban_author),
            target_user_id=session.author.telegram_user_id,
            error_code=_error_code(ban_author),
        )
    )
    status, failure_error_code = _merge_action_status(
        status,
        failure_error_code,
        ban_author,
    )

    if status == "failed_missing_permissions":
        warning = await _missing_permission_warning(
            session,
            review_repository=review_repository,
        )
        warning_result = await _send_public_message(
            bot,
            chat_id=session.target_message.telegram_chat_id,
            text=warning,
        )
        events.append(
            _action_event(
                session,
                created_at=created_at,
                action="send_missing_permission_warning",
                status=_moderation_status(warning_result),
                visible_reply=warning,
                error_code=_error_code(warning_result),
            )
        )

    return (
        replace(
            session,
            resolution_action_status=status,
            failure_error_code=failure_error_code,
        ),
        events,
    )


async def _missing_permission_warning(
    session: Any,
    *,
    review_repository: Any | None = None,
) -> str:
    review = await _load_review_for_warning(session, review_repository)
    spam_probability = getattr(review, "spam_probability", None)
    if spam_probability is None:
        spam_probability = 0.0
    author = getattr(review, "author", None)
    return missing_permission_warning(
        display_name=_display_name_for_warning(
            telegram_user_id=session.author.telegram_user_id,
            username=getattr(author, "username", None),
            full_name=getattr(author, "full_name", None)
            or session.author.display_name,
        ),
        probability=round(spam_probability * 100),
    )


async def _load_review_for_warning(
    session: Any,
    review_repository: Any | None,
) -> Any | None:
    repo = review_repository
    if repo is None:
        return None
    if not hasattr(repo, "get_review"):
        return None
    try:
        return await repo.get_review(_review_key(session))
    except Exception:  # noqa: BLE001 - fallback warning should still be sent.
        logger.warning("Failed to load spam review for permission warning", exc_info=True)
        return None


def _display_name_for_warning(
    *,
    telegram_user_id: int | None,
    username: str | None,
    full_name: str | None,
) -> str:
    if username:
        username = username.strip()
        return username if username.startswith("@") else f"@{username}"
    if full_name:
        return full_name.strip()
    return str(telegram_user_id)


async def _send_public_message(
    bot: Any,
    *,
    chat_id: int,
    text: str,
    reply_to_message_id: int | None = None,
) -> TelegramModerationResult:
    try:
        await send_text_in_chunks(
            bot,
            chat_id,
            text,
            reply_to_message_id=reply_to_message_id,
        )
    except Exception as exc:  # noqa: BLE001 - fake bots and providers vary.
        return TelegramModerationResult(status="failed_provider_error", error=str(exc))
    return TelegramModerationResult(status="ok")


def _vote_event(
    session,
    *,
    created_at: datetime,
    event_type: str,
    outcome: str,
    voter_context: _VoterContext | None = None,
    choice: str | None = None,
) -> AuditEvent:
    voter_key = voter_context.voter_key if voter_context is not None else None
    suffix = f"{event_type}:{voter_key or 'system'}:{created_at.timestamp():.0f}"
    event: AuditEvent = {
        "id": (
            f"spam-vote-event:{session.target_message.telegram_chat_id}:"
            f"{session.target_message.telegram_message_id}:{event_type}"
        ),
        "event_key": (
            f"telegram-group:{session.target_message.telegram_chat_id}:message:"
            f"{session.target_message.telegram_message_id}:spam-vote-event:{suffix}"
        ),
        "event_type": event_type,
        "created_at": created_at.isoformat(),
        "vote_session_key": session.vote_session_key,
        "telegram_chat_id": session.target_message.telegram_chat_id,
        "target_message_id": session.target_message.telegram_message_id,
        "spam_count": session.votes.spam_count,
        "not_spam_count": session.votes.not_spam_count,
        "outcome": outcome,
    }
    if voter_context is not None:
        if voter_context.telegram_user_id is not None:
            event["voter_user_id"] = voter_context.telegram_user_id
        if voter_context.sender_chat_id is not None:
            event["voter_sender_chat_id"] = voter_context.sender_chat_id
        if voter_context.voter_key is not None:
            event["voter_key"] = voter_context.voter_key
        event["voter_kind"] = voter_context.voter_kind
        event["is_privileged_vote"] = voter_context.is_privileged
    if choice is not None:
        event["choice"] = choice
    if getattr(session, "resolution_reason", None) is not None:
        event["resolution_reason"] = session.resolution_reason
    if session.resolution_action_status is not None:
        event["resolution_action_status"] = session.resolution_action_status
    if (
        session.resolution_action_status
        in {"failed_missing_permissions", "failed_provider_error"}
        and session.failure_error_code is not None
    ):
        event["failure_error_code"] = session.failure_error_code
    return event


def _emit(audit_sink: AuditSink | None, event: AuditEvent) -> None:
    if audit_sink is not None:
        audit_sink(event)
    else:
        log_audit_event(logger, event)


__all__ = ["handle_spam_vote_callback", "process_spam_vote_callback", "router"]
