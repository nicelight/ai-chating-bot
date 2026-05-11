import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from unittest.mock import patch

import aiosqlite

os.environ.setdefault("BOT_TOKEN", "test-bot-token")
os.environ.setdefault("VOIDAI_API_KEY", "test-voidai-key")

import src.config as config_module
import src.database.database as database_module
import src.slices.anti_spam.infrastructure.spam_review_repository as review_module
import src.slices.anti_spam.infrastructure.spam_vote_repository as vote_module
import src.slices.participant_reputation.infrastructure.reputation_repository as reputation_module
from src.contracts import (
    ParticipantReputation,
    SpamClassifierReview,
    SpamReview,
    SpamReviewAuthor,
    SpamReviewEligibility,
    SpamVoteSession,
    SpamVoteSessionAuthor,
    SpamVoteTally,
    SpamVoteThresholds,
    TelegramGroupOwner,
    TelegramMessageRef,
    TelegramUserActor,
)
from src.slices.participant_reputation.application.reputation_service import (
    ReputationEvent,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECT_DB_PATHS = (
    PROJECT_ROOT / "db.sqlite3",
    PROJECT_ROOT / "src" / "db.sqlite3",
)
NOW = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)
CHAT_ID = -1001234567890
MESSAGE_ID = 55
USER_ID = 42
REVIEW_KEY = f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:spam-review"
VOTE_SESSION_KEY = f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:spam-vote"


def file_snapshot(path: Path) -> tuple[bool, int | None, int | None]:
    if not path.exists():
        return (False, None, None)
    stat = path.stat()
    return (True, stat.st_size, stat.st_mtime_ns)


