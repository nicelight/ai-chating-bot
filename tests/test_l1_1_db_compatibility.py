import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from unittest.mock import patch

import aiosqlite

os.environ.setdefault("BOT_TOKEN", "test-bot-token")
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key")

import src.config as config_module
import src.database.database as database_module
import src.slices.daily_quiz.infrastructure.quiz_repository as quiz_module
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
from src.slices.daily_quiz.domain import DailyQuizQuestion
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
            patch.object(quiz_module, "DATABASE_PATH", self.db_path),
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

    async def test_spam_review_repository_preserves_openai_and_historical_voidai(self):
        await database_module.initialize_db()
        repository = review_module.SpamReviewRepository()
        for provider, model in (("voidai", "historical-model"), ("openai", "gpt-6-luna")):
            with self.subTest(provider=provider):
                review = replace(
                    make_spam_review(),
                    classifier=SpamClassifierReview(
                        provider=provider, model=model, fallback_to_primary_model=False,
                    ),
                )
                await repository.save_review(review)
                loaded = await repository.get_review(REVIEW_KEY)
                self.assertEqual(loaded.classifier, review.classifier)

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

    async def test_partial_legacy_runtime_tables_are_expanded_before_repository_use(self):
        await self._create_partial_legacy_runtime_tables()

        await database_module.initialize_db()
        await database_module.initialize_db()

        async with aiosqlite.connect(self.db_path) as db:
            self.assertTrue(
                {
                    "classifier_failure_error_code",
                    "target_voting_message_id",
                    "profanity_action_status",
                }.issubset(await self._column_names(db, "SpamReviews"))
            )
            self.assertTrue(
                {"resolution_action_status", "failure_error_code"}.issubset(
                    await self._column_names(db, "SpamVoteSessions")
                )
            )
            self.assertIn("voted_at", await self._column_names(db, "SpamVotes"))
            self.assertIn("knowledge_text", await self._column_names(db, "DailyQuizSessions"))
            self.assertIn("voted_at", await self._column_names(db, "DailyQuizVotes"))
            self.assertIn("updated_at", await self._column_names(db, "KnowledgeCrumbs"))

        review_repository = review_module.SpamReviewRepository()
        saved_review = await review_repository.save_review(make_spam_review())
        self.assertEqual(saved_review.review_key, REVIEW_KEY)

        vote_repository = vote_module.SpamVoteSessionRepository()
        legacy_session = await vote_repository.get_session(VOTE_SESSION_KEY)
        self.assertIsNotNone(legacy_session)
        self.assertEqual(legacy_session.votes.spam_count, 1)
        saved_vote_session = await vote_repository.save_session(
            make_vote_session(
                key=f"telegram-group:{CHAT_ID}:message:56:spam-vote",
                message_id=56,
            )
        )
        self.assertEqual(saved_vote_session.vote_session_key, f"telegram-group:{CHAT_ID}:message:56:spam-vote")

        quiz_repository = quiz_module.DailyQuizRepository()
        schedule = await quiz_repository.get_schedule(CHAT_ID, "2026-05-17")
        self.assertIsNotNone(schedule)
        legacy_quiz_session = await quiz_repository.get_session("legacy-quiz-session")
        self.assertIsNotNone(legacy_quiz_session)
        self.assertEqual(len(legacy_quiz_session.question.options), 5)
        created_quiz_session = await quiz_repository.create_session(
            session_key="daily-quiz:-1001234567890:message:702",
            telegram_chat_id=CHAT_ID,
            quiz_message_id=702,
            question=make_quiz_question(),
            created_at=NOW,
            closes_at=NOW + timedelta(minutes=10),
        )
        self.assertEqual(created_quiz_session.question.knowledge_text, "quiz knowledge")

    async def _create_partial_legacy_runtime_tables(self) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE ParticipantReputations (
                    telegram_user_id INTEGER,
                    karma INTEGER
                );
                """
            )
            await db.execute(
                "INSERT INTO ParticipantReputations (telegram_user_id, karma) VALUES (?, ?)",
                (USER_ID, 3),
            )
            await db.execute(
                """
                CREATE TABLE ProcessedReputationEvents (
                    event_key TEXT
                );
                """
            )
            await db.execute(
                "INSERT INTO ProcessedReputationEvents (event_key) VALUES (?)",
                ("legacy-event-key",),
            )
            await db.execute(
                """
                CREATE TABLE SpamReviews (
                    review_key TEXT,
                    created_at TEXT,
                    owner_type TEXT,
                    owner_telegram_chat_id INTEGER,
                    target_telegram_chat_id INTEGER,
                    target_telegram_message_id INTEGER,
                    author_display_name TEXT,
                    message_text TEXT,
                    eligibility_conversation_mode_active INTEGER,
                    eligibility_is_admin INTEGER,
                    eligibility_is_bot INTEGER,
                    eligibility_karma_gate TEXT,
                    eligibility_checked INTEGER,
                    verdict TEXT,
                    recommended_action TEXT,
                    audit_retention_until TEXT
                );
                """
            )
            await db.execute(
                """
                INSERT INTO SpamReviews (
                    review_key,
                    created_at,
                    owner_type,
                    owner_telegram_chat_id,
                    target_telegram_chat_id,
                    target_telegram_message_id,
                    author_display_name,
                    message_text,
                    eligibility_conversation_mode_active,
                    eligibility_is_admin,
                    eligibility_is_bot,
                    eligibility_karma_gate,
                    eligibility_checked,
                    verdict,
                    recommended_action,
                    audit_retention_until
                )
                VALUES (?, ?, 'telegram_group', ?, ?, ?, 'Legacy', 'legacy text',
                        1, 0, 0, 'karma_non_positive', 1, 'needs_vote',
                        'warn_and_vote', ?)
                """,
                (REVIEW_KEY, NOW.isoformat(), CHAT_ID, CHAT_ID, MESSAGE_ID, (NOW + timedelta(days=1)).isoformat()),
            )
            await db.execute(
                """
                CREATE TABLE SpamVoteSessions (
                    vote_session_key TEXT,
                    created_at TEXT,
                    expires_at TEXT,
                    owner_type TEXT,
                    owner_telegram_chat_id INTEGER,
                    target_telegram_chat_id INTEGER,
                    target_telegram_message_id INTEGER,
                    author_telegram_user_id INTEGER,
                    author_display_name TEXT,
                    status TEXT,
                    thresholds_not_spam_min_votes INTEGER,
                    thresholds_spam_min_votes INTEGER,
                    thresholds_vote_margin INTEGER,
                    thresholds_check_interval_seconds INTEGER,
                    thresholds_timeout_minutes INTEGER
                );
                """
            )
            await db.execute(
                """
                INSERT INTO SpamVoteSessions (
                    vote_session_key,
                    created_at,
                    expires_at,
                    owner_type,
                    owner_telegram_chat_id,
                    target_telegram_chat_id,
                    target_telegram_message_id,
                    author_telegram_user_id,
                    author_display_name,
                    status,
                    thresholds_not_spam_min_votes,
                    thresholds_spam_min_votes,
                    thresholds_vote_margin,
                    thresholds_check_interval_seconds,
                    thresholds_timeout_minutes
                )
                VALUES (?, ?, ?, 'telegram_group', ?, ?, ?, ?, 'Vote Author',
                        'active', 4, 3, 3, 60, 120)
                """,
                (
                    VOTE_SESSION_KEY,
                    NOW.isoformat(),
                    (NOW + timedelta(minutes=120)).isoformat(),
                    CHAT_ID,
                    CHAT_ID,
                    MESSAGE_ID,
                    USER_ID,
                ),
            )
            await db.execute(
                """
                CREATE TABLE SpamVotes (
                    vote_session_key TEXT,
                    voter_telegram_user_id INTEGER,
                    choice TEXT
                );
                """
            )
            await db.execute(
                "INSERT INTO SpamVotes (vote_session_key, voter_telegram_user_id, choice) VALUES (?, ?, 'spam')",
                (VOTE_SESSION_KEY, 100),
            )
            await db.execute(
                """
                CREATE TABLE DailyQuizSchedules (
                    telegram_chat_id INTEGER,
                    quiz_date TEXT,
                    scheduled_at TEXT,
                    status TEXT,
                    created_at TEXT
                );
                """
            )
            await db.execute(
                """
                INSERT INTO DailyQuizSchedules (
                    telegram_chat_id,
                    quiz_date,
                    scheduled_at,
                    status,
                    created_at
                )
                VALUES (?, '2026-05-17', ?, 'planned', ?)
                """,
                (CHAT_ID, NOW.isoformat(), NOW.isoformat()),
            )
            await db.execute(
                """
                CREATE TABLE DailyQuizSessions (
                    session_key TEXT,
                    telegram_chat_id INTEGER,
                    quiz_message_id INTEGER,
                    created_at TEXT,
                    closes_at TEXT,
                    status TEXT,
                    question TEXT,
                    options_json TEXT,
                    correct_option_index INTEGER
                );
                """
            )
            await db.execute(
                """
                INSERT INTO DailyQuizSessions (
                    session_key,
                    telegram_chat_id,
                    quiz_message_id,
                    created_at,
                    closes_at,
                    status,
                    question,
                    options_json,
                    correct_option_index
                )
                VALUES (?, ?, 701, ?, ?, 'active', 'legacy question',
                        '["A","B","C","D","E"]', 0)
                """,
                (
                    "legacy-quiz-session",
                    CHAT_ID,
                    NOW.isoformat(),
                    (NOW + timedelta(minutes=10)).isoformat(),
                ),
            )
            await db.execute(
                """
                CREATE TABLE DailyQuizVotes (
                    session_key TEXT,
                    voter_telegram_user_id INTEGER,
                    choice_index INTEGER
                );
                """
            )
            await db.execute(
                """
                INSERT INTO DailyQuizVotes (
                    session_key,
                    voter_telegram_user_id,
                    choice_index
                )
                VALUES ('legacy-quiz-session', 100, 0)
                """
            )
            await db.execute(
                """
                CREATE TABLE KnowledgeCrumbs (
                    telegram_user_id INTEGER,
                    crumbs INTEGER
                );
                """
            )
            await db.execute(
                "INSERT INTO KnowledgeCrumbs (telegram_user_id, crumbs) VALUES (100, 2)"
            )
            await db.commit()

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

    async def _column_names(
        self, db: aiosqlite.Connection, table_name: str
    ) -> set[str]:
        cursor = await db.execute(f"PRAGMA table_info({table_name});")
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


def make_quiz_question() -> DailyQuizQuestion:
    return DailyQuizQuestion(
        question="quiz question",
        options=("A", "B", "C", "D", "E"),
        correct_option_index=0,
        knowledge_text="quiz knowledge",
    )


if __name__ == "__main__":
    unittest.main()
