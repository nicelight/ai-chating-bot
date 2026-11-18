import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from src.contracts import (
    SpamReviewAuthor,
    SpamVote,
    SpamVoteSession,
    SpamVoteSessionAuthor,
    SpamVoteTally,
    SpamVoteThresholds,
    TelegramGroupOwner,
    TelegramMessageRef,
)
from src.slices.anti_spam.application.spam_vote_lifecycle import (
    ModerationActionResult,
    run_anti_spam_background_jobs,
    run_spam_vote_lifecycle_once,
)


CHAT_ID = -1001234567890
MESSAGE_ID = 55
VOTING_MESSAGE_ID = 777
USER_ID = 42
SESSION_KEY = f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:spam-vote"
NOW = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)


class FakeTelegramError(Exception):
    pass


class MemoryVoteRepository:
    def __init__(self, *sessions):
        self.sessions = {session.vote_session_key: session for session in sessions}
        self.saved = []
        self.claimed = []
        self.inflight_claims = set()

    async def list_sessions_for_lifecycle(self, now=None):
        del now
        return [
            session
            for session in self.sessions.values()
            if session.status == "active"
            or (
                session.resolution_action_status == "not_attempted"
                and session.failure_error_code is None
            )
        ]

    async def save_session(self, session):
        self.sessions[session.vote_session_key] = session
        self.saved.append(session)
        if session.resolution_action_status != "not_attempted":
            self.inflight_claims.discard(session.vote_session_key)
        return session

    async def claim_pending_resolution_action(self, vote_session_key, *, claimed_at=None):
        session = self.sessions.get(vote_session_key)
        if (
            session is None
            or vote_session_key in self.inflight_claims
            or session.status not in {"resolved_spam", "resolved_not_spam", "expired"}
            or session.resolution_action_status != "not_attempted"
            or session.failure_error_code is not None
        ):
            return None
        claimed = session
        self.inflight_claims.add(vote_session_key)
        self.claimed.append(vote_session_key)
        return claimed


class DuplicateLifecycleListRepository(MemoryVoteRepository):
    async def list_sessions_for_lifecycle(self, now=None):
        sessions = await super().list_sessions_for_lifecycle(now)
        return sessions + sessions


class MemoryReviewRepository:
    def __init__(self, review=None):
        self.review = review
        self.missing_permission_failures = []
        self.cleanup_calls = 0

    async def get_review(self, review_key):
        del review_key
        return self.review

    async def record_missing_permission_failure(self, review_key):
        self.missing_permission_failures.append(review_key)

    async def delete_reviews_due_for_audit_retention(self, now):
        del now
        self.cleanup_calls += 1
        return 0


class FakeModeration:
    def __init__(self, *, delete_errors=None, ban_error=None):
        self.delete_errors = delete_errors or {}
        self.ban_error = ban_error
        self.deleted_messages = []
        self.banned_members = []
        self.sent_messages = []

    async def delete_message(self, chat_id, message_id):
        kwargs = {"chat_id": chat_id, "message_id": message_id}
        self.deleted_messages.append(kwargs)
        error = self.delete_errors.get(message_id)
        if error is not None:
            return _moderation_error(error)
        return ModerationActionResult(status="ok")

    async def ban_chat_member(self, chat_id, user_id):
        kwargs = {"chat_id": chat_id, "user_id": user_id, "until_date": None}
        self.banned_members.append(kwargs)
        if self.ban_error is not None:
            return _moderation_error(self.ban_error)
        return ModerationActionResult(status="ok")

    async def send_public_message(self, chat_id, text, *, reply_to_message_id=None):
        kwargs = {}
        if reply_to_message_id is not None:
            kwargs["reply_to_message_id"] = reply_to_message_id
        args = (chat_id, text)
        self.sent_messages.append((args, kwargs))
        return ModerationActionResult(status="ok")


def _moderation_error(error):
    if "not enough rights" in str(error).casefold():
        return ModerationActionResult(
            status="failed_missing_permissions",
            error=str(error),
        )
    return ModerationActionResult(status="failed_provider_error", error=str(error))