class L11DbCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.project_db_before = {
            db_path: file_snapshot(db_path) for db_path in PROJECT_DB_PATHS
        }
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "l1_1.sqlite3")
        self.patchers = [
            patch.object(config_module, "DATABASE_PATH", self.db_path),
            patch.object(database_module, "DATABASE_PATH", self.db_path),
            patch.object(reputation_module, "DATABASE_PATH", self.db_path),
            patch.object(review_module, "DATABASE_PATH", self.db_path),
            patch.object(vote_module, "DATABASE_PATH", self.db_path),
        ]
        for patcher in self.patchers:
            patcher.start()

    async def asyncTearDown(self):
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp_dir.cleanup()
        self.assertEqual(
            self.project_db_before,
            {db_path: file_snapshot(db_path) for db_path in PROJECT_DB_PATHS},
        )

    async def test_l1_1_migrations_are_idempotent_and_add_unique_indexes(self):
        await database_module.initialize_db()
        await database_module.initialize_db()

        async with aiosqlite.connect(self.db_path) as db:
            tables = await self._table_names(db)
            reputation_indexes = await self._index_names(db, "ParticipantReputations")
            vote_indexes = await self._index_names(db, "SpamVotes")
            spam_review_indexes = await self._index_names(db, "SpamReviews")

        self.assertTrue(
            {
                "ParticipantReputations",
                "ProcessedReputationEvents",
                "SpamReviews",
                "SpamVoteSessions",
                "SpamVotes",
            }.issubset(tables)
        )
        self.assertIn(
            "ux_participant_reputations_user_key", reputation_indexes
        )
        self.assertTrue(any("review_key" in name for name in spam_review_indexes))
        self.assertIn("ux_spam_votes_session_voter", vote_indexes)

    async def test_reputation_repository_round_trip_and_duplicate_event(self):
        await database_module.initialize_db()
        repository = reputation_module.ParticipantReputationRepository()
        reputation = make_reputation()
        event = make_reputation_event()

        saved = await repository.save_participant_reputation(reputation)
        inserted = await repository.save_reputation_event(event)
        duplicate = await repository.save_reputation_event(event)
        loaded = await repository.get_participant_reputation(USER_ID)

        self.assertEqual(saved.karma, 3)
        self.assertTrue(inserted)
        self.assertFalse(duplicate)
        self.assertTrue(await repository.has_reputation_event(event.event_key))
        self.assertEqual(loaded, reputation)

    async def test_spam_review_repository_round_trip_failure_and_retention(self):
        await database_module.initialize_db()
        repository = review_module.SpamReviewRepository()
        review = make_spam_review()

        saved = await repository.save_review(review)
        self.assertEqual(saved.message_text, "reviewed spam text")
        self.assertEqual(saved.audit_retention_until, NOW + timedelta(days=90))

        await repository.record_missing_permission_failure(REVIEW_KEY)
        failed = await repository.get_review(REVIEW_KEY)
        self.assertEqual(failed.recommended_action, "warn_missing_permissions")
        self.assertEqual(failed.action_status, "failed_missing_permissions")

        deleted_before_retention = await repository.delete_reviews_due_for_audit_retention(
            NOW + timedelta(days=1)
        )
        self.assertEqual(deleted_before_retention, 0)

        deleted_after_retention = await repository.delete_reviews_due_for_audit_retention(
            NOW + timedelta(days=91)
        )
        self.assertEqual(deleted_after_retention, 1)
        self.assertIsNone(await repository.get_review(REVIEW_KEY))

    async def test_spam_vote_session_repository_votes_close_and_expire(self):
        await database_module.initialize_db()
        repository = vote_module.SpamVoteSessionRepository()
        session = make_vote_session()

        saved = await repository.save_session(session)
        self.assertEqual(saved.target_message.voting_message_id, 77)

        voted_spam = await repository.record_vote(
            VOTE_SESSION_KEY,
            voter_telegram_user_id=100,
            choice="spam",
            voted_at=NOW,
        )
        self.assertEqual(voted_spam.votes.spam_count, 1)

        changed_vote = await repository.record_vote(
            VOTE_SESSION_KEY,
            voter_telegram_user_id=100,
            choice="not_spam",
            voted_at=NOW + timedelta(seconds=1),
        )
        self.assertEqual(changed_vote.votes.spam_count, 0)
        self.assertEqual(changed_vote.votes.not_spam_count, 1)
        self.assertEqual(len(changed_vote.votes.voters), 1)

        atomic_vote = await repository.cast_vote(
            VOTE_SESSION_KEY,
            voter_telegram_user_id=101,
            choice="spam",
            voted_at=NOW + timedelta(seconds=2),
        )
        self.assertEqual(atomic_vote.outcome, "recorded")
        self.assertEqual(atomic_vote.session.votes.spam_count, 1)
        self.assertEqual(atomic_vote.session.votes.not_spam_count, 1)

        with self.assertRaises(RuntimeError):
            await repository.record_vote(
                f"telegram-group:{CHAT_ID}:message:999:spam-vote",
                voter_telegram_user_id=102,
                choice="spam",
                voted_at=NOW,
            )
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """
                SELECT COUNT(*)
                FROM SpamVotes
                WHERE vote_session_key = ?
                """,
                (f"telegram-group:{CHAT_ID}:message:999:spam-vote",),
            )
            self.assertEqual((await cursor.fetchone())[0], 0)

        active_sessions = await repository.list_active_sessions(NOW)
        self.assertEqual([item.vote_session_key for item in active_sessions], [VOTE_SESSION_KEY])

        closed = await repository.record_missing_permission_failure(
            VOTE_SESSION_KEY,
            closed_at=NOW + timedelta(minutes=5),
        )
        self.assertEqual(closed.status, "resolved_spam")
        self.assertEqual(closed.resolution_action_status, "failed_missing_permissions")
        self.assertEqual(closed.failure_error_code, "E503_TELEGRAM_PERMISSION_MISSING")

        expired_session = replace(
            make_vote_session(
                key=f"telegram-group:{CHAT_ID}:message:56:spam-vote",
                message_id=56,
            ),
            expires_at=NOW - timedelta(seconds=1),
        )
        await repository.save_session(expired_session)
        expired = await repository.expire_sessions(NOW)

        self.assertEqual([item.vote_session_key for item in expired], [expired_session.vote_session_key])
        self.assertEqual(expired[0].status, "expired")
        self.assertEqual(expired[0].resolution_action, "delete_vote_expired")

    async def test_spam_vote_resolution_claim_can_be_reclaimed_after_lease(self):
        await database_module.initialize_db()
        repository = vote_module.SpamVoteSessionRepository()
        pending = replace(
            make_vote_session(),
            status="resolved_spam",
            closed_at=NOW,
            resolution_reason="vote_threshold",
            resolution_action="delete_message_and_ban_author",
            resolution_action_status="not_attempted",
        )
        await repository.save_session(pending)

        claimed = await repository.claim_pending_resolution_action(
            VOTE_SESSION_KEY,
            claimed_at=NOW,
        )
        blocked = await repository.claim_pending_resolution_action(
            VOTE_SESSION_KEY,
            claimed_at=NOW + timedelta(minutes=1),
        )
        reclaimed = await repository.claim_pending_resolution_action(
            VOTE_SESSION_KEY,
            claimed_at=NOW + timedelta(minutes=6),
        )

        self.assertIsNotNone(claimed)
        self.assertIsNone(blocked)
        self.assertIsNotNone(reclaimed)
        self.assertIn(
            reclaimed,
            await repository.list_sessions_for_lifecycle(NOW + timedelta(minutes=6)),
        )

    async def test_spam_vote_save_does_not_downgrade_final_resolution(self):
        await database_module.initialize_db()
        repository = vote_module.SpamVoteSessionRepository()
        finalized = replace(
            make_vote_session(),
            status="resolved_not_spam",
            closed_at=NOW,
            resolution_reason="vote_threshold",
            resolution_action="delete_vote_only",
            resolution_action_status="succeeded",
        )
        stale = replace(finalized, resolution_action_status="not_attempted")

        await repository.save_session(finalized)
        saved = await repository.save_session(stale)

        self.assertEqual(saved.resolution_action_status, "succeeded")
        self.assertIsNone(saved.failure_error_code)

    async def _table_names(self, db: aiosqlite.Connection) -> set[str]:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
        return {row[0] for row in await cursor.fetchall()}

    async def _index_names(
        self, db: aiosqlite.Connection, table_name: str
    ) -> set[str]:
        cursor = await db.execute(f"PRAGMA index_list({table_name});")
        return {row[1] for row in await cursor.fetchall()}


