import unittest
from datetime import datetime, timezone

from src.contracts import (
    ReputationEvent,
    SpamActionEvent,
    SpamReviewEvent,
    SpamVoteEvent,
)


CREATED_AT = datetime(2026, 4, 29, tzinfo=timezone.utc)
CHAT_ID = -1001234567890
MESSAGE_ID = 55


def make_reputation_event(**overrides):
    values = {
        "id": "reputation-event-1",
        "event_key": f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:reputation-event",
        "event_type": "reply_thanks_processed",
        "created_at": CREATED_AT,
        "telegram_chat_id": CHAT_ID,
        "source_message_id": MESSAGE_ID,
        "replied_message_id": 54,
        "actor_user_id": 42,
        "target_user_id": 43,
        "normalized_text": "thanks",
        "karma_delta": 1,
        "outcome": "karma_incremented",
    }
    values.update(overrides)
    return ReputationEvent(**values)


def make_spam_review_event(**overrides):
    values = {
        "id": "spam-review-event-1",
        "event_key": f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:spam-review-event",
        "event_type": "spam_review_completed",
        "created_at": CREATED_AT,
        "review_key": f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:spam-review",
        "telegram_chat_id": CHAT_ID,
        "telegram_message_id": MESSAGE_ID,
        "author_user_id": 42,
        "author_display_name": "Spam Author",
        "message_text_retained": True,
        "eligibility_checked": True,
        "eligibility_karma_gate": "karma_non_positive",
        "high_risk_signals": ("contains_url",),
        "spam_probability": 0.72,
        "model": "gpt-5.5",
        "outcome": "vote_started",
    }
    values.update(overrides)
    return SpamReviewEvent(**values)


def make_spam_vote_event(**overrides):
    values = {
        "id": "spam-vote-event-1",
        "event_key": (
            f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:"
            "spam-vote-event:spam_vote_recorded:42"
        ),
        "event_type": "spam_vote_recorded",
        "created_at": CREATED_AT,
        "vote_session_key": f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:spam-vote",
        "telegram_chat_id": CHAT_ID,
        "target_message_id": MESSAGE_ID,
        "voter_user_id": 42,
        "choice": "spam",
        "spam_count": 1,
        "not_spam_count": 0,
        "outcome": "vote_accepted",
    }
    values.update(overrides)
    return SpamVoteEvent(**values)


def make_spam_action_event(**overrides):
    values = {
        "id": "spam-action-event-1",
        "event_key": (
            f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:"
            "spam-action:delete_reviewed_message"
        ),
        "event_type": "spam_action_attempted",
        "created_at": CREATED_AT,
        "telegram_chat_id": CHAT_ID,
        "target_message_id": MESSAGE_ID,
        "target_user_id": 42,
        "action": "delete_reviewed_message",
        "status": "succeeded",
    }
    values.update(overrides)
    return SpamActionEvent(**values)


