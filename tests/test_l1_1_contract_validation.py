import unittest
from datetime import datetime, timezone

from src.contracts import (
    ParticipantReputation,
    ParticipantReputationSource,
    SpamClassifierReview,
    SpamReview,
    SpamReviewAction,
    SpamReviewAuthor,
    SpamReviewEligibility,
    SpamReviewVerdict,
    SpamVote,
    SpamVoteChoice,
    SpamVoteResolutionAction,
    SpamVoteResolutionActionStatus,
    SpamVoteSession,
    SpamVoteSessionAuthor,
    SpamVoteSessionStatus,
    SpamVoteTally,
    SpamVoteThresholds,
    TelegramGroupOwner,
    TelegramMessageRef,
    TelegramUserActor,
)


CREATED_AT = datetime(2026, 4, 29, tzinfo=timezone.utc)
EXPIRES_AT = datetime(2026, 4, 29, 2, tzinfo=timezone.utc)
OWNER = TelegramGroupOwner(telegram_chat_id=-1001234567890, title="Test group")
ACTOR = TelegramUserActor(type="telegram_user", telegram_user_id=42)
REVIEW_AUTHOR = SpamReviewAuthor(
    display_name="Review Author",
    telegram_user_id=42,
    username="author",
    full_name="Review Author",
)
VOTE_AUTHOR = SpamVoteSessionAuthor(telegram_user_id=42, display_name="Vote Author")
TARGET_MESSAGE = TelegramMessageRef(
    telegram_chat_id=-1001234567890,
    telegram_message_id=55,
)


def make_participant_reputation(**overrides):
    values = {
        "id": "reputation-1",
        "reputation_key": "telegram-user:42:reputation",
        "created_at": CREATED_AT,
        "actor": ACTOR,
        "telegram_user_id": 42,
        "karma": 3,
        "source": "reply_thanks",
    }
    values.update(overrides)
    return ParticipantReputation(**values)


def make_spam_review(**overrides):
    values = {
        "id": "review-1",
        "review_key": "telegram-group:-1001234567890:message:55:spam-review",
        "created_at": CREATED_AT,
        "owner": OWNER,
        "target_message": TARGET_MESSAGE,
        "author": REVIEW_AUTHOR,
        "message_text": "spammy text",
        "eligibility": SpamReviewEligibility(
            conversation_mode_active=True,
            is_admin=False,
            is_bot=False,
            karma_gate="karma_non_positive",
            checked=True,
            high_risk_signals=("contains_url",),
        ),
        "verdict": "needs_vote",
        "recommended_action": "warn_and_vote",
        "audit_retention_until": EXPIRES_AT,
        "classifier": SpamClassifierReview(provider="voidai", model="gpt-5.5"),
        "spam_probability": 0.75,
        "confidence": 0.8,
        "category": "promo",
        "short_reason": "unsolicited promotion",
        "action_status": "not_attempted",
    }
    values.update(overrides)
    return SpamReview(**values)


def make_spam_vote_session(**overrides):
    values = {
        "id": "vote-session-1",
        "vote_session_key": "telegram-group:-1001234567890:message:55:spam-vote",
        "created_at": CREATED_AT,
        "expires_at": EXPIRES_AT,
        "owner": OWNER,
        "target_message": TARGET_MESSAGE,
        "author": VOTE_AUTHOR,
        "status": "active",
        "votes": SpamVoteTally(
            spam_count=1,
            not_spam_count=0,
            voters=(
                SpamVote(
                    telegram_user_id=42,
                    choice="spam",
                    voted_at=CREATED_AT,
                ),
            ),
        ),
        "thresholds": SpamVoteThresholds(),
    }
    values.update(overrides)
    return SpamVoteSession(**values)


