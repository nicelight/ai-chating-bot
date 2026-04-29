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
from src.infrastructure.telegram.spam_voting import (
    SpamVoteCallbackPayload,
    answer_vote_accepted,
    answer_vote_changed,
    answer_vote_rejected,
    parse_spam_vote_callback_data,
)
from src.slices.anti_spam.application.spam_resolution_actions import (
    AuditEvent,
    NOT_SPAM_APOLOGY,
    build_action_event as _action_event,
    claim_pending_resolution_action as _claim_pending_resolution_action,
    merge_action_status as _merge_action_status,
    missing_permission_warning,
    moderation_error_code as _error_code,
    moderation_status as _moderation_status,
)
from src.slices.anti_spam.application.spam_vote_sessions import (
    CastSpamVoteCommand,
    SpamVoteSessionResult,
    cast_spam_vote,
)

logger = logging.getLogger(__name__)
router = Router()

AuditSink = Callable[[AuditEvent], None]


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


async def process_spam_vote_callback(
    callback_query: Any,
    bot: Any,
    *,
    repository: Any | None = None,
    now: datetime | None = None,
    audit_sink: AuditSink | None = None,
) -> tuple[AuditEvent, ...]:
    """Process one spam-vote callback with repository and Telegram adapters."""
    created_at = now or datetime.now(timezone.utc)
    if repository is None:
        from src.slices.anti_spam.infrastructure.spam_vote_repository import (
            SpamVoteSessionRepository,
        )

        repo = SpamVoteSessionRepository()
    else:
        repo = repository
    try:
        payload = parse_spam_vote_callback_data(str(callback_query.data))
    except ValueError:
        await answer_vote_rejected(callback_query, "Некорректные данные голосования")
        return ()

    voter = getattr(callback_query, "from_user", None)
    voter_user_id = getattr(voter, "id", None)
    if not isinstance(voter_user_id, int) or voter_user_id < 1:
        await answer_vote_rejected(callback_query, "Не удалось определить участника")
        return ()

    existing = await repo.get_session(payload.vote_session_key)
    if existing is None:
        await answer_vote_rejected(callback_query, "Голосование не найдено")
        return ()
    if not _callback_matches_session(callback_query, payload, existing):
        await answer_vote_rejected(callback_query, "Некорректные данные голосования")
        return ()

    result, atomic_vote = await _cast_vote(
        repo=repo,
        existing=existing,
        payload=payload,
        voter_user_id=voter_user_id,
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
            voter_user_id=voter_user_id,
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
            voter_user_id=voter_user_id,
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
        voter_user_id=voter_user_id,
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
        resolved_session, action_events = await _apply_resolution_actions(
            bot=bot,
            session=claimed_session,
            created_at=created_at,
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
            voter_user_id=voter_user_id,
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
    voter_user_id: int,
    created_at: datetime,
) -> tuple[SpamVoteSessionResult, bool]:
    if hasattr(repo, "cast_vote"):
        return (
            await repo.cast_vote(
                payload.vote_session_key,
                voter_telegram_user_id=voter_user_id,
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
                voter_telegram_user_id=voter_user_id,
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


async def _apply_resolution_actions(
    *,
    bot: Any,
    session,
    created_at: datetime,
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
        warning = _missing_permission_warning(session)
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


def _missing_permission_warning(session: Any) -> str:
    return missing_permission_warning(
        display_name=session.author.display_name or session.author.telegram_user_id,
        probability=0,
    )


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
    voter_user_id: int | None = None,
    choice: str | None = None,
) -> AuditEvent:
    suffix = f"{event_type}:{voter_user_id or 'system'}:{created_at.timestamp():.0f}"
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
    if voter_user_id is not None:
        event["voter_user_id"] = voter_user_id
    if choice is not None:
        event["choice"] = choice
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
        logger.info("L1.1 audit event %s", event)


__all__ = ["handle_spam_vote_callback", "process_spam_vote_callback", "router"]