class ReputationEventValidationTests(unittest.TestCase):
    def test_accepts_valid_increment_and_duplicate_events(self):
        incremented = make_reputation_event()
        duplicate = make_reputation_event(
            id="reputation-event-2",
            karma_delta=0,
            outcome="duplicate_event",
        )

        self.assertEqual(incremented.event_type, "reply_thanks_processed")
        self.assertEqual(duplicate.karma_delta, 0)

    def test_accepts_reaction_thumbs_up_event(self):
        event = make_reputation_event(
            event_key=(
                f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:"
                "reputation-event:reaction-thumbs-up:42"
            ),
            event_type="reaction_thumbs_up_processed",
            normalized_text="thumbs_up",
            replied_message_id=None,
        )

        self.assertEqual(event.event_type, "reaction_thumbs_up_processed")

    def test_accepts_reaction_thumbs_down_event(self):
        event = make_reputation_event(
            event_key=(
                f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:"
                "reputation-event:reaction-thumbs-down:42"
            ),
            event_type="reaction_thumbs_down_processed",
            normalized_text="thumbs_down",
            karma_delta=-1,
            outcome="karma_decremented",
            replied_message_id=None,
        )

        self.assertEqual(event.event_type, "reaction_thumbs_down_processed")

    def test_rejects_schema_drift(self):
        invalid_values = (
            {"id": "bad id"},
            {"event_key": f"telegram-group:{CHAT_ID}:message:0:reputation-event"},
            {"event_key": f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:reply-thanks"},
            {
                "event_key": (
                    f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:"
                    "reputation-event:reaction-thumbs-up:0"
                )
            },
            {"event_type": "reply_thanks"},
            {"created_at": "2026-04-29T00:00:00Z"},
            {"created_at": datetime(2026, 4, 29)},
            {"source_message_id": 0},
            {"replied_message_id": 0},
            {"actor_user_id": 0},
            {"target_user_id": 0},
            {"telegram_chat_id": True},
            {"normalized_text": ""},
            {"normalized_text": "a" * 65},
            {"karma_delta": 2},
            {"outcome": "unknown"},
            {"karma_delta": 0, "outcome": "karma_incremented"},
            {"karma_delta": 0, "outcome": "karma_decremented"},
            {"karma_delta": 1, "outcome": "duplicate_event"},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_reputation_event(**overrides)

        with self.assertRaises(TypeError):
            ReputationEvent(extra_field=True, **make_reputation_event().__dict__)


class SpamReviewEventValidationTests(unittest.TestCase):
    def test_accepts_valid_review_outcomes(self):
        skipped = make_spam_review_event(
            id="spam-review-event-2",
            spam_probability=None,
            model=None,
            outcome="skipped",
        )
        failed = make_spam_review_event(
            id="spam-review-event-3",
            spam_probability=None,
            model=None,
            outcome="classifier_failed",
            error_code="E502_LLM_PROVIDER_ERROR",
        )

        self.assertEqual(skipped.outcome, "skipped")
        self.assertEqual(failed.error_code, "E502_LLM_PROVIDER_ERROR")

    def test_preserves_review_eligibility_diagnostics(self):
        event = make_spam_review_event(
            eligibility_karma_gate="positive_karma_high_risk",
            high_risk_signals=(
                "contains_scam_keyword",
                "mostly_non_cyrillic_latin",
            ),
        )

        self.assertEqual(event.eligibility_karma_gate, "positive_karma_high_risk")
        self.assertEqual(
            event.high_risk_signals,
            ("contains_scam_keyword", "mostly_non_cyrillic_latin"),
        )

    def test_requires_classifier_fields_for_reviewed_outcomes(self):
        for outcome in ("allowed", "vote_started", "auto_action_requested"):
            with self.subTest(outcome=outcome, field="spam_probability"):
                with self.assertRaises(ValueError):
                    make_spam_review_event(outcome=outcome, spam_probability=None)
            with self.subTest(outcome=outcome, field="model"):
                with self.assertRaises(ValueError):
                    make_spam_review_event(outcome=outcome, model=None)

    def test_rejects_invalid_fields_and_requires_error_code_for_failure(self):
        invalid_values = (
            {"event_key": f"telegram-group:{CHAT_ID}:message:0:spam-review-event"},
            {"event_type": "spam_review_failed"},
            {"review_key": f"telegram-group:{CHAT_ID}:message:0:spam-review"},
            {"telegram_message_id": 0},
            {"author_user_id": 0},
            {"author_display_name": ""},
            {"author_display_name": "a" * 256},
            {"message_text_retained": "yes"},
            {"eligibility_checked": 1},
            {"eligibility_karma_gate": "unknown"},
            {"high_risk_signals": ("contains_url", "contains_url")},
            {"high_risk_signals": ("unknown",)},
            {"spam_probability": -0.1},
            {"spam_probability": 1.1},
            {"model": ""},
            {"model": "a" * 129},
            {"outcome": "unknown"},
            {"error_code": "E500_UNKNOWN"},
            {"action_event_key": "bad key"},
            {"outcome": "classifier_failed", "spam_probability": None, "model": None},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_review_event(**overrides)


class SpamVoteEventValidationTests(unittest.TestCase):
    def test_accepts_valid_vote_and_failed_resolution_events(self):
        recorded = make_spam_vote_event()
        already_started = make_spam_vote_event(
            id="spam-vote-event-duplicate-start",
            event_key=(
                f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:"
                "spam-vote-event:spam_vote_started:system"
            ),
            event_type="spam_vote_started",
            voter_user_id=None,
            choice=None,
            outcome="vote_already_started",
        )
        failed_resolution = make_spam_vote_event(
            id="spam-vote-event-2",
            event_type="spam_vote_resolved",
            outcome="resolved_spam",
            resolution_reason="vote_threshold",
            resolution_action_status="failed_missing_permissions",
            failure_error_code="E503_TELEGRAM_PERMISSION_MISSING",
        )

        self.assertEqual(recorded.choice, "spam")
        self.assertEqual(already_started.outcome, "vote_already_started")
        self.assertEqual(failed_resolution.outcome, "resolved_spam")

    def test_rejects_invalid_fields_and_requires_failed_resolution_code(self):
        invalid_values = (
            {"event_key": f"telegram-group:{CHAT_ID}:message:0:spam-vote-event:x"},
            {"event_type": "spam_vote_closed"},
            {"vote_session_key": f"telegram-group:{CHAT_ID}:message:0:spam-vote"},
            {"target_message_id": 0},
            {"voter_user_id": 0},
            {"choice": "maybe"},
            {"spam_count": -1},
            {"not_spam_count": -1},
            {"outcome": "unknown"},
            {"resolution_action_status": "failed"},
            {"failure_error_code": "E500_UNKNOWN"},
            {"resolution_action_status": "failed_provider_error"},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_vote_event(**overrides)


class SpamActionEventValidationTests(unittest.TestCase):
    def test_accepts_valid_success_and_failed_action_events(self):
        succeeded = make_spam_action_event(visible_reply="Removed.")
        failed = make_spam_action_event(
            id="spam-action-event-2",
            status="failed_provider_error",
            error_code="E503_TELEGRAM_PROVIDER_ERROR",
        )

        self.assertEqual(succeeded.status, "succeeded")
        self.assertEqual(failed.error_code, "E503_TELEGRAM_PROVIDER_ERROR")

    def test_rejects_invalid_fields_and_requires_error_code_for_failure(self):
        invalid_values = (
            {"event_key": f"telegram-group:{CHAT_ID}:message:0:spam-action:x"},
            {"event_type": "spam_action"},
            {"telegram_chat_id": False},
            {"target_message_id": 0},
            {"target_user_id": 0},
            {"action": "delete_everything"},
            {"status": "failed"},
            {"error_code": "E500_UNKNOWN"},
            {"visible_reply": ""},
            {"visible_reply": "a" * 4097},
            {"status": "failed_missing_permissions"},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_action_event(**overrides)


if __name__ == "__main__":
    unittest.main()
