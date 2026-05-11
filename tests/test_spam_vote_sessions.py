import unittest
from datetime import datetime, timedelta, timezone

from src.contracts import (
    SpamVote,
    SpamVoteSession,
    SpamVoteSessionAuthor,
    SpamVoteTally,
    SpamVoteThresholds,
    TelegramGroupOwner,
    TelegramMessageRef,
)
from src.slices.anti_spam.application.spam_vote_sessions import (
    CastSpamVoteCommand,
    StartSpamVoteSessionCommand,
    cast_spam_vote,
    expire_spam_vote_session,
    resolve_spam_vote_session,
    start_spam_vote_session,
)


NOW = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)
SESSION_KEY = "telegram-group:-1001234567890:message:55:spam-vote"


class InMemorySpamVoteSessionRepository:
    def __init__(self):
        self.sessions = {}
        self.saved_sessions = []

    def get_vote_session(self, vote_session_key):
        return self.sessions.get(vote_session_key)

    def save_vote_session(self, session):
        self.sessions[session.vote_session_key] = session
        self.saved_sessions.append(session)
        return session


def make_start_command(**overrides):
    values = {
        "vote_session_key": SESSION_KEY,
        "telegram_chat_id": -1001234567890,
        "telegram_message_id": 55,
        "voting_message_id": 99,
        "author_telegram_user_id": 42,
        "author_display_name": "Author",
        "group_title": "Test group",
    }
    values.update(overrides)
    return StartSpamVoteSessionCommand(**values)


def make_session(**overrides):
    values = {
        "id": "spam-vote-session:-1001234567890:55",
        "vote_session_key": SESSION_KEY,
        "created_at": NOW,
        "expires_at": NOW + timedelta(minutes=120),
        "owner": TelegramGroupOwner(
            telegram_chat_id=-1001234567890,
            title="Test group",
        ),
        "target_message": TelegramMessageRef(
            telegram_chat_id=-1001234567890,
            telegram_message_id=55,
            voting_message_id=99,
        ),
        "author": SpamVoteSessionAuthor(
            telegram_user_id=42,
            display_name="Author",
        ),
        "status": "active",
        "votes": SpamVoteTally(spam_count=0, not_spam_count=0, voters=()),
        "thresholds": SpamVoteThresholds(),
    }
    values.update(overrides)
    return SpamVoteSession(**values)


def make_vote(user_id, choice, voted_at=NOW):
    return SpamVote(telegram_user_id=user_id, choice=choice, voted_at=voted_at)


def command(user_id, choice):
    return CastSpamVoteCommand(
        vote_session_key=SESSION_KEY,
        voter_telegram_user_id=user_id,
        choice=choice,
    )


class SpamVoteSessionStartTests(unittest.TestCase):
    def test_starts_active_session_with_policy_timeout_and_empty_votes(self):
        repository = InMemorySpamVoteSessionRepository()

        session = start_spam_vote_session(
            make_start_command(),
            repository,
            now=NOW,
        )

        self.assertEqual(session.status, "active")
        self.assertEqual(session.expires_at, NOW + timedelta(minutes=120))
        self.assertEqual(session.target_message.voting_message_id, 99)
        self.assertEqual(session.votes.spam_count, 0)
        self.assertEqual(session.votes.not_spam_count, 0)
        self.assertEqual(session.thresholds.not_spam_min_votes, 4)
        self.assertIs(repository.sessions[SESSION_KEY], session)


class CastSpamVoteTests(unittest.TestCase):
    def test_one_user_has_one_active_vote_and_can_change_it(self):
        repository = InMemorySpamVoteSessionRepository()
        repository.save_vote_session(make_session())

        first = cast_spam_vote(command(7, "spam"), repository, now=NOW)
        second = cast_spam_vote(
            command(7, "not_spam"),
            repository,
            now=NOW + timedelta(seconds=10),
        )
        third = cast_spam_vote(
            command(7, "not_spam"),
            repository,
            now=NOW + timedelta(seconds=20),
        )

        self.assertEqual(first.outcome, "recorded")
        self.assertEqual(second.outcome, "changed")
        self.assertEqual(third.outcome, "unchanged")
        self.assertTrue(third.accepted)
        self.assertEqual(third.session.votes.spam_count, 0)
        self.assertEqual(third.session.votes.not_spam_count, 1)
        self.assertEqual(len(third.session.votes.voters), 1)
        self.assertEqual(third.session.votes.voters[0].choice, "not_spam")

    def test_reviewed_message_author_cannot_vote(self):
        repository = InMemorySpamVoteSessionRepository()
        repository.save_vote_session(make_session())

        result = cast_spam_vote(command(42, "spam"), repository, now=NOW)

        self.assertEqual(result.outcome, "rejected_author")
        self.assertFalse(result.accepted)
        self.assertEqual(result.session.status, "active")
        self.assertEqual(result.session.votes.voters, ())
        self.assertEqual(len(repository.saved_sessions), 1)

    def test_admin_vote_resolves_session_immediately(self):
        repository = InMemorySpamVoteSessionRepository()
        repository.save_vote_session(make_session())

        result = cast_spam_vote(
            CastSpamVoteCommand(
                vote_session_key=SESSION_KEY,
                voter_telegram_user_id=7,
                choice="spam",
                is_admin=True,
                is_privileged=True,
            ),
            repository,
            now=NOW,
        )

        self.assertEqual(result.outcome, "recorded")
        self.assertEqual(result.session.status, "resolved_spam")
        self.assertEqual(result.session.votes.spam_count, 1)
        self.assertEqual(result.session.resolution_reason, "privileged_vote")
        self.assertEqual(
            result.session.resolution_action,
            "delete_message_and_ban_author",
        )
        self.assertEqual(result.session.privileged_resolution.voter_kind, "admin")

    def test_group_sender_vote_resolves_session_immediately(self):
        repository = InMemorySpamVoteSessionRepository()
        repository.save_vote_session(make_session())

        result = cast_spam_vote(
            CastSpamVoteCommand(
                vote_session_key=SESSION_KEY,
                sender_chat_id=-1001234567890,
                choice="not_spam",
                is_privileged=True,
            ),
            repository,
            now=NOW,
        )

        self.assertEqual(result.session.status, "resolved_not_spam")
        self.assertEqual(result.session.votes.not_spam_count, 1)
        self.assertEqual(result.session.resolution_reason, "privileged_vote")
        self.assertEqual(result.session.resolution_action, "delete_vote_only")
        self.assertEqual(
            result.session.privileged_resolution.voter_kind,
            "group_sender_chat",
        )

    def test_unknown_and_closed_sessions_are_rejected_without_write(self):
        repository = InMemorySpamVoteSessionRepository()
        missing = cast_spam_vote(command(7, "spam"), repository, now=NOW)

        closed = make_session(
            status="resolved_not_spam",
            closed_at=NOW,
            resolution_reason="vote_threshold",
            resolution_action="delete_vote_only",
            resolution_action_status="not_attempted",
        )
        repository.save_vote_session(closed)
        closed_result = cast_spam_vote(command(7, "spam"), repository, now=NOW)

        self.assertEqual(missing.outcome, "session_not_found")
        self.assertIsNone(missing.session)
        self.assertEqual(closed_result.outcome, "session_closed")
        self.assertIs(closed_result.session, closed)
        self.assertEqual(len(repository.saved_sessions), 1)