class ParticipantReputationValidationTests(unittest.TestCase):
    def test_top_level_exports_reputation_type_alias(self):
        self.assertIsNotNone(ParticipantReputationSource)

    def test_accepts_valid_contract(self):
        reputation = make_participant_reputation(
            updated_at=EXPIRES_AT,
            last_event_id="event:" + ("a" * 154),
        )

        self.assertEqual(reputation.reputation_key, "telegram-user:42:reputation")
        self.assertEqual(reputation.source, "reply_thanks")

    def test_rejects_invalid_identifiers(self):
        invalid_values = (
            {"id": "bad id"},
            {"id": "a" * 129},
            {"reputation_key": "telegram-user:0:reputation"},
            {"reputation_key": "telegram-group:42:reputation"},
            {"last_event_id": "bad id"},
            {"last_event_id": "a" * 161},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_participant_reputation(**overrides)

    def test_rejects_invalid_actor_user_and_source(self):
        invalid_values = (
            {"actor": TelegramUserActor(type="telegram_user", telegram_user_id=1), "telegram_user_id": 0},
            {"source": "unknown"},
            {"created_at": "2026-04-29T00:00:00Z"},
            {"created_at": datetime(2026, 4, 29)},
            {"updated_at": "2026-04-29T00:00:00Z"},
            {"updated_at": datetime(2026, 4, 29)},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_participant_reputation(**overrides)

        with self.assertRaises(ValueError):
            TelegramUserActor(type="bot", telegram_user_id=42)
        with self.assertRaises(ValueError):
            TelegramUserActor(type="telegram_user", telegram_user_id=42, display_name="")


class SpamReviewValidationTests(unittest.TestCase):
    def test_top_level_exports_review_type_aliases(self):
        self.assertIsNotNone(SpamReviewAction)
        self.assertIsNotNone(SpamReviewVerdict)

    def test_accepts_classifier_failed_contract(self):
        review = make_spam_review(
            verdict="classifier_failed",
            recommended_action="none",
            classifier=SpamClassifierReview(provider="voidai", model="gpt-5.5"),
            spam_probability=None,
            confidence=None,
            category=None,
            short_reason=None,
            classifier_failure_error_code="E502_LLM_PROVIDER_ERROR",
            action_status="failed_provider_error",
        )

        self.assertEqual(review.verdict, "classifier_failed")
        self.assertEqual(review.recommended_action, "none")
        self.assertEqual(review.action_status, "failed_provider_error")

    def test_rejects_invalid_identifiers_and_message_text(self):
        invalid_values = (
            {"id": "bad id"},
            {"id": "a" * 161},
            {"review_key": "telegram-group:abc:message:55:spam-review"},
            {"review_key": "telegram-group:-1001234567890:message:0:spam-review"},
            {"review_key": "x" * 201},
            {"message_text": ""},
            {"message_text": "a" * 4097},
            {"created_at": "2026-04-29T00:00:00Z"},
            {"created_at": datetime(2026, 4, 29)},
            {"audit_retention_until": "2026-04-29T00:00:00Z"},
            {"audit_retention_until": datetime(2026, 4, 29)},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_review(**overrides)

    def test_rejects_invalid_probabilities_and_enums(self):
        with self.assertRaises(ValueError):
            make_spam_review(spam_probability=-0.1)
        with self.assertRaises(ValueError):
            make_spam_review(confidence=1.1)

        invalid_values = (
            {"verdict": "maybe"},
            {"recommended_action": "ban"},
            {"category": "malware"},
            {"short_reason": ""},
            {"short_reason": "a" * 241},
            {"action_status": "failed"},
        )
        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_review(**overrides)

    def test_rejects_invalid_classifier_metadata(self):
        with self.assertRaises(ValueError):
            SpamClassifierReview(provider="unsupported", model="gpt-5.5")
        with self.assertRaises(ValueError):
            SpamClassifierReview(provider="voidai", model="")
        with self.assertRaises(ValueError):
            SpamClassifierReview(provider="voidai", model="a" * 129)

    def test_accepts_openai_and_historical_voidai_classifier_metadata(self):
        for provider in ("openai", "voidai", "deterministic_policy"):
            with self.subTest(provider=provider):
                classifier = SpamClassifierReview(provider=provider, model="model-name")
                self.assertEqual(classifier.provider, provider)

    def test_requires_classifier_when_eligible(self):
        with self.assertRaises(ValueError):
            make_spam_review(classifier=None)

    def test_requires_classifier_fields_for_non_failure_verdicts(self):
        invalid_values = (
            {"spam_probability": None},
            {"confidence": None},
            {"category": None},
            {"short_reason": None},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_review(**overrides)

    def test_does_not_accept_nested_classifier_result_fields(self):
        with self.assertRaises(TypeError):
            SpamClassifierReview(
                provider="voidai",
                model="gpt-5.5",
                spam_probability=0.8,
            )

    def test_requires_provider_error_for_classifier_failed(self):
        invalid_values = (
            {"classifier_failure_error_code": None},
            {"classifier_failure_error_code": "E500_UNKNOWN"},
            {"recommended_action": "warn_and_vote"},
            {"action_status": "not_attempted"},
            {"spam_probability": 0.95},
            {"confidence": 0.9},
            {"category": "promo"},
            {"short_reason": "provider failed"},
        )

        for overrides in invalid_values:
            values = dict(
                verdict="classifier_failed",
                recommended_action="none",
                action_status="failed_provider_error",
                classifier=SpamClassifierReview(provider="voidai", model="gpt-5.5"),
                spam_probability=None,
                confidence=None,
                category=None,
                short_reason=None,
                classifier_failure_error_code="E502_LLM_PROVIDER_ERROR",
            )
            values.update(overrides)
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_review(**values)

    def test_rejects_invalid_eligibility_and_author(self):
        eligibility = SpamReviewEligibility(
            conversation_mode_active=True,
            is_admin=False,
            is_bot=False,
            karma_gate="positive_karma_high_risk",
            checked=True,
            high_risk_signals=("mostly_non_cyrillic_latin",),
        )
        self.assertEqual(
            eligibility.high_risk_signals,
            ("mostly_non_cyrillic_latin",),
        )

        invalid_eligibility_values = (
            {
                "conversation_mode_active": True,
                "is_admin": False,
                "is_bot": False,
                "karma_gate": "unknown",
                "checked": True,
            },
            {
                "conversation_mode_active": True,
                "is_admin": False,
                "is_bot": False,
                "karma_gate": "karma_non_positive",
                "checked": True,
                "high_risk_signals": ("contains_url", "contains_url"),
            },
            {
                "conversation_mode_active": True,
                "is_admin": False,
                "is_bot": False,
                "karma_gate": "karma_non_positive",
                "checked": True,
                "high_risk_signals": ("unknown",),
            },
        )

        for values in invalid_eligibility_values:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    SpamReviewEligibility(**values)

        with self.assertRaises(ValueError):
            SpamReviewAuthor(display_name="")
        with self.assertRaises(ValueError):
            SpamReviewAuthor(display_name="x", telegram_user_id=0)
        with self.assertRaises(ValueError):
            SpamReviewAuthor(display_name="x", username="a" * 65)
        with self.assertRaises(ValueError):
            SpamReviewAuthor(display_name="x", full_name="a" * 256)


class SpamVoteSessionValidationTests(unittest.TestCase):
    def test_top_level_exports_vote_type_aliases(self):
        self.assertIsNotNone(SpamVoteChoice)
        self.assertIsNotNone(SpamVoteResolutionAction)
        self.assertIsNotNone(SpamVoteResolutionActionStatus)
        self.assertIsNotNone(SpamVoteSessionStatus)

    def test_accepts_active_session_without_resolution_fields(self):
        session = make_spam_vote_session()

        self.assertEqual(session.status, "active")
        self.assertIsNone(session.resolution_action)
        self.assertIsNone(session.resolution_action_status)
        self.assertIsNone(session.failure_error_code)

    def test_accepts_closed_failed_resolution_with_error_code(self):
        session = make_spam_vote_session(
            status="resolved_spam",
            closed_at=EXPIRES_AT,
            resolution_reason="vote_threshold",
            resolution_action="delete_message_and_ban_author",
            resolution_action_status="failed_missing_permissions",
            failure_error_code="E503_TELEGRAM_PERMISSION_MISSING",
        )

        self.assertEqual(session.status, "resolved_spam")

    def test_rejects_invalid_identifiers(self):
        invalid_values = (
            {"id": "bad id"},
            {"id": "a" * 161},
            {"vote_session_key": "telegram-group:abc:message:55:spam-vote"},
            {"vote_session_key": "telegram-group:-1001234567890:message:0:spam-vote"},
            {"vote_session_key": "x" * 201},
            {"created_at": "2026-04-29T00:00:00Z"},
            {"created_at": datetime(2026, 4, 29)},
            {"expires_at": "2026-04-29T00:00:00Z"},
            {"expires_at": datetime(2026, 4, 29)},
            {"closed_at": "2026-04-29T00:00:00Z"},
            {"closed_at": datetime(2026, 4, 29)},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_vote_session(**overrides)

    def test_rejects_invalid_vote_counts_and_voters(self):
        invalid_vote_counts = (
            {"spam_count": -1, "not_spam_count": 0},
            {"spam_count": 0, "not_spam_count": -1},
        )

        for values in invalid_vote_counts:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    SpamVoteTally(**values)

        duplicate_voter = SpamVote(
            telegram_user_id=42,
            choice="spam",
            voted_at=CREATED_AT,
        )
        with self.assertRaises(ValueError):
            SpamVoteTally(
                spam_count=2,
                not_spam_count=0,
                voters=(duplicate_voter, duplicate_voter),
            )

        with self.assertRaises(ValueError):
            SpamVote(telegram_user_id=0, choice="spam", voted_at=CREATED_AT)
        with self.assertRaises(ValueError):
            SpamVote(telegram_user_id=42, choice="unknown", voted_at=CREATED_AT)
        with self.assertRaises(ValueError):
            SpamVote(telegram_user_id=42, choice="spam", voted_at="2026-04-29T00:00:00Z")
        with self.assertRaises(ValueError):
            SpamVote(telegram_user_id=42, choice="spam", voted_at=datetime(2026, 4, 29))

    def test_rejects_invalid_target_message_and_author(self):
        with self.assertRaises(ValueError):
            TelegramMessageRef(telegram_chat_id=-1001234567890, telegram_message_id=0)
        with self.assertRaises(ValueError):
            TelegramMessageRef(
                telegram_chat_id=-1001234567890,
                telegram_message_id=55,
                voting_message_id=0,
            )
        with self.assertRaises(ValueError):
            SpamVoteSessionAuthor(telegram_user_id=0, display_name="x")
        with self.assertRaises(ValueError):
            SpamVoteSessionAuthor(telegram_user_id=42, display_name="")

    def test_rejects_invalid_vote_thresholds(self):
        with self.assertRaises(ValueError):
            SpamVoteThresholds(spam_min_votes=4)
        with self.assertRaises(ValueError):
            SpamVoteThresholds(check_interval_seconds=0)
        with self.assertRaises(ValueError):
            SpamVoteThresholds(timeout_minutes=0)

        thresholds = SpamVoteThresholds(check_interval_seconds=5, timeout_minutes=15)
        self.assertEqual(thresholds.check_interval_seconds, 5)
        self.assertEqual(thresholds.timeout_minutes, 15)

    def test_requires_resolution_fields_for_closed_statuses(self):
        closed_statuses = ("resolved_spam", "resolved_not_spam", "expired")

        for status in closed_statuses:
            with self.subTest(status=status):
                with self.assertRaises(ValueError):
                    make_spam_vote_session(status=status)

    def test_requires_failure_error_code_for_failed_action(self):
        with self.assertRaises(ValueError):
            make_spam_vote_session(
                status="resolved_spam",
                closed_at=EXPIRES_AT,
                resolution_reason="vote_threshold",
                resolution_action="delete_message_and_ban_author",
                resolution_action_status="failed_missing_permissions",
            )

    def test_rejects_invalid_resolution_enums_and_failure_codes(self):
        invalid_values = (
            {
                "status": "resolved_spam",
                "closed_at": EXPIRES_AT,
                "resolution_action": "delete_and_ban",
                "resolution_action_status": "succeeded",
            },
            {
                "status": "resolved_spam",
                "closed_at": EXPIRES_AT,
                "resolution_action": "delete_vote_only",
                "resolution_action_status": "failed_provider_error",
                "failure_error_code": "E500_UNKNOWN",
            },
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_vote_session(**overrides)

    def test_rejects_invalid_active_resolution_enums_and_failure_codes(self):
        invalid_values = (
            {"resolution_action": "delete_and_ban"},
            {"resolution_action_status": "failed"},
            {"failure_error_code": "E500_UNKNOWN"},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_vote_session(**overrides)


if __name__ == "__main__":
    unittest.main()
