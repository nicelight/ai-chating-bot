"""Handler-level integration for L1.1 reputation and anti-spam flows."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import inspect
import logging
import os
from typing import Any, Awaitable, Callable

from src.contracts import (
    GroupMemberState,
    ParticipantReputation,
    ProfanityAssessment,
    SpamClassifierReview,
    SpamReview,
    SpamReviewAuthor,
    TelegramGroupOwner,
    TelegramMessageRef,
)
from src.infrastructure.telegram.message_sender import send_text_in_chunks
from src.infrastructure.telegram.moderation import (
    TelegramModerationResult,
    delete_message,
    mute_chat_member_until,
    permanently_ban_chat_member,
)
from src.infrastructure.telegram.actors import (
    is_group_anonymous_bot_user,
    reputation_reaction_actor_user_id,
)
from src.infrastructure.telegram.spam_voting import create_spam_vote_keyboard
from src.handlers.anti_spam.audit_events import (
    AuditEvent,
    AuditSink,
    NoopAuditSink as _NoopAuditSink,
    action_event_from_moderation as _action_event_from_moderation,
    emit as _emit,
    moderation_action_event as _moderation_action_event,
    moderation_status as _moderation_status,
    review_outcome as _review_outcome,
    spam_action_event as _spam_action_event,
    spam_review_event as _spam_review_event,
    spam_vote_event as _spam_vote_event,
)
from src.slices.admin_control.application.admin_policy import status_has_admin_rights
from src.slices.anti_spam.application.policy_decisions import (
    AntiSpamDecisionInput,
    SpamAuthorDisplay,
    SpamReviewThresholds,
    build_auto_ban_warning,
    build_missing_permission_warning,
    build_voting_warning,
    decide_spam_review,
    display_name_for_author,
    evaluate_eligibility,
    with_missing_permission,
)
from src.slices.anti_spam.application.spam_vote_sessions import (
    StartSpamVoteSessionCommand,
    start_spam_vote_session,
)
from src.slices.anti_spam.application.spam_resolution_actions import (
    serialize_spam_vote_operation,
)
from src.slices.anti_spam.domain.policy import RecentMessageObservation
from src.slices.anti_spam.domain.profanity import assess_deterministic_profanity
from src.slices.participant_reputation.application.reputation_service import (
    ManualKarmaAdjustmentCommand,
    ParticipantReputationStore,
    ProfanityPenaltyCommand,
    ReactionThankYouCommand,
    ReplyThankYouCommand,
    ReputationEvent,
    ReputationProcessingResult,
    process_manual_karma_adjustment,
    process_profanity_penalty,
    process_reaction_reputation,
    process_reply_thanks,
)
from src.slices.participant_reputation.domain.reputation_policy import (
    build_profanity_penalty_event_key,
    build_reaction_reputation_event_key,
    build_reputation_event_key,
    is_thank_you_text,
    normalize_reputation_reaction_emoji,
)

logger = logging.getLogger(__name__)
ReputationState = GroupMemberState | ParticipantReputation

Classifier = Callable[..., Awaitable[Any]]
PROFANITY_CONFIDENCE_THRESHOLD = 0.85
PROFANITY_WARNING_WITH_RULES_TEMPLATE = (
    "{display_name}, я ограничил отправку сообщений на 24 часа из-за ненормативной лексики.\n\n"
    "У нас так не принято: придерживаемся спокойной и уважительной культуры общения.\n"
    "Правила группы: {rules_url}"
)
PROFANITY_WARNING_TEMPLATE = (
    "{display_name}, я ограничил отправку сообщений на 24 часа из-за ненормативной лексики.\n\n"
    "У нас так не принято: придерживаемся спокойной и уважительной культуры общения."
)
PROFANITY_MISSING_PERMISSION_WARNING_TEMPLATE = (
    "{display_name}, сообщение нарушает правило уважительного общения, "
    "но я не могу выдать мут: недостаточно прав."
)


@dataclass(frozen=True)
class ReputationIntegrationResult:
    processed: bool
    event: ReputationEvent | None = None
    reputation: ReputationState | None = None


@dataclass(frozen=True)
class SpamReviewIntegrationResult:
    review: SpamReview | None
    events: tuple[AuditEvent, ...]
    stopped_message_flow: bool = False


@dataclass(frozen=True)
class ManualSpamReportVoteResult:
    vote_session: Any | None
    events: tuple[AuditEvent, ...]
    visible_reply: str | None = None


@dataclass(frozen=True)
class _DeterministicSpamClassifierOutput:
    spam_probability: float
    confidence: float
    category: str
    short_reason: str
    profanity: None = None


@dataclass(frozen=True)
class _DeterministicSpamClassifierResult:
    classifier_provider: str
    model: str
    fallback_to_primary_model: None
    output: _DeterministicSpamClassifierOutput
    error_code: None = None

    @property
    def succeeded(self) -> bool:
        return True


class _ReputationStoreSnapshot(ParticipantReputationStore):
    def __init__(
        self,
        *,
        has_event: bool,
        reputation: ReputationState | None,
    ) -> None:
        self._has_event = has_event
        self._reputation = reputation
        self.saved_reputation: ReputationState | None = None
        self.saved_event: ReputationEvent | None = None

    def has_reputation_event(self, event_key: str) -> bool:
        del event_key
        return self._has_event

    def get_participant_reputation(
        self, telegram_user_id: int
    ) -> ReputationState | None:
        del telegram_user_id
        return self.saved_reputation or self._reputation

    def save_participant_reputation(
        self, reputation: ReputationState
    ) -> ReputationState:
        self.saved_reputation = reputation
        return reputation

    def save_reputation_event(self, event: ReputationEvent) -> None:
        self.saved_event = event


class _SingleSessionStore:
    def __init__(self) -> None:
        self.session = None

    def get_vote_session(self, vote_session_key: str):
        if self.session and self.session.vote_session_key == vote_session_key:
            return self.session
        return None

    def save_vote_session(self, session):
        self.session = session
        return session


async def _save_reputation_result(
    repo: Any,
    result: ReputationProcessingResult,
    saved_reputation: ReputationState | None,
    *,
    actor_is_admin: bool = False,
) -> tuple[ReputationEvent, ReputationState | None]:
    if result.event is None:
        raise ValueError("reputation event is required")

    atomic_save = getattr(repo, "record_reputation_event_and_increment", None)
    if result.event.karma_delta != 0 and callable(atomic_save):
        from src.slices.participant_reputation.application.reputation_service import ReputationInfluenceRejected
        try:
            if actor_is_admin:
                inserted, reputation = await atomic_save(result.event, saved_reputation, actor_is_admin=True)
            else:
                inserted, reputation = await atomic_save(result.event, saved_reputation)
        except ReputationInfluenceRejected as exc:
            logger.info("Reputation influence rejected actor=%s target=%s chat=%s reason=%s",
                        result.event.actor_user_id, result.event.target_user_id,
                        result.event.telegram_chat_id, str(exc))
            event = replace(result.event, outcome="influence_rejected", karma_delta=0)
            reputation = await repo.get_participant_reputation(result.event.target_user_id)
            return event, reputation
        if not inserted:
            event = replace(result.event, outcome="duplicate_event", karma_delta=0)
            return event, reputation
        return result.event, reputation

    if result.event.karma_delta != 0:
        if saved_reputation is not None:
            await repo.save_participant_reputation(saved_reputation)
        await repo.save_reputation_event(result.event)
    return result.event, result.reputation


async def process_reputation_signal(
    message: Any,
    *,
    conversation_mode_active: bool,
    actor_is_admin: bool = False,
    repository: Any | None = None,
    now: datetime | None = None,
    audit_sink: AuditSink | None = None,
) -> ReputationIntegrationResult:
    """Process reply-based thanks for the replied-to user when conversation is active."""
    command = _build_reputation_command(message, conversation_mode_active)
    if command is None:
        logger.debug(
            "Reputation reply signal skipped reason=%s chat_id=%s msg_id=%s actor_user_id=%s replied_message_id=%s replied_author_user_id=%s replied_sender_chat_id=%s",
            _reply_reputation_skip_reason(message, conversation_mode_active),
            getattr(getattr(message, "chat", None), "id", None),
            getattr(message, "message_id", None),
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
        )
        return ReputationIntegrationResult(processed=False)

    if repository is None:
        from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
            GroupMemberStateRepository,
        )

        repo = GroupMemberStateRepository(telegram_chat_id=command.telegram_chat_id)
    else:
        repo = repository
    event_key = build_reputation_event_key(
        command.telegram_chat_id,
        command.telegram_message_id,
    )
    has_event = await repo.has_reputation_event(event_key)
    existing = None
    if command.replied_author_user_id is not None:
        existing = await repo.get_participant_reputation(command.replied_author_user_id)

    store = _ReputationStoreSnapshot(has_event=has_event, reputation=existing)
    result = process_reply_thanks(command, store, now=now)
    if result.event is None:
        logger.debug(
            "Reputation reply signal skipped reason=policy_ineligible chat_id=%s msg_id=%s actor_user_id=%s replied_author_user_id=%s",
            command.telegram_chat_id,
            command.telegram_message_id,
            command.actor_user_id,
            command.replied_author_user_id,
        )
        return ReputationIntegrationResult(processed=False)

    event, reputation = await _save_reputation_result(
        repo,
        result,
        store.saved_reputation,
        actor_is_admin=actor_is_admin,
    )
    logger.debug(
        "Reputation reply signal saved chat_id=%s msg_id=%s actor_user_id=%s target_user_id=%s outcome=%s karma=%s",
        command.telegram_chat_id,
        command.telegram_message_id,
        command.actor_user_id,
        command.replied_author_user_id,
        event.outcome,
        getattr(reputation, "karma", None),
    )

    _emit(audit_sink, event.to_payload())
    return ReputationIntegrationResult(
        processed=True,
        event=event,
        reputation=reputation,
    )


async def process_reaction_reputation_signal(
    reaction_update: Any,
    *,
    target_author_user_id: int | None,
    conversation_mode_active: bool,
    actor_is_admin: bool = False,
    actor_is_group_actor: bool = False,
    repository: Any | None = None,
    now: datetime | None = None,
    audit_sink: AuditSink | None = None,
) -> ReputationIntegrationResult:
    """Process a newly added supported reputation reaction for the message author."""
    command = _build_reaction_reputation_command(
        reaction_update,
        target_author_user_id=target_author_user_id,
        conversation_mode_active=conversation_mode_active,
    )
    if command is None:
        logger.debug(
            "Reputation reaction signal skipped reason=%s chat_id=%s msg_id=%s actor_user_id=%s target_user_id=%s",
            _reaction_reputation_skip_reason(
                reaction_update,
                target_author_user_id=target_author_user_id,
                conversation_mode_active=conversation_mode_active,
            ),
            getattr(getattr(reaction_update, "chat", None), "id", None),
            getattr(reaction_update, "message_id", None),
            getattr(getattr(reaction_update, "user", None), "id", None),
            target_author_user_id,
        )
        return ReputationIntegrationResult(processed=False)

    if repository is None:
        from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
            GroupMemberStateRepository,
        )

        repo = GroupMemberStateRepository(telegram_chat_id=command.telegram_chat_id)
    else:
        repo = repository
    reaction_signal = normalize_reputation_reaction_emoji(command.emoji)
    if reaction_signal is None:
        return ReputationIntegrationResult(processed=False)
    event_key = build_reaction_reputation_event_key(
        command.telegram_chat_id,
        command.telegram_message_id,
        command.actor_user_id,
        reaction_signal,
    )
    has_event = await repo.has_reputation_event(event_key)
    existing = None
    if command.target_author_user_id is not None:
        existing = await repo.get_participant_reputation(command.target_author_user_id)
    actor_existing = None
    if command.actor_user_id > 0:
        actor_existing = await repo.get_participant_reputation(command.actor_user_id)
    command = replace(
        command,
        actor_current_karma=getattr(actor_existing, "karma", 0),
        actor_is_admin=actor_is_admin,
        actor_is_group_actor=(
            actor_is_group_actor or _reaction_update_has_group_actor(reaction_update)
        ),
    )

    store = _ReputationStoreSnapshot(has_event=has_event, reputation=existing)
    result = process_reaction_reputation(command, store, now=now)
    if result.event is None:
        logger.debug(
            "Reputation reaction signal skipped reason=policy_ineligible chat_id=%s msg_id=%s actor_user_id=%s target_user_id=%s emoji=%s",
            command.telegram_chat_id,
            command.telegram_message_id,
            command.actor_user_id,
            command.target_author_user_id,
            command.emoji,
        )
        return ReputationIntegrationResult(processed=False)

    event, reputation = await _save_reputation_result(
        repo,
        result,
        store.saved_reputation,
        actor_is_admin=command.actor_is_admin or command.actor_is_group_actor,
    )
    logger.debug(
        "Reputation reaction signal saved chat_id=%s msg_id=%s actor_user_id=%s target_user_id=%s outcome=%s karma=%s",
        command.telegram_chat_id,
        command.telegram_message_id,
        command.actor_user_id,
        command.target_author_user_id,
        event.outcome,
        getattr(reputation, "karma", None),
    )

    _emit(audit_sink, event.to_payload())
    return ReputationIntegrationResult(
        processed=True,
        event=event,
        reputation=reputation,
    )


async def process_manual_karma_adjustment_signal(
    *,
    telegram_chat_id: int,
    command_message_id: int,
    actor_user_id: int,
    target_user_id: int | None,
    replied_message_id: int | None,
    karma_delta: int,
    repository: Any | None = None,
    now: datetime | None = None,
    audit_sink: AuditSink | None = None,
) -> ReputationIntegrationResult:
    """Process an admin manual karma adjustment command."""
    command = ManualKarmaAdjustmentCommand(
        telegram_chat_id=telegram_chat_id,
        telegram_message_id=command_message_id,
        actor_user_id=actor_user_id,
        target_user_id=target_user_id,
        replied_message_id=replied_message_id,
        karma_delta=karma_delta,
    )

    if repository is None:
        from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
            GroupMemberStateRepository,
        )

        repo = GroupMemberStateRepository(telegram_chat_id=command.telegram_chat_id)
    else:
        repo = repository

    from src.slices.participant_reputation.domain.reputation_policy import (
        build_manual_karma_adjustment_event_key,
    )

    event_key = build_manual_karma_adjustment_event_key(
        command.telegram_chat_id,
        command.telegram_message_id,
    )
    has_event = await repo.has_reputation_event(event_key)
    existing = None
    if command.target_user_id is not None:
        existing = await repo.get_participant_reputation(command.target_user_id)

    store = _ReputationStoreSnapshot(has_event=has_event, reputation=existing)
    result = process_manual_karma_adjustment(command, store, now=now)
    if result.event is None:
        logger.debug(
            "Manual karma adjustment skipped chat_id=%s msg_id=%s actor_user_id=%s target_user_id=%s delta=%s",
            command.telegram_chat_id,
            command.telegram_message_id,
            command.actor_user_id,
            command.target_user_id,
            command.karma_delta,
        )
        return ReputationIntegrationResult(processed=False)

    event, reputation = await _save_reputation_result(
        repo,
        result,
        store.saved_reputation,
        actor_is_admin=True,
    )
    logger.debug(
        "Manual karma adjustment saved chat_id=%s msg_id=%s actor_user_id=%s target_user_id=%s outcome=%s karma=%s",
        command.telegram_chat_id,
        command.telegram_message_id,
        command.actor_user_id,
        command.target_user_id,
        event.outcome,
        getattr(reputation, "karma", None),
    )

    _emit(audit_sink, event.to_payload())
    return ReputationIntegrationResult(
        processed=True,
        event=event,
        reputation=reputation,
    )


async def process_profanity_penalty_signal(
    *,
    telegram_chat_id: int,
    message_id: int,
    target_user_id: int | None,
    conversation_mode_active: bool,
    repository: Any | None = None,
    now: datetime | None = None,
    audit_sink: AuditSink | None = None,
) -> ReputationIntegrationResult:
    """Process the global -1 karma penalty for an actionable profanity signal."""
    command = ProfanityPenaltyCommand(
        conversation_mode_active=conversation_mode_active,
        telegram_chat_id=telegram_chat_id,
        telegram_message_id=message_id,
        target_user_id=target_user_id,
    )
    if repository is None:
        from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
            GroupMemberStateRepository,
        )

        repo = GroupMemberStateRepository(telegram_chat_id=command.telegram_chat_id)
    else:
        repo = repository

    event_key = build_profanity_penalty_event_key(telegram_chat_id, message_id)
    has_event = await repo.has_reputation_event(event_key)
    existing = None
    if target_user_id is not None:
        existing = await repo.get_participant_reputation(target_user_id)

    store = _ReputationStoreSnapshot(has_event=has_event, reputation=existing)
    result = process_profanity_penalty(command, store, now=now)
    if result.event is None:
        return ReputationIntegrationResult(processed=False)

    event, reputation = await _save_reputation_result(
        repo,
        result,
        store.saved_reputation,
    )
    _emit(audit_sink, event.to_payload())
    return ReputationIntegrationResult(
        processed=True,
        event=event,
        reputation=reputation,
    )


async def review_message_for_spam(
    message: Any,
    bot: Any,
    *,
    conversation_mode_active: bool,
    recent_messages: tuple[RecentMessageObservation, ...] = (),
    reputation_repository: Any | None = None,
    review_repository: Any | None = None,
    vote_repository: Any | None = None,
    classifier: Classifier | None = None,
    is_admin: bool = False,
    auto_ban_report_enabled: bool = True,
    moderation_censure_enabled: bool = True,
    moderation_rules_message_url: str | None = None,
    spam_review_thresholds: SpamReviewThresholds | None = None,
    now: datetime | None = None,
    audit_sink: AuditSink | None = None,
) -> SpamReviewIntegrationResult:
    """Review one Telegram group message through the L1.1 anti-spam policy."""
    message_text = _message_text(message)
    if not message_text.strip():
        return SpamReviewIntegrationResult(review=None, events=())

    observed_at = now or datetime.now(timezone.utc)
    author = _spam_review_author(message)
    author_user_id = author.telegram_user_id
    is_bot_author = _is_bot_author(message)
    if author.sender_chat_id is not None:
        author_user_id = None
        is_bot_author = False
        author = replace(author, telegram_user_id=None, username=None, full_name=None)
    if reputation_repository is None:
        from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
            GroupMemberStateRepository,
        )

        reputation_repo = GroupMemberStateRepository(telegram_chat_id=message.chat.id)
    else:
        reputation_repo = reputation_repository
    karma = 0
    group_member_state: GroupMemberState | None = None
    if author_user_id is not None:
        reputation = await reputation_repo.get_participant_reputation(author_user_id)
        if isinstance(reputation, GroupMemberState):
            group_member_state = reputation
        karma = reputation.karma if reputation else 0
    author = replace(author, karma_at_review=karma)

    eligibility = evaluate_eligibility(
        AntiSpamDecisionInput(
            conversation_mode_active=conversation_mode_active,
            is_admin=is_admin,
            is_bot=is_bot_author,
            karma=karma,
            message_text=message_text,
            observed_at=observed_at,
            telegram_user_id=author_user_id,
            recent_messages=recent_messages,
            member_first_seen_at=(
                group_member_state.first_seen_at if group_member_state else None
            ),
            member_message_count=(
                group_member_state.message_count if group_member_state else None
            ),
            member_was_seen_in_spam=(
                group_member_state.was_seen_in_spam if group_member_state else None
            ),
        )
    )
    logger.debug(
        "Anti-spam eligibility chat_id=%s msg_id=%s author_user_id=%s sender_chat_id=%s karma=%s gate=%s checked=%s signals=%s text_len=%s",
        getattr(getattr(message, "chat", None), "id", None),
        getattr(message, "message_id", None),
        author_user_id,
        author.sender_chat_id,
        karma,
        eligibility.karma_gate,
        eligibility.checked,
        eligibility.high_risk_signals,
        len(message_text),
    )
    profanity = (
        assess_deterministic_profanity(message_text)
        if _should_assess_profanity(author, eligibility)
        else None
    )

    classifier_result: Any | None = None
    decision = None
    thresholds = spam_review_thresholds or _spam_review_thresholds()
    if eligibility.checked:
        if _has_mostly_non_cyrillic_latin_signal(eligibility.high_risk_signals):
            classifier_result = _mostly_non_cyrillic_latin_spam_result()
        else:
            if classifier is None:
                from src.slices.anti_spam.infrastructure.spam_classifier import (
                    classify_spam_message as classifier_fn,
                )
            else:
                classifier_fn = classifier
            classifier_result = await classifier_fn(
                message_text=message_text,
                group_name=_group_name(message),
            )
        logger.debug(
            "Anti-spam classifier result chat_id=%s msg_id=%s succeeded=%s model=%s probability=%s error_code=%s",
            getattr(getattr(message, "chat", None), "id", None),
            getattr(message, "message_id", None),
            getattr(classifier_result, "succeeded", None),
            getattr(classifier_result, "model", None),
            getattr(getattr(classifier_result, "output", None), "spam_probability", None),
            getattr(classifier_result, "error_code", None),
        )
        if not classifier_result.succeeded:
            review = _build_spam_review(
                message=message,
                created_at=observed_at,
                author=author,
                message_text=message_text,
                eligibility=eligibility,
                classifier_result=classifier_result,
                profanity=profanity,
                verdict="classifier_failed",
                recommended_action="none",
                action_status="failed_provider_error",
            )
            decision = None
        else:
            assert classifier_result.output is not None
            decision = decide_spam_review(
                eligibility=eligibility,
                spam_probability=classifier_result.output.spam_probability,
                karma=karma,
                thresholds=thresholds,
            )

    else:
        decision = decide_spam_review(
            eligibility=eligibility,
            spam_probability=None,
            karma=karma,
            thresholds=thresholds,
        )

    if decision is not None:
        review = _build_spam_review(
            message=message,
            created_at=observed_at,
            author=author,
            message_text=message_text,
            eligibility=eligibility,
            classifier_result=classifier_result,
            profanity=profanity,
            verdict=decision.verdict,
            recommended_action=decision.recommended_action,
            action_status=decision.action_status,
        )

    events: list[AuditEvent] = []
    stopped_message_flow = False
    if review_repository is None:
        from src.slices.anti_spam.infrastructure.spam_review_repository import (
            SpamReviewRepository,
        )

        review_repo = SpamReviewRepository()
    else:
        review_repo = review_repository

    if decision is not None and decision.recommended_action == "warn_and_vote":
        stopped_message_flow = True
        review, vote_events = await _start_vote_flow(
            bot=bot,
            message=message,
            review=review,
            vote_repository=vote_repository or _default_vote_repository(),
            created_at=observed_at,
            audit_sink=audit_sink,
        )
        events.extend(vote_events)
    elif decision is not None and decision.recommended_action == "delete_and_ban":
        review, action_events = await _apply_auto_ban_flow(
            bot=bot,
            message=message,
            review=review,
            created_at=observed_at,
            report_enabled=auto_ban_report_enabled,
            audit_sink=audit_sink,
        )
        events.extend(action_events)
        stopped_message_flow = True

    spam_auto_ban_applied = (
        review.recommended_action == "delete_and_ban"
        and review.action_status == "succeeded"
    )
    if spam_auto_ban_applied and review.author.telegram_user_id is not None:
        mark_seen_in_spam = getattr(reputation_repo, "mark_seen_in_spam", None)
        if callable(mark_seen_in_spam):
            await mark_seen_in_spam(
                telegram_chat_id=message.chat.id,
                telegram_user_id=review.author.telegram_user_id,
                observed_at=observed_at,
            )
    if moderation_censure_enabled and _is_actionable_profanity(review):
        review, profanity_events = await _apply_profanity_flow(
            bot=bot,
            message=message,
            review=review,
            repository=reputation_repo,
            created_at=observed_at,
            moderation_rules_message_url=moderation_rules_message_url,
            spam_auto_ban_applied=spam_auto_ban_applied,
            auto_ban_warning_already_sent=_has_successful_auto_ban_warning(events),
            audit_sink=audit_sink,
        )
        events.extend(profanity_events)

    saved_review = await review_repo.save_review(review)
    outcome = _review_outcome(saved_review)
    review_event = _spam_review_event(saved_review, outcome=outcome)
    events.insert(0, review_event)
    _emit(audit_sink, review_event)
    return SpamReviewIntegrationResult(
        review=saved_review,
        events=tuple(events),
        stopped_message_flow=stopped_message_flow,
    )


async def start_manual_report_vote_session(
    report_message: Any,
    bot: Any,
    *,
    vote_repository: Any | None = None,
    now: datetime | None = None,
    audit_sink: AuditSink | None = None,
) -> ManualSpamReportVoteResult:
    """Start a standard spam vote for the message replied to by /report."""
    target_message = getattr(report_message, "reply_to_message", None)
    if target_message is None:
        return ManualSpamReportVoteResult(vote_session=None, events=())

    if not await _is_eligible_manual_report_vote(
        report_message=report_message,
        target_message=target_message,
        bot=bot,
    ):
        return ManualSpamReportVoteResult(vote_session=None, events=())

    created_at = now or datetime.now(timezone.utc)
    reporter = _spam_review_author(report_message)
    target_author = _spam_review_author(target_message)
    warning = _build_manual_report_voting_warning(
        reporter=reporter,
        target_author=target_author,
    )
    result = await _start_vote_session_with_warning(
        bot=bot,
        message=target_message,
        vote_repository=vote_repository or _default_vote_repository(),
        created_at=created_at,
        warning=warning,
        author_telegram_user_id=target_author.telegram_user_id,
        author_display_name=target_author.display_name,
        audit_sink=audit_sink,
    )
    return ManualSpamReportVoteResult(
        vote_session=result.session,
        events=tuple(result.events),
        visible_reply=warning if result.action_status != "failed_provider_error" else None,
    )


async def record_group_member_message(
    message: Any,
    *,
    is_admin: bool = False,
    observed_at: datetime | None = None,
    repository: Any | None = None,
) -> GroupMemberState | None:
    """Create or update GroupMemberState for one normal user-authored group message."""
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    user = getattr(message, "from_user", None)
    user_id = getattr(user, "id", None)
    if (
        not isinstance(chat_id, int)
        or not isinstance(user_id, int)
        or user_id < 1
        or getattr(message, "sender_chat", None) is not None
    ):
        return None

    repo = repository
    if repo is None:
        from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
            GroupMemberStateRepository,
        )

        repo = GroupMemberStateRepository()
    ensure = getattr(repo, "ensure_group_member_state", None)
    if not callable(ensure):
        return None
    return await ensure(
        telegram_chat_id=chat_id,
        telegram_user_id=user_id,
        observed_at=observed_at or datetime.now(timezone.utc),
        display_name=_telegram_user_display_name(user),
        is_admin=is_admin,
        increment_message_count=True,
    )


def recent_observations_from_history(
    history: list[dict[str, Any]],
    *,
    now: datetime,
) -> tuple[RecentMessageObservation, ...]:
    """Build timestamped recent-message observations from FSM history metadata."""
    observations: list[RecentMessageObservation] = []
    for entry in history:
        author_id = entry.get("author_id")
        raw_text = entry.get("raw_text")
        observed_at = entry.get("observed_at")
        if not isinstance(author_id, int) or not isinstance(raw_text, str):
            continue
        try:
            parsed_observed_at = datetime.fromisoformat(str(observed_at))
        except (TypeError, ValueError):
            continue
        if parsed_observed_at.tzinfo is None:
            parsed_observed_at = parsed_observed_at.replace(tzinfo=timezone.utc)
        if now - parsed_observed_at > timedelta(minutes=10):
            continue
        message_id = entry.get("message_id")
        observations.append(
            RecentMessageObservation(
                telegram_user_id=author_id,
                text=raw_text,
                observed_at=parsed_observed_at,
                telegram_message_id=message_id if isinstance(message_id, int) else None,
            )
        )
    return tuple(observations)


def attach_message_observation_metadata(
    entries: list[dict[str, Any]],
    *,
    message_id: int,
    raw_text: str,
    observed_at: datetime,
) -> None:
    """Attach non-prompt metadata used by anti-spam repeat detection."""
    for entry in entries:
        if entry.get("message_id") == message_id and entry.get("role") == "user":
            entry["raw_text"] = raw_text
            entry["observed_at"] = observed_at.isoformat()


def reaction_update_adds_thumbs_up(reaction_update: Any) -> bool:
    """Return True when a Telegram reaction update newly adds a thumbs-up emoji."""
    return (
        _first_added_reputation_reaction(
            getattr(reaction_update, "old_reaction", ()),
            getattr(reaction_update, "new_reaction", ()),
        )[0]
        == "thumbs_up"
    )


def reaction_update_adds_reputation_reaction(reaction_update: Any) -> bool:
    """Return True when a Telegram reaction update newly adds a supported reputation emoji."""
    return (
        _first_added_reputation_reaction(
            getattr(reaction_update, "old_reaction", ()),
            getattr(reaction_update, "new_reaction", ()),
        )[0]
        is not None
    )


def _reaction_update_has_group_actor(reaction_update: Any) -> bool:
    actor_chat = getattr(reaction_update, "actor_chat", None)
    actor_chat_id = getattr(actor_chat, "id", None)
    chat = getattr(reaction_update, "chat", None)
    return isinstance(actor_chat_id, int) and actor_chat_id == getattr(chat, "id", None)


def _build_reputation_command(
    message: Any,
    conversation_mode_active: bool,
) -> ReplyThankYouCommand | None:
    actor = getattr(message, "from_user", None)
    reply = getattr(message, "reply_to_message", None)
    replied_author = getattr(reply, "from_user", None) if reply else None
    if actor is None or replied_author is None:
        return None
    if (
        getattr(actor, "is_bot", False)
        and getattr(message, "sender_chat", None) is None
    ) or getattr(replied_author, "is_bot", False):
        return None
    return ReplyThankYouCommand(
        conversation_mode_active=conversation_mode_active,
        telegram_chat_id=message.chat.id,
        telegram_message_id=message.message_id,
        actor_user_id=actor.id,
        text=_message_text(message),
        replied_message_id=getattr(reply, "message_id", None),
        replied_author_user_id=replied_author.id,
    )


def _reply_reputation_skip_reason(
    message: Any,
    conversation_mode_active: bool,
) -> str:
    if not conversation_mode_active:
        return "conversation_inactive"
    actor = getattr(message, "from_user", None)
    if actor is None:
        return "missing_actor_user"
    if getattr(actor, "is_bot", False) and getattr(message, "sender_chat", None) is None:
        return "actor_is_bot"
    reply = getattr(message, "reply_to_message", None)
    if reply is None:
        return "not_a_reply"
    replied_author = getattr(reply, "from_user", None)
    if replied_author is None:
        if getattr(reply, "sender_chat", None) is not None:
            return "target_is_sender_chat"
        return "missing_replied_author"
    if getattr(replied_author, "is_bot", False):
        return "target_is_bot"
    replied_message_id = getattr(reply, "message_id", None)
    if not isinstance(replied_message_id, int) or replied_message_id < 1:
        return "invalid_replied_message_id"
    text = _message_text(message)
    if not is_thank_you_text(text):
        return "not_thank_you"
    return "unknown"


def _build_reaction_reputation_command(
    reaction_update: Any,
    *,
    target_author_user_id: int | None,
    conversation_mode_active: bool,
) -> ReactionThankYouCommand | None:
    actor_user_id = reputation_reaction_actor_user_id(reaction_update)
    if actor_user_id is None:
        return None
    reaction_signal, added_emoji = _first_added_reputation_reaction(
        getattr(reaction_update, "old_reaction", ()),
        getattr(reaction_update, "new_reaction", ()),
    )
    if reaction_signal is None or added_emoji is None:
        return None
    chat = getattr(reaction_update, "chat", None)
    chat_id = getattr(chat, "id", None)
    message_id = getattr(reaction_update, "message_id", None)
    if not isinstance(chat_id, int) or not isinstance(message_id, int):
        return None
    return ReactionThankYouCommand(
        conversation_mode_active=conversation_mode_active,
        telegram_chat_id=chat_id,
        telegram_message_id=message_id,
        actor_user_id=actor_user_id,
        target_author_user_id=target_author_user_id,
        emoji=added_emoji,
    )


def _reaction_reputation_skip_reason(
    reaction_update: Any,
    *,
    target_author_user_id: int | None,
    conversation_mode_active: bool,
) -> str:
    if not conversation_mode_active:
        return "conversation_inactive"
    actor_user_id = reputation_reaction_actor_user_id(reaction_update)
    if actor_user_id is None:
        actor = getattr(reaction_update, "user", None)
        if actor is None:
            return "missing_actor_user"
        if getattr(actor, "is_bot", False):
            return "actor_is_bot"
        return "invalid_actor_user_id"
    if target_author_user_id is None:
        return "missing_target_author"
    if target_author_user_id < 1:
        return "invalid_target_author"
    if (
        _first_added_reputation_reaction(
            getattr(reaction_update, "old_reaction", ()),
            getattr(reaction_update, "new_reaction", ()),
        )[0]
        is None
    ):
        return "no_new_reputation_reaction"
    chat = getattr(reaction_update, "chat", None)
    if not isinstance(getattr(chat, "id", None), int):
        return "invalid_chat_id"
    if not isinstance(getattr(reaction_update, "message_id", None), int):
        return "invalid_message_id"
    return "unknown"


def _first_added_reputation_reaction(
    old_reaction: Any,
    new_reaction: Any,
) -> tuple[str | None, str | None]:
    old_signals = {
        signal
        for emoji in _reaction_emojis(old_reaction)
        for signal in (normalize_reputation_reaction_emoji(emoji),)
        if signal is not None
    }
    for emoji in _reaction_emojis(new_reaction):
        signal = normalize_reputation_reaction_emoji(emoji)
        if signal is not None and signal not in old_signals:
            return signal, emoji
    return None, None


def _reaction_emojis(reactions: Any) -> tuple[str, ...]:
    if reactions is None:
        return ()
    emojis: list[str] = []
    for reaction in reactions:
        emoji = getattr(reaction, "emoji", None)
        if isinstance(emoji, str):
            emojis.append(emoji)
    return tuple(emojis)


def _spam_review_author(message: Any) -> SpamReviewAuthor:
    from_user = getattr(message, "from_user", None)
    sender_chat = getattr(message, "sender_chat", None)
    if is_group_anonymous_bot_user(from_user):
        chat = getattr(message, "chat", None)
        display_name = (
            getattr(sender_chat, "title", None)
            or getattr(chat, "title", None)
            or _display_name(message)
        )
        return SpamReviewAuthor(
            telegram_user_id=None,
            username=None,
            full_name=display_name,
            display_name=display_name,
            sender_chat_id=getattr(sender_chat, "id", None) or getattr(chat, "id", None),
            karma_at_review=None,
        )
    return SpamReviewAuthor(
        telegram_user_id=getattr(from_user, "id", None),
        username=getattr(from_user, "username", None),
        full_name=getattr(from_user, "full_name", None),
        display_name=_display_name(message),
        sender_chat_id=getattr(sender_chat, "id", None),
        karma_at_review=None,
    )


async def _is_eligible_manual_report_vote(
    *,
    report_message: Any,
    target_message: Any,
    bot: Any,
) -> bool:
    report_chat_id = _normal_chat_id(report_message)
    target_chat_id = _normal_chat_id(target_message)
    if (
        report_chat_id is None
        or target_chat_id is None
        or report_chat_id != target_chat_id
    ):
        return False

    if not _is_supported_group_chat(report_message):
        return False

    if not _is_eligible_manual_reporter(report_message):
        return False

    target_user_id = _manual_report_target_user_id(target_message)
    if target_user_id is None:
        return False

    target_is_admin = await _lookup_manual_report_target_is_admin(
        bot=bot,
        chat_id=report_chat_id,
        target_user_id=target_user_id,
    )
    return target_is_admin is False


def _normal_chat_id(message: Any) -> int | None:
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    return chat_id if isinstance(chat_id, int) else None


def _is_supported_group_chat(message: Any) -> bool:
    chat_type = getattr(getattr(message, "chat", None), "type", None)
    return chat_type in {"group", "supergroup"}


def _is_eligible_manual_reporter(message: Any) -> bool:
    actor = getattr(message, "from_user", None)
    if actor is None:
        return False
    if is_group_anonymous_bot_user(actor):
        return True
    actor_user_id = getattr(actor, "id", None)
    return (
        isinstance(actor_user_id, int)
        and actor_user_id > 0
        and not bool(getattr(actor, "is_bot", False))
    )


def _manual_report_target_user_id(message: Any) -> int | None:
    if getattr(message, "sender_chat", None) is not None:
        return None
    author = getattr(message, "from_user", None)
    author_user_id = getattr(author, "id", None)
    if (
        not isinstance(author_user_id, int)
        or author_user_id < 1
    ):
        return None
    return author_user_id


async def _lookup_manual_report_target_is_admin(
    *,
    bot: Any,
    chat_id: int,
    target_user_id: int,
) -> bool | None:
    get_chat_member = getattr(bot, "get_chat_member", None)
    if not callable(get_chat_member):
        logger.warning(
            "Manual report target admin check unavailable chat_id=%s target_user_id=%s",
            chat_id,
            target_user_id,
        )
        return None
    try:
        member_result = get_chat_member(chat_id, target_user_id)
        member = (
            await member_result
            if inspect.isawaitable(member_result)
            else member_result
        )
    except Exception:
        logger.exception(
            "Failed to retrieve chat member for manual report target check chat_id=%s target_user_id=%s",
            chat_id,
            target_user_id,
        )
        return None
    return status_has_admin_rights(getattr(member, "status", None))


def _build_spam_review(
    *,
    message: Any,
    created_at: datetime,
    author: SpamReviewAuthor,
    message_text: str,
    eligibility,
    classifier_result: Any | None,
    profanity: ProfanityAssessment | None,
    verdict: str,
    recommended_action: str,
    action_status: str | None,
) -> SpamReview:
    classifier_review = None
    probability = None
    confidence = None
    category = None
    short_reason = None
    classifier_error = None
    if classifier_result is not None:
        classifier_review = SpamClassifierReview(
            provider=classifier_result.classifier_provider,
            model=classifier_result.model,
            fallback_to_primary_model=classifier_result.fallback_to_primary_model,
        )
        if classifier_result.output is not None:
            probability = classifier_result.output.spam_probability
            confidence = classifier_result.output.confidence
            category = classifier_result.output.category
            short_reason = classifier_result.output.short_reason
        classifier_error = classifier_result.error_code
    elif eligibility.checked:
        classifier_review = SpamClassifierReview(
            provider="openai",
            model=_selected_spam_model(),
            fallback_to_primary_model=_spam_model_falls_back_to_primary(),
        )

    return SpamReview(
        id=f"spam-review:{message.chat.id}:{message.message_id}",
        review_key=_review_key(message.chat.id, message.message_id),
        created_at=created_at,
        owner=TelegramGroupOwner(
            telegram_chat_id=message.chat.id,
            title=_group_name(message),
        ),
        target_message=TelegramMessageRef(
            telegram_chat_id=message.chat.id,
            telegram_message_id=message.message_id,
        ),
        author=replace(author, karma_at_review=author.karma_at_review),
        message_text=message_text[:4096],
        eligibility=eligibility,
        classifier=classifier_review,
        spam_probability=probability,
        confidence=confidence,
        category=category,
        short_reason=short_reason,
        profanity=profanity,
        verdict=verdict,
        recommended_action=recommended_action,
        action_status=action_status,
        classifier_failure_error_code=classifier_error,
        audit_retention_until=created_at + timedelta(days=_audit_retention_days()),
    )


def _has_mostly_non_cyrillic_latin_signal(signals: tuple[str, ...] | None) -> bool:
    return signals is not None and "mostly_non_cyrillic_latin" in signals


def _mostly_non_cyrillic_latin_spam_result() -> _DeterministicSpamClassifierResult:
    return _DeterministicSpamClassifierResult(
        classifier_provider="deterministic_policy",
        model="mostly_non_cyrillic_latin:v1",
        fallback_to_primary_model=None,
        output=_DeterministicSpamClassifierOutput(
            spam_probability=0.95,
            confidence=1.0,
            category="unknown",
            short_reason="mostly non-cyrillic-latin text",
        ),
    )


@dataclass(frozen=True)
class _VoteSessionWarningResult:
    session: Any | None
    voting_message_id: int | None
    events: list[AuditEvent]
    action_status: str


async def _start_vote_flow(
    *,
    bot: Any,
    message: Any,
    review: SpamReview,
    vote_repository: SpamVoteSessionRepository,
    created_at: datetime,
    audit_sink: AuditSink | None,
) -> tuple[SpamReview, list[AuditEvent]]:
    assert review.spam_probability is not None
    warning = build_voting_warning(
        author=SpamAuthorDisplay(
            telegram_user_id=review.author.telegram_user_id,
            username=review.author.username,
            full_name=review.author.full_name or review.author.display_name,
        ),
        spam_probability=review.spam_probability,
    )
    result = await _start_vote_session_with_warning(
        bot=bot,
        message=message,
        vote_repository=vote_repository,
        created_at=created_at,
        warning=warning,
        author_telegram_user_id=review.author.telegram_user_id,
        author_display_name=review.author.display_name,
        audit_sink=audit_sink,
    )
    if result.action_status == "failed_provider_error":
        return replace(review, action_status="failed_provider_error"), result.events

    return (
        replace(
            review,
            target_message=TelegramMessageRef(
                telegram_chat_id=message.chat.id,
                telegram_message_id=message.message_id,
                voting_message_id=result.voting_message_id,
            ),
        ),
        result.events,
    )


@serialize_spam_vote_operation
async def _start_vote_session_with_warning(
    *,
    bot: Any,
    message: Any,
    vote_repository: Any,
    created_at: datetime,
    warning: str,
    author_telegram_user_id: int | None,
    author_display_name: str,
    audit_sink: AuditSink | None,
) -> _VoteSessionWarningResult:
    vote_session_key = _vote_session_key(message.chat.id, message.message_id)
    existing_session = await _maybe_get_vote_session(vote_repository, vote_session_key)
    if existing_session is not None:
        voting_message_id = getattr(
            getattr(existing_session, "target_message", None),
            "voting_message_id",
            None,
        )
        action_event = _spam_action_event(
            message=message,
            created_at=created_at,
            action="send_warning",
            status="already_satisfied",
        )
        vote_event = _spam_vote_event(
            vote_session_key,
            created_at=created_at,
            telegram_chat_id=message.chat.id,
            target_message_id=message.message_id,
            event_type="spam_vote_started",
            outcome="vote_already_started",
            spam_count=getattr(getattr(existing_session, "votes", None), "spam_count", 0),
            not_spam_count=getattr(
                getattr(existing_session, "votes", None),
                "not_spam_count",
                0,
            ),
        )
        _emit(audit_sink, action_event)
        _emit(audit_sink, vote_event)
        return _VoteSessionWarningResult(
            session=existing_session,
            voting_message_id=voting_message_id,
            events=[action_event, vote_event],
            action_status="already_satisfied",
        )

    if author_telegram_user_id is None:
        action_event = _spam_action_event(
            message=message,
            created_at=created_at,
            action="send_warning",
            status="failed_provider_error",
            error_code="E503_TELEGRAM_PROVIDER_ERROR",
        )
        _emit(audit_sink, action_event)
        return _VoteSessionWarningResult(
            session=None,
            voting_message_id=None,
            events=[action_event],
            action_status="failed_provider_error",
        )

    keyboard = create_spam_vote_keyboard(vote_session_key)
    try:
        sent = await bot.send_message(
            chat_id=message.chat.id,
            text=warning,
            reply_to_message_id=message.message_id,
            reply_markup=keyboard,
        )
    except Exception:
        logger.exception(
            "Failed to send spam vote warning chat_id=%s msg_id=%s",
            message.chat.id,
            message.message_id,
        )
        action_event = _spam_action_event(
            message=message,
            created_at=created_at,
            action="send_warning",
            status="failed_provider_error",
            error_code="E503_TELEGRAM_PROVIDER_ERROR",
        )
        _emit(audit_sink, action_event)
        return _VoteSessionWarningResult(
            session=None,
            voting_message_id=None,
            events=[action_event],
            action_status="failed_provider_error",
        )

    voting_message_id = getattr(sent, "message_id", None)
    store = _SingleSessionStore()
    session = start_spam_vote_session(
        StartSpamVoteSessionCommand(
            vote_session_key=vote_session_key,
            telegram_chat_id=message.chat.id,
            telegram_message_id=message.message_id,
            author_telegram_user_id=author_telegram_user_id,
            author_display_name=author_display_name,
            voting_message_id=voting_message_id,
            group_title=_group_name(message),
        ),
        store,
        now=created_at,
        thresholds=_spam_vote_thresholds(),
    )
    await vote_repository.save_session(session)
    action_event = _spam_action_event(
        message=message,
        created_at=created_at,
        action="send_warning",
        status="succeeded",
        visible_reply=warning,
    )
    vote_event = _spam_vote_event(
        session.vote_session_key,
        created_at=created_at,
        telegram_chat_id=message.chat.id,
        target_message_id=message.message_id,
        event_type="spam_vote_started",
        outcome="vote_started",
        spam_count=0,
        not_spam_count=0,
    )
    _emit(audit_sink, action_event)
    _emit(audit_sink, vote_event)
    return _VoteSessionWarningResult(
        session=session,
        voting_message_id=voting_message_id,
        events=[action_event, vote_event],
        action_status="succeeded",
    )


async def _apply_auto_ban_flow(
    *,
    bot: Any,
    message: Any,
    review: SpamReview,
    created_at: datetime,
    report_enabled: bool,
    audit_sink: AuditSink | None,
) -> tuple[SpamReview, list[AuditEvent]]:
    assert review.spam_probability is not None
    warning = build_auto_ban_warning(
        author=SpamAuthorDisplay(
            telegram_user_id=review.author.telegram_user_id,
            username=review.author.username,
            full_name=review.author.full_name or review.author.display_name,
        ),
        spam_probability=review.spam_probability,
    )
    events: list[AuditEvent] = []
    delete_result = await delete_message(bot, message.chat.id, message.message_id)
    delete_event = _action_event_from_moderation(
        message=message,
        created_at=created_at,
        action="delete_reviewed_message",
        result=delete_result,
    )
    events.append(delete_event)
    _emit(audit_sink, delete_event)

    ban_result = TelegramModerationResult(status="failed_provider_error", error="missing user")
    if review.author.telegram_user_id is not None:
        ban_result = await permanently_ban_chat_member(
            bot,
            message.chat.id,
            review.author.telegram_user_id,
        )
    ban_event = _action_event_from_moderation(
        message=message,
        created_at=created_at,
        action="ban_author",
        result=ban_result,
        target_user_id=review.author.telegram_user_id,
    )
    events.append(ban_event)
    _emit(audit_sink, ban_event)

    if _has_missing_permission(delete_result, ban_result):
        missing_warning = build_missing_permission_warning(
            author=SpamAuthorDisplay(
                telegram_user_id=review.author.telegram_user_id,
                username=review.author.username,
                full_name=review.author.full_name or review.author.display_name,
            ),
            spam_probability=review.spam_probability,
        )
        missing_event = await _send_spam_warning_event(
            bot=bot,
            message=message,
            created_at=created_at,
            action="send_missing_permission_warning",
            text=missing_warning,
        )
        events.append(missing_event)
        _emit(audit_sink, missing_event)
        failed_decision = with_missing_permission(
            decide_spam_review(
                eligibility=review.eligibility,
                spam_probability=review.spam_probability,
                karma=review.author.karma_at_review or 0,
                thresholds=_spam_review_thresholds(),
            )
        )
        return (
            replace(
                review,
                recommended_action=failed_decision.recommended_action,
                action_status=failed_decision.action_status,
            ),
            events,
        )

    status = "succeeded" if delete_result.succeeded and ban_result.succeeded else "failed_provider_error"
    if status == "succeeded" and report_enabled:
        warning_event = await _send_spam_warning_event(
            bot=bot,
            message=message,
            created_at=created_at,
            action="send_warning",
            text=warning,
        )
        events.append(warning_event)
        _emit(audit_sink, warning_event)
    return (
        replace(review, action_status=status),
        events,
    )


async def _send_spam_warning_event(
    *,
    bot: Any,
    message: Any,
    created_at: datetime,
    action: str,
    text: str,
) -> AuditEvent:
    try:
        await send_text_in_chunks(bot, message.chat.id, text)
    except Exception:
        logger.exception(
            "Failed to send spam warning chat_id=%s msg_id=%s action=%s",
            message.chat.id,
            message.message_id,
            action,
        )
        return _spam_action_event(
            message=message,
            created_at=created_at,
            action=action,
            status="failed_provider_error",
            error_code="E503_TELEGRAM_PROVIDER_ERROR",
        )
    return _spam_action_event(
        message=message,
        created_at=created_at,
        action=action,
        status="succeeded",
        visible_reply=text,
    )


async def _apply_profanity_flow(
    *,
    bot: Any,
    message: Any,
    review: SpamReview,
    repository: Any,
    created_at: datetime,
    moderation_rules_message_url: str | None,
    spam_auto_ban_applied: bool,
    auto_ban_warning_already_sent: bool,
    audit_sink: AuditSink | None,
) -> tuple[SpamReview, list[AuditEvent]]:
    target_user_id = review.author.telegram_user_id
    if target_user_id is None:
        return review, []

    events: list[AuditEvent] = []
    penalty = await process_profanity_penalty_signal(
        telegram_chat_id=message.chat.id,
        message_id=message.message_id,
        target_user_id=target_user_id,
        conversation_mode_active=review.eligibility.conversation_mode_active,
        repository=repository,
        now=created_at,
        audit_sink=audit_sink,
    )
    reputation_event_key = penalty.event.event_key if penalty.event is not None else None
    if penalty.event is not None:
        events.append(penalty.event.to_payload())
    await _mark_seen_in_profanity(
        repository=repository,
        telegram_chat_id=message.chat.id,
        telegram_user_id=target_user_id,
        observed_at=created_at,
    )

    recommended_action = "mute_warn_and_decrement_karma"
    mute_event_key = None
    status = "not_attempted"

    if spam_auto_ban_applied:
        if not auto_ban_warning_already_sent:
            warning_event = await _send_profanity_warning(
                bot=bot,
                message=message,
                review=review,
                created_at=created_at,
                moderation_rules_message_url=moderation_rules_message_url,
                audit_sink=audit_sink,
            )
            events.append(warning_event)
            mute_event_key = str(warning_event["event_key"])
        return (
            replace(
                review,
                profanity_recommended_action=recommended_action,
                profanity_action_status="succeeded",
                profanity_action_event_key=mute_event_key,
                profanity_reputation_event_key=reputation_event_key,
            ),
            events,
        )

    mute_until = created_at + timedelta(hours=24)
    mute_result = await mute_chat_member_until(
        bot,
        message.chat.id,
        target_user_id,
        mute_until,
    )
    status = _moderation_status(mute_result.status)
    error_code = _telegram_error_code_for_moderation_status(mute_result.status)
    mute_event = _moderation_action_event(
        message=message,
        created_at=created_at,
        action="mute_author_24h",
        status=status,
        target_user_id=target_user_id,
        error_code=error_code,
        mute_until=mute_until if status == "succeeded" else None,
    )
    events.append(mute_event)
    _emit(audit_sink, mute_event)
    mute_event_key = str(mute_event["event_key"])

    if mute_result.status == "failed_missing_permissions":
        warning = _build_profanity_missing_permission_warning(review.author)
        warning_event = await _send_moderation_text_event(
            bot=bot,
            message=message,
            created_at=created_at,
            action="send_missing_permission_warning",
            target_user_id=target_user_id,
            text=warning,
            rules_message_url=None,
            audit_sink=audit_sink,
        )
        events.append(warning_event)
        return (
            replace(
                review,
                profanity_recommended_action=recommended_action,
                profanity_action_status="failed_missing_permissions",
                profanity_action_event_key=mute_event_key,
                profanity_reputation_event_key=reputation_event_key,
            ),
            events,
        )

    if mute_result.succeeded:
        warning_event = await _send_profanity_warning(
            bot=bot,
            message=message,
            review=review,
            created_at=created_at,
            moderation_rules_message_url=moderation_rules_message_url,
            audit_sink=audit_sink,
        )
        events.append(warning_event)

    return (
        replace(
            review,
            profanity_recommended_action=recommended_action,
            profanity_action_status=status,
            profanity_action_event_key=mute_event_key,
            profanity_reputation_event_key=reputation_event_key,
        ),
        events,
    )


async def _mark_seen_in_profanity(
    *,
    repository: Any,
    telegram_chat_id: int,
    telegram_user_id: int,
    observed_at: datetime,
) -> None:
    mark_seen_in_profanity = getattr(repository, "mark_seen_in_profanity", None)
    if callable(mark_seen_in_profanity):
        await mark_seen_in_profanity(
            telegram_chat_id=telegram_chat_id,
            telegram_user_id=telegram_user_id,
            observed_at=observed_at,
        )


async def _send_profanity_warning(
    *,
    bot: Any,
    message: Any,
    review: SpamReview,
    created_at: datetime,
    moderation_rules_message_url: str | None,
    audit_sink: AuditSink | None,
) -> AuditEvent:
    target_user_id = review.author.telegram_user_id
    if target_user_id is None:
        raise ValueError("target_user_id is required for profanity warning")
    warning = _build_profanity_warning(
        review.author,
        moderation_rules_message_url=moderation_rules_message_url,
    )
    return await _send_moderation_text_event(
        bot=bot,
        message=message,
        created_at=created_at,
        action="send_profanity_warning",
        target_user_id=target_user_id,
        text=warning,
        rules_message_url=moderation_rules_message_url,
        audit_sink=audit_sink,
    )


async def _send_moderation_text_event(
    *,
    bot: Any,
    message: Any,
    created_at: datetime,
    action: str,
    target_user_id: int,
    text: str,
    rules_message_url: str | None,
    audit_sink: AuditSink | None,
) -> AuditEvent:
    status = "succeeded"
    error_code = None
    try:
        await send_text_in_chunks(bot, message.chat.id, text)
    except Exception:
        logger.exception(
            "Failed to send moderation warning chat_id=%s msg_id=%s action=%s",
            message.chat.id,
            message.message_id,
            action,
        )
        status = "failed_provider_error"
        error_code = "E503_TELEGRAM_PROVIDER_ERROR"
    event = _moderation_action_event(
        message=message,
        created_at=created_at,
        action=action,
        status=status,
        target_user_id=target_user_id,
        error_code=error_code,
        rules_message_url=rules_message_url,
        visible_reply=text if status == "succeeded" else None,
    )
    _emit(audit_sink, event)
    return event


def _is_actionable_profanity(review: SpamReview) -> bool:
    profanity = review.profanity
    return (
        profanity is not None
        and review.author.telegram_user_id is not None
        and review.eligibility.conversation_mode_active
        and not review.eligibility.is_admin
        and not review.eligibility.is_bot
        and review.author.sender_chat_id is None
        and profanity.present
        and profanity.severity != "none"
        and profanity.confidence >= PROFANITY_CONFIDENCE_THRESHOLD
    )


def _should_assess_profanity(
    author: SpamReviewAuthor,
    eligibility,
) -> bool:
    return (
        author.telegram_user_id is not None
        and eligibility.conversation_mode_active
        and not eligibility.is_admin
        and not eligibility.is_bot
        and author.sender_chat_id is None
    )


def _has_successful_auto_ban_warning(events: list[AuditEvent]) -> bool:
    return any(
        event.get("event_type") == "spam_action_attempted"
        and event.get("action") == "send_warning"
        and event.get("status") == "succeeded"
        for event in events
    )


def _telegram_error_code_for_moderation_status(status: str) -> str | None:
    if status == "failed_missing_permissions":
        return "E503_TELEGRAM_PERMISSION_MISSING"
    if status == "failed_provider_error":
        return "E503_TELEGRAM_PROVIDER_ERROR"
    return None


def _build_profanity_warning(
    author: SpamReviewAuthor,
    *,
    moderation_rules_message_url: str | None,
) -> str:
    display_name = display_name_for_author(
        SpamAuthorDisplay(
            telegram_user_id=author.telegram_user_id,
            username=author.username,
            full_name=author.full_name or author.display_name,
        )
    )
    if moderation_rules_message_url:
        return PROFANITY_WARNING_WITH_RULES_TEMPLATE.format(
            display_name=display_name,
            rules_url=moderation_rules_message_url,
        )
    return PROFANITY_WARNING_TEMPLATE.format(display_name=display_name)


def _build_profanity_missing_permission_warning(author: SpamReviewAuthor) -> str:
    return PROFANITY_MISSING_PERMISSION_WARNING_TEMPLATE.format(
        display_name=display_name_for_author(
            SpamAuthorDisplay(
                telegram_user_id=author.telegram_user_id,
                username=author.username,
                full_name=author.full_name or author.display_name,
            )
        )
    )


def _message_text(message: Any) -> str:
    return getattr(message, "text", None) or getattr(message, "caption", None) or ""


def _display_name(message: Any) -> str:
    from_user = getattr(message, "from_user", None)
    if from_user is not None:
        return (
            getattr(from_user, "full_name", None)
            or getattr(from_user, "username", None)
            or str(getattr(from_user, "id", "unknown"))
        )
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat is not None:
        return getattr(sender_chat, "title", None) or str(getattr(sender_chat, "id", "unknown"))
    return "unknown"


def _telegram_user_display_name(user: Any) -> str | None:
    if user is None:
        return None
    username = getattr(user, "username", None)
    normalized_username = None
    if isinstance(username, str) and username.strip():
        normalized_username = username.strip()
        if not normalized_username.startswith("@"):
            normalized_username = f"@{normalized_username}"
    full_name = getattr(user, "full_name", None)
    if isinstance(full_name, str) and full_name.strip():
        return (
            f"{full_name.strip()} ({normalized_username})"
            if normalized_username
            else full_name.strip()
        )
    return normalized_username


def _is_bot_author(message: Any) -> bool:
    from_user = getattr(message, "from_user", None)
    return bool(getattr(from_user, "is_bot", False))


def _group_name(message: Any) -> str | None:
    chat = getattr(message, "chat", None)
    return getattr(chat, "title", None) if chat is not None else None


def _review_key(chat_id: int, message_id: int) -> str:
    return f"telegram-group:{chat_id}:message:{message_id}:spam-review"


def _vote_session_key(chat_id: int, message_id: int) -> str:
    return f"telegram-group:{chat_id}:message:{message_id}:spam-vote"


def _build_manual_report_voting_warning(
    *,
    reporter: SpamReviewAuthor,
    target_author: SpamReviewAuthor,
) -> str:
    reporter_display_name = display_name_for_author(
        SpamAuthorDisplay(
            telegram_user_id=reporter.telegram_user_id,
            username=reporter.username,
            full_name=reporter.full_name or reporter.display_name,
        )
    )
    target_display_name = display_name_for_author(
        SpamAuthorDisplay(
            telegram_user_id=target_author.telegram_user_id,
            username=target_author.username,
            full_name=target_author.full_name or target_author.display_name,
        )
    )
    if reporter.telegram_user_id is None and reporter.sender_chat_id is not None:
        return (
            f"Группа {reporter_display_name} пожаловалась на сообщение пользователя "
            f"{target_display_name}.\nПодтвердите: это спам?"
        )
    return (
        f"Пользователь {reporter_display_name} пожаловался на сообщение пользователя "
        f"{target_display_name}.\nПодтвердите: это спам?"
    )


async def _maybe_get_vote_session(vote_repository: Any, vote_session_key: str) -> Any | None:
    getter = getattr(vote_repository, "get_session", None)
    if not callable(getter):
        getter = getattr(vote_repository, "get_vote_session", None)
    if not callable(getter):
        return None
    result = getter(vote_session_key)
    if inspect.isawaitable(result):
        return await result
    return result


def _has_missing_permission(*results: TelegramModerationResult) -> bool:
    return any(result.status == "failed_missing_permissions" for result in results)


def _audit_retention_days() -> int:
    try:
        return int(os.getenv("SPAM_AUDIT_RETENTION_DAYS", "90"))
    except ValueError:
        return 90


def _selected_spam_model() -> str:
    from src.slices.anti_spam.infrastructure.spam_classifier import select_spam_model

    return select_spam_model().model


def _spam_model_falls_back_to_primary() -> bool:
    return False


def _spam_review_thresholds() -> Any:
    from src.config import spam_review_thresholds

    return spam_review_thresholds()


def _spam_vote_thresholds() -> Any:
    from src.config import spam_vote_thresholds

    return spam_vote_thresholds()


def _default_vote_repository() -> Any:
    from src.slices.anti_spam.infrastructure.spam_vote_repository import (
        SpamVoteSessionRepository,
    )

    return SpamVoteSessionRepository()


__all__ = [
    "AuditEvent",
    "ManualSpamReportVoteResult",
    "ReputationIntegrationResult",
    "SpamReviewIntegrationResult",
    "attach_message_observation_metadata",
    "process_manual_karma_adjustment_signal",
    "process_profanity_penalty_signal",
    "process_reaction_reputation_signal",
    "process_reputation_signal",
    "record_group_member_message",
    "reaction_update_adds_reputation_reaction",
    "reaction_update_adds_thumbs_up",
    "recent_observations_from_history",
    "review_message_for_spam",
    "start_manual_report_vote_session",
]
