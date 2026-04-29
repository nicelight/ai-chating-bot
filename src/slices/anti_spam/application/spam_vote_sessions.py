"""Pure use cases for community spam vote sessions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Literal, Protocol

from src.contracts import (
    SpamVote,
    SpamVoteSession,
    SpamVoteSessionAuthor,
    SpamVoteTally,
    SpamVoteThresholds,
    TelegramGroupOwner,
    TelegramMessageRef,
)


DEFAULT_SPAM_VOTE_THRESHOLDS = SpamVoteThresholds()
SPAM_VOTE_TIMEOUT = timedelta(minutes=DEFAULT_SPAM_VOTE_THRESHOLDS.timeout_minutes)

SpamVoteOutcome = Literal[
    "recorded",
    "changed",
    "unchanged",
    "rejected_author",
    "session_not_found",
    "session_closed",
    "expired",
]


@dataclass(frozen=True)
class StartSpamVoteSessionCommand:
    vote_session_key: str
    telegram_chat_id: int
    telegram_message_id: int
    author_telegram_user_id: int
    author_display_name: str
    voting_message_id: int | None = None
    group_title: str | None = None


@dataclass(frozen=True)
class CastSpamVoteCommand:
    vote_session_key: str
    voter_telegram_user_id: int
    choice: Literal["spam", "not_spam"]


@dataclass(frozen=True)
class SpamVoteSessionResult:
    outcome: SpamVoteOutcome
    session: SpamVoteSession | None

    @property
    def accepted(self) -> bool:
        return self.outcome in {"recorded", "changed", "unchanged"}


class SpamVoteSessionRepository(Protocol):
    def get_vote_session(self, vote_session_key: str) -> SpamVoteSession | None:
        ...

    def save_vote_session(self, session: SpamVoteSession) -> SpamVoteSession:
        ...


def start_spam_vote_session(
    command: StartSpamVoteSessionCommand,
    repository: SpamVoteSessionRepository,
    *,
    now: datetime | None = None,
    thresholds: SpamVoteThresholds = DEFAULT_SPAM_VOTE_THRESHOLDS,
) -> SpamVoteSession:
    created_at = _now(now)
    session = SpamVoteSession(
        id=f"spam-vote-session:{command.telegram_chat_id}:{command.telegram_message_id}",
        vote_session_key=command.vote_session_key,
        created_at=created_at,
        expires_at=created_at + timedelta(minutes=thresholds.timeout_minutes),
        owner=TelegramGroupOwner(
            telegram_chat_id=command.telegram_chat_id,
            title=command.group_title,
        ),
        target_message=TelegramMessageRef(
            telegram_chat_id=command.telegram_chat_id,
            telegram_message_id=command.telegram_message_id,
            voting_message_id=command.voting_message_id,
        ),
        author=SpamVoteSessionAuthor(
            telegram_user_id=command.author_telegram_user_id,
            display_name=command.author_display_name,
        ),
        status="active",
        votes=SpamVoteTally(spam_count=0, not_spam_count=0, voters=()),
        thresholds=thresholds,
    )
    return repository.save_vote_session(session)


def cast_spam_vote(
    command: CastSpamVoteCommand,
    repository: SpamVoteSessionRepository,
    *,
    now: datetime | None = None,
) -> SpamVoteSessionResult:
    voted_at = _now(now)
    session = repository.get_vote_session(command.vote_session_key)
    if session is None:
        return SpamVoteSessionResult(outcome="session_not_found", session=None)

    if session.status != "active":
        return SpamVoteSessionResult(outcome="session_closed", session=session)

    if _is_expired(session, voted_at):
        expired_session = _close_session(
            session,
            closed_at=voted_at,
            status="expired",
            resolution_action="delete_vote_expired",
        )
        return SpamVoteSessionResult(
            outcome="expired",
            session=repository.save_vote_session(expired_session),
        )

    if command.voter_telegram_user_id == session.author.telegram_user_id:
        return SpamVoteSessionResult(outcome="rejected_author", session=session)

    updated_session, outcome = _upsert_vote(
        session=session,
        voter_telegram_user_id=command.voter_telegram_user_id,
        choice=command.choice,
        voted_at=voted_at,
    )
    resolved_session = resolve_spam_vote_session(updated_session, now=voted_at)
    return SpamVoteSessionResult(
        outcome=outcome,
        session=repository.save_vote_session(resolved_session),
    )


def expire_spam_vote_session(
    vote_session_key: str,
    repository: SpamVoteSessionRepository,
    *,
    now: datetime | None = None,
) -> SpamVoteSessionResult:
    checked_at = _now(now)
    session = repository.get_vote_session(vote_session_key)
    if session is None:
        return SpamVoteSessionResult(outcome="session_not_found", session=None)
    if session.status != "active":
        return SpamVoteSessionResult(outcome="session_closed", session=session)
    if not _is_expired(session, checked_at):
        return SpamVoteSessionResult(outcome="unchanged", session=session)

    expired_session = _close_session(
        session,
        closed_at=checked_at,
        status="expired",
        resolution_action="delete_vote_expired",
    )
    return SpamVoteSessionResult(
        outcome="expired",
        session=repository.save_vote_session(expired_session),
    )


def resolve_spam_vote_session(
    session: SpamVoteSession,
    *,
    now: datetime | None = None,
) -> SpamVoteSession:
    resolved_at = _now(now)
    if session.status != "active":
        return session
    if _is_expired(session, resolved_at):
        return _close_session(
            session,
            closed_at=resolved_at,
            status="expired",
            resolution_action="delete_vote_expired",
        )

    spam_votes = session.votes.spam_count
    not_spam_votes = session.votes.not_spam_count
    thresholds = session.thresholds

    if (
        not_spam_votes >= thresholds.not_spam_min_votes
        and spam_votes <= not_spam_votes - thresholds.vote_margin
    ):
        return _close_session(
            session,
            closed_at=resolved_at,
            status="resolved_not_spam",
            resolution_action="delete_vote_only",
        )
    if (
        spam_votes >= thresholds.spam_min_votes
        and spam_votes >= not_spam_votes + thresholds.vote_margin
    ):
        return _close_session(
            session,
            closed_at=resolved_at,
            status="resolved_spam",
            resolution_action="delete_message_and_ban_author",
        )
    return session


def _upsert_vote(
    *,
    session: SpamVoteSession,
    voter_telegram_user_id: int,
    choice: Literal["spam", "not_spam"],
    voted_at: datetime,
) -> tuple[SpamVoteSession, Literal["recorded", "changed", "unchanged"]]:
    existing = {vote.telegram_user_id: vote for vote in session.votes.voters}
    previous = existing.get(voter_telegram_user_id)
    if previous is None:
        outcome: Literal["recorded", "changed", "unchanged"] = "recorded"
    elif previous.choice == choice:
        outcome = "unchanged"
    else:
        outcome = "changed"

    existing[voter_telegram_user_id] = SpamVote(
        telegram_user_id=voter_telegram_user_id,
        choice=choice,
        voted_at=voted_at,
    )
    voters = tuple(existing[user_id] for user_id in sorted(existing))
    return replace(session, votes=_tally(voters)), outcome


def _tally(voters: tuple[SpamVote, ...]) -> SpamVoteTally:
    spam_count = sum(1 for vote in voters if vote.choice == "spam")
    not_spam_count = sum(1 for vote in voters if vote.choice == "not_spam")
    return SpamVoteTally(
        spam_count=spam_count,
        not_spam_count=not_spam_count,
        voters=voters,
    )


def _close_session(
    session: SpamVoteSession,
    *,
    closed_at: datetime,
    status: Literal["resolved_spam", "resolved_not_spam", "expired"],
    resolution_action: Literal[
        "delete_vote_only",
        "delete_message_and_ban_author",
        "delete_vote_expired",
    ],
) -> SpamVoteSession:
    return replace(
        session,
        status=status,
        closed_at=closed_at,
        resolution_action=resolution_action,
        resolution_action_status="not_attempted",
        failure_error_code=None,
    )


def _is_expired(session: SpamVoteSession, now: datetime) -> bool:
    return now >= session.expires_at


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


__all__ = [
    "CastSpamVoteCommand",
    "SPAM_VOTE_TIMEOUT",
    "SpamVoteSessionRepository",
    "SpamVoteSessionResult",
    "StartSpamVoteSessionCommand",
    "cast_spam_vote",
    "expire_spam_vote_session",
    "resolve_spam_vote_session",
    "start_spam_vote_session",
]