def make_session(**overrides):
    values = {
        "id": f"spam-vote-session:{CHAT_ID}:{MESSAGE_ID}",
        "vote_session_key": SESSION_KEY,
        "created_at": NOW,
        "expires_at": NOW + timedelta(minutes=120),
        "owner": TelegramGroupOwner(telegram_chat_id=CHAT_ID, title="Group"),
        "target_message": TelegramMessageRef(
            telegram_chat_id=CHAT_ID,
            telegram_message_id=MESSAGE_ID,
            voting_message_id=VOTING_MESSAGE_ID,
        ),
        "author": SpamVoteSessionAuthor(
            telegram_user_id=USER_ID,
            display_name="Author",
        ),
        "status": "active",
        "votes": SpamVoteTally(spam_count=0, not_spam_count=0, voters=()),
        "thresholds": SpamVoteThresholds(),
    }
    values.update(overrides)
    return SpamVoteSession(**values)


def make_closed_session(status, action):
    return make_session(
        status=status,
        closed_at=NOW,
        resolution_reason="timeout" if status == "expired" else "vote_threshold",
        resolution_action=action,
        resolution_action_status="not_attempted",
    )


def make_spam_votes():
    voters = tuple(
        SpamVote(telegram_user_id=user_id, choice="spam", voted_at=NOW)
        for user_id in (7, 8, 9)
    )
    return SpamVoteTally(spam_count=3, not_spam_count=0, voters=voters)


class SpamVoteLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch(
            "src.slices.participant_reputation.infrastructure.group_member_state_repository.GroupMemberStateRepository",
            autospec=True,
        )
        self.member_repository = patcher.start().return_value
        self.addCleanup(patcher.stop)

    async def test_expired_active_session_deletes_only_voting_message(self):
        session = make_session(expires_at=NOW - timedelta(seconds=1))
        repo = MemoryVoteRepository(session)
        moderation = FakeModeration()

        result = await run_spam_vote_lifecycle_once(
            moderation=moderation,
            vote_repository=repo,
            now=NOW,
        )

        saved = repo.sessions[SESSION_KEY]
        self.assertEqual(result.closed_sessions, 1)
        self.assertEqual(saved.status, "expired")
        self.assertEqual(saved.resolution_action_status, "succeeded")
        self.assertEqual(
            moderation.deleted_messages,
            [{"chat_id": CHAT_ID, "message_id": VOTING_MESSAGE_ID}],
        )
        self.assertEqual(moderation.banned_members, [])
        self.assertEqual(moderation.sent_messages, [])
        self.member_repository.mark_seen_in_spam.assert_not_awaited()

    async def test_pending_spam_resolution_deletes_messages_and_bans_author(self):
        session = make_closed_session(
            "resolved_spam",
            "delete_message_and_ban_author",
        )
        repo = MemoryVoteRepository(session)
        moderation = FakeModeration()

        await run_spam_vote_lifecycle_once(
            moderation=moderation,
            vote_repository=repo,
            now=NOW,
        )

        saved = repo.sessions[SESSION_KEY]
        self.assertEqual(saved.resolution_action_status, "succeeded")
        self.member_repository.mark_seen_in_spam.assert_awaited_once_with(
            telegram_chat_id=CHAT_ID,
            telegram_user_id=USER_ID,
            observed_at=NOW,
        )
        self.assertEqual(
            moderation.deleted_messages,
            [
                {"chat_id": CHAT_ID, "message_id": VOTING_MESSAGE_ID},
                {"chat_id": CHAT_ID, "message_id": MESSAGE_ID},
            ],
        )
        self.assertEqual(
            moderation.banned_members,
            [{"chat_id": CHAT_ID, "user_id": USER_ID, "until_date": None}],
        )

    async def test_active_spam_threshold_is_resolved_by_lifecycle(self):
        session = make_session(votes=make_spam_votes())
        repo = MemoryVoteRepository(session)
        moderation = FakeModeration()

        await run_spam_vote_lifecycle_once(
            moderation=moderation,
            vote_repository=repo,
            now=NOW,
        )

        saved = repo.sessions[SESSION_KEY]
        self.assertEqual(saved.status, "resolved_spam")
        self.assertEqual(saved.resolution_action_status, "succeeded")
        self.assertEqual(len(moderation.deleted_messages), 2)
        self.assertEqual(len(moderation.banned_members), 1)

    async def test_not_spam_resolution_deletes_vote_and_sends_apology(self):
        session = make_closed_session("resolved_not_spam", "delete_vote_only")
        repo = MemoryVoteRepository(session)
        moderation = FakeModeration()

        await run_spam_vote_lifecycle_once(
            moderation=moderation,
            vote_repository=repo,
            now=NOW,
        )

        saved = repo.sessions[SESSION_KEY]
        self.assertEqual(saved.resolution_action_status, "succeeded")
        self.assertEqual(
            moderation.deleted_messages,
            [{"chat_id": CHAT_ID, "message_id": VOTING_MESSAGE_ID}],
        )
        self.assertEqual(moderation.banned_members, [])
        self.assertEqual(moderation.sent_messages[0][0][0], CHAT_ID)
        self.assertIn("приношу извинения", moderation.sent_messages[0][0][1])
        self.member_repository.mark_seen_in_spam.assert_not_awaited()
        self.assertEqual(
            moderation.sent_messages[0][1],
            {"reply_to_message_id": MESSAGE_ID},
        )

    async def test_duplicate_pending_session_is_claimed_and_actioned_once(self):
        session = make_closed_session(
            "resolved_spam",
            "delete_message_and_ban_author",
        )
        repo = DuplicateLifecycleListRepository(session)
        moderation = FakeModeration()

        result = await run_spam_vote_lifecycle_once(
            moderation=moderation,
            vote_repository=repo,
            now=NOW,
        )

        self.assertEqual(result.checked_sessions, 2)
        self.assertEqual(result.actioned_sessions, 1)
        self.assertEqual(repo.claimed, [SESSION_KEY])
        self.assertEqual(len(moderation.deleted_messages), 2)
        self.assertEqual(len(moderation.banned_members), 1)

    async def test_missing_permissions_publish_warning_record_failure_and_do_not_retry(self):
        session = make_closed_session(
            "resolved_spam",
            "delete_message_and_ban_author",
        )
        repo = MemoryVoteRepository(session)
        review_repo = MemoryReviewRepository(
            SimpleNamespace(
                spam_probability=0.75,
                author=SpamReviewAuthor(
                    telegram_user_id=USER_ID,
                    username="author",
                    display_name="Author",
                ),
            )
        )
        moderation = FakeModeration(
            delete_errors={
                MESSAGE_ID: FakeTelegramError("not enough rights to delete"),
            }
        )

        await run_spam_vote_lifecycle_once(
            moderation=moderation,
            vote_repository=repo,
            review_repository=review_repo,
            now=NOW,
        )
        await run_spam_vote_lifecycle_once(
            moderation=moderation,
            vote_repository=repo,
            review_repository=review_repo,
            now=NOW + timedelta(seconds=60),
        )

        saved = repo.sessions[SESSION_KEY]
        self.assertEqual(saved.resolution_action_status, "failed_missing_permissions")
        self.member_repository.mark_seen_in_spam.assert_awaited_once()
        self.assertEqual(saved.failure_error_code, "E503_TELEGRAM_PERMISSION_MISSING")
        self.assertEqual(len(moderation.deleted_messages), 2)
        self.assertEqual(len(moderation.banned_members), 1)
        self.assertEqual(len(moderation.sent_messages), 1)
        self.assertIn("недостаточно прав", moderation.sent_messages[0][0][1])
        self.assertIn("75%", moderation.sent_messages[0][0][1])
        self.assertEqual(
            review_repo.missing_permission_failures,
            [f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:spam-review"],
        )

    async def test_background_task_cancels_without_unhandled_error(self):
        repo = MemoryVoteRepository()
        review_repo = MemoryReviewRepository()
        task = asyncio.create_task(
            run_anti_spam_background_jobs(
                moderation=FakeModeration(),
                vote_repository=repo,
                review_repository=review_repo,
                check_interval_seconds=60,
            )
        )

        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertGreaterEqual(review_repo.cleanup_calls, 1)


if __name__ == "__main__":
    unittest.main()