def make_reputation() -> ParticipantReputation:
    return ParticipantReputation(
        id=f"reputation:{USER_ID}",
        reputation_key=f"telegram-user:{USER_ID}:reputation",
        created_at=NOW,
        updated_at=NOW,
        actor=TelegramUserActor(
            type="telegram_user",
            telegram_user_id=USER_ID,
            display_name="Author",
        ),
        telegram_user_id=USER_ID,
        karma=3,
        source="reply_thanks",
        last_event_id=f"reputation-event:{CHAT_ID}:{MESSAGE_ID}",
    )


def make_reputation_event() -> ReputationEvent:
    return ReputationEvent(
        id=f"reputation-event:{CHAT_ID}:{MESSAGE_ID}",
        event_key=f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:reply-thanks",
        event_type="reply_thanks_processed",
        created_at=NOW,
        telegram_chat_id=CHAT_ID,
        source_message_id=MESSAGE_ID,
        replied_message_id=54,
        actor_user_id=100,
        target_user_id=USER_ID,
        normalized_text="thanks",
        karma_delta=1,
        outcome="karma_incremented",
    )


def make_spam_review() -> SpamReview:
    return SpamReview(
        id=f"spam-review:{CHAT_ID}:{MESSAGE_ID}",
        review_key=REVIEW_KEY,
        created_at=NOW,
        owner=TelegramGroupOwner(telegram_chat_id=CHAT_ID, title="Test group"),
        target_message=TelegramMessageRef(
            telegram_chat_id=CHAT_ID,
            telegram_message_id=MESSAGE_ID,
            voting_message_id=77,
        ),
        author=SpamReviewAuthor(
            telegram_user_id=USER_ID,
            username="author",
            full_name="Review Author",
            display_name="Review Author",
            karma_at_review=0,
        ),
        message_text="reviewed spam text",
        eligibility=SpamReviewEligibility(
            conversation_mode_active=True,
            is_admin=False,
            is_bot=False,
            karma_gate="karma_non_positive",
            checked=True,
            high_risk_signals=("contains_url",),
        ),
        classifier=SpamClassifierReview(
            provider="voidai",
            model="gpt-5.5",
            fallback_to_primary_model=False,
        ),
        spam_probability=0.75,
        confidence=0.8,
        category="promo",
        short_reason="unsolicited promotion",
        verdict="needs_vote",
        recommended_action="warn_and_vote",
        action_status="not_attempted",
        audit_retention_until=NOW + timedelta(days=90),
    )


def make_vote_session(
    *,
    key: str = VOTE_SESSION_KEY,
    message_id: int = MESSAGE_ID,
) -> SpamVoteSession:
    return SpamVoteSession(
        id=f"spam-vote:{CHAT_ID}:{message_id}",
        vote_session_key=key,
        created_at=NOW,
        expires_at=NOW + timedelta(minutes=120),
        owner=TelegramGroupOwner(telegram_chat_id=CHAT_ID, title="Test group"),
        target_message=TelegramMessageRef(
            telegram_chat_id=CHAT_ID,
            telegram_message_id=message_id,
            voting_message_id=77,
        ),
        author=SpamVoteSessionAuthor(
            telegram_user_id=USER_ID,
            display_name="Vote Author",
        ),
        status="active",
        votes=SpamVoteTally(spam_count=0, not_spam_count=0, voters=()),
        thresholds=SpamVoteThresholds(),
    )


if __name__ == "__main__":
    unittest.main()
