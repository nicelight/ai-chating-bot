"""Background lifecycle jobs for spam vote sessions and audit retention."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from src.slices.anti_spam.application.spam_resolution_actions import (
    AuditEvent,
    ModerationActionResult,
    NOT_SPAM_APOLOGY,
    SpamModerationPort,
    build_action_event as _action_event,
    claim_pending_resolution_action as _claim_pending_resolution_action,
    finalize_session_resolution as _finalize_session,
    mark_confirmed_spam as _mark_confirmed_spam,
    missing_permission_warning,
    moderation_error_code as _error_code,
    moderation_status as _moderation_status,
    review_key_for_session as _review_key,
    serialize_spam_vote_operation,
)
from src.slices.anti_spam.application.spam_vote_sessions import (
    resolve_spam_vote_session,
)
from src.utils.logging_helpers import log_audit_event

logger = logging.getLogger(__name__)

AuditSink = Callable[[AuditEvent], None]


class SpamVoteLifecycleRepository(Protocol):
    async def list_sessions_for_lifecycle(
        self, now: datetime | None = None
    ) -> list[Any]:
        ...

    async def save_session(self, session: Any) -> Any:
        ...

    async def claim_pending_resolution_action(
        self,
        vote_session_key: str,
        *,
        claimed_at: datetime | None = None,
    ) -> Any | None:
        ...


class SpamAuditRepository(Protocol):
    async def delete_reviews_due_for_audit_retention(self, now: datetime) -> int:
        ...


@dataclass(frozen=True)
class SpamVoteLifecycleRunResult:
    checked_sessions: int
    closed_sessions: int
    actioned_sessions: int
    events: tuple[AuditEvent, ...]


@serialize_spam_vote_operation
async def run_spam_vote_lifecycle_once(
    *,
    bot: Any | None = None,
    moderation: SpamModerationPort | None = None,
    vote_repository: SpamVoteLifecycleRepository,
    review_repository: Any | None = None,
    now: datetime | None = None,
    audit_sink: AuditSink | None = None,
) -> SpamVoteLifecycleRunResult:
    """Check active/pending vote sessions once and apply required Telegram actions."""
    checked_at = now or datetime.now(timezone.utc)
    moderation_port = moderation or _BotModerationPort(bot)
    sessions = await vote_repository.list_sessions_for_lifecycle(checked_at)
    events: list[AuditEvent] = []
    closed_sessions = 0
    actioned_sessions = 0

    for session in sessions:
        session_to_apply = session
        if session.status == "active":
            resolved = resolve_spam_vote_session(session, now=checked_at)
            if resolved.status == "active":
                continue
            session_to_apply = await vote_repository.save_session(resolved)
            closed_sessions += 1

        if session_to_apply.resolution_action_status != "not_attempted":
            continue

        claimed_session = await _claim_pending_resolution_action(
            vote_repository,
            session_to_apply,
            claimed_at=checked_at,
        )
        if claimed_session is None:
            continue

        await _mark_confirmed_spam(
            claimed_session,
            observed_at=checked_at,
            database_path=getattr(vote_repository, "database_path", None),
        )
        updated, action_events = await _apply_lifecycle_actions(
            moderation=moderation_port,
            session=claimed_session,
            review_repository=review_repository,
            created_at=checked_at,
        )
        await vote_repository.save_session(updated)
        actioned_sessions += 1
        events.extend(action_events)
        for event in action_events:
            _emit(audit_sink, event)

    return SpamVoteLifecycleRunResult(
        checked_sessions=len(sessions),
        closed_sessions=closed_sessions,
        actioned_sessions=actioned_sessions,
        events=tuple(events),
    )


async def run_spam_audit_cleanup_once(
    *,
    review_repository: SpamAuditRepository,
    now: datetime | None = None,
) -> int:
    """Delete spam review rows whose audit retention deadline has passed."""
    cleanup_at = now or datetime.now(timezone.utc)
    return await review_repository.delete_reviews_due_for_audit_retention(cleanup_at)


async def run_anti_spam_background_jobs(
    *,
    bot: Any | None = None,
    moderation: SpamModerationPort | None = None,
    vote_repository: SpamVoteLifecycleRepository | None = None,
    review_repository: Any | None = None,
    check_interval_seconds: int | None = None,
    audit_sink: AuditSink | None = None,
) -> None:
    """Run vote lifecycle and audit cleanup jobs until cancelled."""
    moderation_port = moderation or _BotModerationPort(bot)
    if vote_repository is None:
        from src.slices.anti_spam.infrastructure.spam_vote_repository import (
            SpamVoteSessionRepository,
        )

        vote_repository = SpamVoteSessionRepository()
    if review_repository is None:
        from src.slices.anti_spam.infrastructure.spam_review_repository import (
            SpamReviewRepository,
        )

        review_repository = SpamReviewRepository()
    if check_interval_seconds is None:
        from src.config import SPAM_VOTE_CHECK_INTERVAL_SECONDS

        check_interval_seconds = SPAM_VOTE_CHECK_INTERVAL_SECONDS

    try:
        while True:
            now = datetime.now(timezone.utc)
            try:
                await run_spam_vote_lifecycle_once(
                    moderation=moderation_port,
                    vote_repository=vote_repository,
                    review_repository=review_repository,
                    now=now,
                    audit_sink=audit_sink,
                )
                await run_spam_audit_cleanup_once(
                    review_repository=review_repository,
                    now=now,
                )
            except Exception:
                logger.exception("Anti-spam background job tick failed")
            await asyncio.sleep(check_interval_seconds)
    except asyncio.CancelledError:
        logger.info("Anti-spam background jobs stopped")
        raise


async def _apply_lifecycle_actions(
    *,
    moderation: SpamModerationPort,
    session: Any,
    review_repository: Any | None,
    created_at: datetime,
) -> tuple[Any, tuple[AuditEvent, ...]]:
    events: list[AuditEvent] = []
    results: list[ModerationActionResult] = []

    if session.target_message.voting_message_id is not None:
        delete_vote = await moderation.delete_message(
            session.target_message.telegram_chat_id,
            session.target_message.voting_message_id,
        )
        results.append(delete_vote)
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

    if session.status == "expired":
        return _finalize_session(session, results), tuple(events)

    if session.status == "resolved_not_spam":
        apology_result = await moderation.send_public_message(
            chat_id=session.target_message.telegram_chat_id,
            text=NOT_SPAM_APOLOGY,
            reply_to_message_id=session.target_message.telegram_message_id,
        )
        results.append(apology_result)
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
        return _finalize_session(session, results), tuple(events)

    delete_reviewed = await moderation.delete_message(
        session.target_message.telegram_chat_id,
        session.target_message.telegram_message_id,
    )
    results.append(delete_reviewed)
    events.append(
        _action_event(
            session,
            created_at=created_at,
            action="delete_reviewed_message",
            status=_moderation_status(delete_reviewed),
            error_code=_error_code(delete_reviewed),
        )
    )

    ban_author = await moderation.ban_chat_member(
        session.target_message.telegram_chat_id,
        session.author.telegram_user_id,
    )
    results.append(ban_author)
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

    if any(result.status == "failed_missing_permissions" for result in results):
        warning = await _missing_permission_warning(
            session=session,
            review_repository=review_repository,
        )
        warning_result = await moderation.send_public_message(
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
        if review_repository is not None and hasattr(
            review_repository, "record_missing_permission_failure"
        ):
            await review_repository.record_missing_permission_failure(
                _review_key(session),
            )

    return _finalize_session(session, results), tuple(events)


async def _missing_permission_warning(
    *,
    session: Any,
    review_repository: Any | None,
) -> str:
    review = None
    if review_repository is not None and hasattr(review_repository, "get_review"):
        review = await review_repository.get_review(_review_key(session))
    spam_probability = getattr(review, "spam_probability", None)
    if spam_probability is None:
        spam_probability = 0.0
    author = getattr(review, "author", None)
    return missing_permission_warning(
        display_name=_display_name_for_author(
            telegram_user_id=session.author.telegram_user_id,
            username=getattr(author, "username", None),
            full_name=getattr(author, "full_name", None)
            or session.author.display_name,
        ),
        probability=round(spam_probability * 100),
    )


def _display_name_for_author(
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
    if telegram_user_id is not None:
        return str(telegram_user_id)
    return "unknown"


def _emit(audit_sink: AuditSink | None, event: AuditEvent) -> None:
    if audit_sink is not None:
        audit_sink(event)
    else:
        log_audit_event(logger, event)


class _BotModerationPort:
    def __init__(self, bot: Any | None) -> None:
        if bot is None:
            raise ValueError("bot or moderation must be provided")
        self.bot = bot

    async def delete_message(
        self,
        chat_id: int,
        message_id: int,
    ) -> ModerationActionResult:
        try:
            await self.bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception as exc:  # noqa: BLE001 - bot client types vary.
            return _map_provider_error(exc, already_satisfied_on_missing_message=True)
        return ModerationActionResult(status="ok")

    async def ban_chat_member(
        self,
        chat_id: int,
        user_id: int,
    ) -> ModerationActionResult:
        try:
            await self.bot.ban_chat_member(
                chat_id=chat_id,
                user_id=user_id,
                until_date=None,
            )
        except Exception as exc:  # noqa: BLE001 - bot client types vary.
            return _map_provider_error(exc)
        return ModerationActionResult(status="ok")

    async def send_public_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_to_message_id: int | None = None,
    ) -> ModerationActionResult:
        try:
            kwargs: dict[str, int] = {}
            if reply_to_message_id is not None:
                kwargs["reply_to_message_id"] = reply_to_message_id
            await self.bot.send_message(chat_id, text, **kwargs)
        except Exception as exc:  # noqa: BLE001 - bot client types vary.
            return ModerationActionResult(status="failed_provider_error", error=str(exc))
        return ModerationActionResult(status="ok")


def _map_provider_error(
    exc: Exception,
    *,
    already_satisfied_on_missing_message: bool = False,
) -> ModerationActionResult:
    message = str(exc)
    normalized = message.casefold()
    if already_satisfied_on_missing_message and _is_missing_message_error(normalized):
        return ModerationActionResult(status="already_satisfied", error=message)
    if _is_missing_permission_error(normalized):
        return ModerationActionResult(
            status="failed_missing_permissions",
            error=message,
        )
    return ModerationActionResult(status="failed_provider_error", error=message)


def _is_missing_message_error(message: str) -> bool:
    return any(
        marker in message
        for marker in (
            "message to delete not found",
            "message not found",
            "message_id_invalid",
        )
    )


def _is_missing_permission_error(message: str) -> bool:
    return any(
        marker in message
        for marker in (
            "not enough rights",
            "not enough permissions",
            "bot is not an administrator",
            "have no rights",
            "can't remove chat owner",
            "user is an administrator",
            "message can't be deleted",
        )
    )


__all__ = [
    "AuditEvent",
    "ModerationActionResult",
    "SpamModerationPort",
    "SpamVoteLifecycleRunResult",
    "run_anti_spam_background_jobs",
    "run_spam_audit_cleanup_once",
    "run_spam_vote_lifecycle_once",
]
