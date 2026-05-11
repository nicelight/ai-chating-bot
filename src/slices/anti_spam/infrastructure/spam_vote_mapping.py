from __future__ import annotations

from datetime import datetime

from src.contracts import (
    SpamVote,
    SpamVoteSession,
    SpamVoteSessionAuthor,
    SpamVoteTally,
    SpamVoteThresholds,
    TelegramGroupOwner,
    TelegramMessageRef,
)


def session_values(session: SpamVoteSession) -> tuple[object, ...]:
    return (
        session.id,
        session.vote_session_key,
        format_datetime(session.created_at),
        format_datetime(session.expires_at),
        format_optional_datetime(session.closed_at),
        session.owner.type,
        session.owner.telegram_chat_id,
        session.owner.title,
        session.target_message.telegram_chat_id,
        session.target_message.telegram_message_id,
        session.target_message.voting_message_id,
        session.author.telegram_user_id,
        session.author.display_name,
        session.status,
        session.thresholds.not_spam_min_votes,
        session.thresholds.spam_min_votes,
        session.thresholds.vote_margin,
        session.thresholds.check_interval_seconds,
        session.thresholds.timeout_minutes,
        session.resolution_action,
        session.resolution_action_status,
        session.failure_error_code,
    )


def vote_values(vote_session_key: str, vote: SpamVote) -> tuple[object, ...]:
    voter_id = (
        vote.telegram_user_id
        if vote.telegram_user_id is not None
        else vote.sender_chat_id
    )
    return (
        vote_session_key,
        voter_id,
        vote.choice,
        format_datetime(vote.voted_at),
    )


def vote_from_row(row: tuple[object, ...]) -> SpamVote:
    voter_id = int(row[0])
    if voter_id > 0:
        return SpamVote(
            telegram_user_id=voter_id,
            choice=str(row[1]),
            voted_at=parse_datetime(row[2]),
        )
    return SpamVote(
        sender_chat_id=voter_id,
        voter_kind="group_sender_chat",
        is_privileged=True,
        choice=str(row[1]),
        voted_at=parse_datetime(row[2]),
    )


def session_from_row(
    row: tuple[object, ...], voters: tuple[SpamVote, ...]
) -> SpamVoteSession:
    spam_count = sum(1 for voter in voters if voter.choice == "spam")
    not_spam_count = sum(1 for voter in voters if voter.choice == "not_spam")
    return SpamVoteSession(
        id=str(row[0]),
        vote_session_key=str(row[1]),
        created_at=parse_datetime(row[2]),
        expires_at=parse_datetime(row[3]),
        closed_at=parse_optional_datetime(row[4]),
        owner=TelegramGroupOwner(
            type="telegram_group",
            telegram_chat_id=int(row[6]),
            title=str(row[7]) if row[7] is not None else None,
        ),
        target_message=TelegramMessageRef(
            telegram_chat_id=int(row[8]),
            telegram_message_id=int(row[9]),
            voting_message_id=int(row[10]) if row[10] is not None else None,
        ),
        author=SpamVoteSessionAuthor(
            telegram_user_id=int(row[11]),
            display_name=str(row[12]),
        ),
        status=str(row[13]),
        votes=SpamVoteTally(
            spam_count=spam_count,
            not_spam_count=not_spam_count,
            voters=voters,
        ),
        thresholds=SpamVoteThresholds(
            not_spam_min_votes=int(row[14]),
            spam_min_votes=int(row[15]),
            vote_margin=int(row[16]),
            check_interval_seconds=int(row[17]),
            timeout_minutes=int(row[18]),
        ),
        resolution_reason=_legacy_resolution_reason(
            status=str(row[13]),
            resolution_action=str(row[19]) if row[19] is not None else None,
        ),
        resolution_action=str(row[19]) if row[19] is not None else None,
        resolution_action_status=str(row[20]) if row[20] is not None else None,
        failure_error_code=str(row[21]) if row[21] is not None else None,
    )


def _legacy_resolution_reason(
    *,
    status: str,
    resolution_action: str | None,
) -> str | None:
    if status == "active":
        return None
    if status == "expired" or resolution_action == "delete_vote_expired":
        return "timeout"
    return "vote_threshold"


def format_datetime(value: datetime) -> str:
    return value.isoformat()


def format_optional_datetime(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def parse_datetime(value: object) -> datetime:
    return datetime.fromisoformat(str(value))


def parse_optional_datetime(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value is not None else None