class SpamVoteResolutionTests(unittest.TestCase):
    def test_not_spam_threshold_resolves_with_delete_vote_only_action(self):
        repository = InMemorySpamVoteSessionRepository()
        repository.save_vote_session(make_session())

        result = None
        for user_id in (7, 8, 9, 10):
            result = cast_spam_vote(command(user_id, "not_spam"), repository, now=NOW)

        self.assertEqual(result.session.status, "resolved_not_spam")
        self.assertEqual(result.session.votes.not_spam_count, 4)
        self.assertEqual(result.session.votes.spam_count, 0)
        self.assertEqual(result.session.resolution_action, "delete_vote_only")
        self.assertEqual(result.session.resolution_action_status, "not_attempted")
        self.assertEqual(result.session.closed_at, NOW)

    def test_not_spam_threshold_requires_margin(self):
        session = make_session(
            votes=SpamVoteTally(
                spam_count=2,
                not_spam_count=4,
                voters=(
                    make_vote(7, "spam"),
                    make_vote(8, "spam"),
                    make_vote(9, "not_spam"),
                    make_vote(10, "not_spam"),
                    make_vote(11, "not_spam"),
                    make_vote(12, "not_spam"),
                ),
            )
        )

        result = resolve_spam_vote_session(session, now=NOW)

        self.assertEqual(result.status, "active")

    def test_spam_threshold_resolves_with_delete_message_and_ban_action(self):
        repository = InMemorySpamVoteSessionRepository()
        repository.save_vote_session(make_session())

        result = None
        for user_id in (7, 8, 9):
            result = cast_spam_vote(command(user_id, "spam"), repository, now=NOW)

        self.assertEqual(result.session.status, "resolved_spam")
        self.assertEqual(result.session.votes.spam_count, 3)
        self.assertEqual(result.session.votes.not_spam_count, 0)
        self.assertEqual(
            result.session.resolution_action,
            "delete_message_and_ban_author",
        )
        self.assertEqual(result.session.resolution_action_status, "not_attempted")

    def test_spam_threshold_requires_margin(self):
        session = make_session(
            votes=SpamVoteTally(
                spam_count=3,
                not_spam_count=1,
                voters=(
                    make_vote(7, "spam"),
                    make_vote(8, "spam"),
                    make_vote(9, "spam"),
                    make_vote(10, "not_spam"),
                ),
            )
        )

        result = resolve_spam_vote_session(session, now=NOW)

        self.assertEqual(result.status, "active")


class SpamVoteExpirationTests(unittest.TestCase):
    def test_session_expires_at_120_minutes_with_delete_vote_expired_action(self):
        repository = InMemorySpamVoteSessionRepository()
        repository.save_vote_session(make_session())

        before = expire_spam_vote_session(
            SESSION_KEY,
            repository,
            now=NOW + timedelta(minutes=119, seconds=59),
        )
        expired = expire_spam_vote_session(
            SESSION_KEY,
            repository,
            now=NOW + timedelta(minutes=120),
        )

        self.assertEqual(before.outcome, "unchanged")
        self.assertEqual(before.session.status, "active")
        self.assertEqual(expired.outcome, "expired")
        self.assertEqual(expired.session.status, "expired")
        self.assertEqual(expired.session.closed_at, NOW + timedelta(minutes=120))
        self.assertEqual(expired.session.resolution_action, "delete_vote_expired")
        self.assertEqual(expired.session.resolution_action_status, "not_attempted")

    def test_casting_vote_after_expiration_closes_without_recording_vote(self):
        repository = InMemorySpamVoteSessionRepository()
        repository.save_vote_session(make_session())

        result = cast_spam_vote(
            command(7, "spam"),
            repository,
            now=NOW + timedelta(minutes=121),
        )

        self.assertEqual(result.outcome, "expired")
        self.assertEqual(result.session.status, "expired")
        self.assertEqual(result.session.votes.voters, ())


if __name__ == "__main__":
    unittest.main()
