import unittest
from datetime import datetime, timedelta, timezone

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
from src.slices.anti_spam.domain.policy import (
    RecentMessageObservation,
    detect_high_risk_signals,
)


OBSERVED_AT = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)


class HighRiskSignalTests(unittest.TestCase):
    def test_detects_policy_v1_signals_from_text_and_recent_observations(self):
        recent = (
            RecentMessageObservation(
                telegram_user_id=42,
                text="Free money now https://t.me/+InviteCode",
                observed_at=OBSERVED_AT - timedelta(minutes=9),
            ),
        )

        signals = detect_high_risk_signals(
            message_text="Free   money now https://t.me/+InviteCode",
            telegram_user_id=42,
            observed_at=OBSERVED_AT,
            recent_messages=recent,
        )

        self.assertEqual(
            signals,
            (
                "contains_url",
                "contains_telegram_invite",
                "repeated_same_text_by_author_within_10_min",
                "contains_scam_keyword",
            ),
        )

    def test_repeat_signal_ignores_other_authors_and_old_messages(self):
        recent = (
            RecentMessageObservation(
                telegram_user_id=7,
                text="казино",
                observed_at=OBSERVED_AT - timedelta(minutes=1),
            ),
            RecentMessageObservation(
                telegram_user_id=42,
                text="казино",
                observed_at=OBSERVED_AT - timedelta(minutes=11),
            ),
        )

        signals = detect_high_risk_signals(
            message_text="казино",
            telegram_user_id=42,
            observed_at=OBSERVED_AT,
            recent_messages=recent,
        )

        self.assertEqual(signals, ("contains_scam_keyword",))

    def test_detects_ru_private_message_job_scam_pattern(self):
        signals = detect_high_risk_signals(
            message_text="подработка 2700 в день, пишите в лс",
            telegram_user_id=42,
            observed_at=OBSERVED_AT,
        )

        self.assertEqual(signals, ("contains_scam_keyword",))

    def test_detects_mostly_non_cyrillic_latin_text(self):
        signals = detect_high_risk_signals(
            message_text="你好世界!!!",
            telegram_user_id=42,
            observed_at=OBSERVED_AT,
        )

        self.assertEqual(signals, ("mostly_non_cyrillic_latin",))

    def test_mostly_non_cyrillic_latin_allows_symbols_digits_and_regular_text(self):
        for text in ("Привет, team! Цена 100?", "🔥🔥🔥 999 $$$ ✅"):
            with self.subTest(text=text):
                signals = detect_high_risk_signals(
                    message_text=text,
                    telegram_user_id=42,
                    observed_at=OBSERVED_AT,
                )

                self.assertEqual(signals, ())


class EligibilityTests(unittest.TestCase):
    def test_inactive_group_admin_and_non_user_authors_are_skipped(self):
        cases = (
            (
                AntiSpamDecisionInput(
                    conversation_mode_active=False,
                    is_admin=False,
                    is_bot=False,
                    karma=0,
                    message_text="https://example.com",
                    observed_at=OBSERVED_AT,
                    telegram_user_id=42,
                ),
                "conversation_inactive",
            ),
            (
                AntiSpamDecisionInput(
                    conversation_mode_active=True,
                    is_admin=True,
                    is_bot=False,
                    karma=0,
                    message_text="https://example.com",
                    observed_at=OBSERVED_AT,
                    telegram_user_id=42,
                ),
                "admin_exempt",
            ),
            (
                AntiSpamDecisionInput(
                    conversation_mode_active=True,
                    is_admin=False,
                    is_bot=False,
                    karma=0,
                    message_text="https://example.com",
                    observed_at=OBSERVED_AT,
                    telegram_user_id=None,
                ),
                "non_user_author_exempt",
            ),
        )

        for input_data, expected_gate in cases:
            with self.subTest(expected_gate=expected_gate):
                eligibility = evaluate_eligibility(input_data)
                self.assertFalse(eligibility.checked)
                self.assertEqual(eligibility.karma_gate, expected_gate)

    def test_bot_authors_are_checked_like_user_authors(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=True,
                karma=0,
                message_text="https://example.com",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )

        self.assertTrue(eligibility.checked)
        self.assertEqual(eligibility.karma_gate, "karma_non_positive")
        self.assertEqual(eligibility.high_risk_signals, ("contains_url",))

    def test_non_positive_karma_checks_every_text_message(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=0,
                message_text="hello",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )

        self.assertTrue(eligibility.checked)
        self.assertEqual(eligibility.karma_gate, "karma_non_positive")
        self.assertEqual(eligibility.high_risk_signals, ())

    def test_trusted_member_skips_before_karma_and_high_risk_gates(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=0,
                message_text="airdrop https://example.com",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
                member_first_seen_at=OBSERVED_AT - timedelta(days=3, seconds=1),
                member_message_count=6,
                member_was_seen_in_spam=False,
            )
        )

        self.assertFalse(eligibility.checked)
        self.assertEqual(eligibility.karma_gate, "trusted_member_skipped")
        self.assertEqual(
            eligibility.high_risk_signals,
            ("contains_url", "contains_scam_keyword"),
        )

    def test_trusted_member_skip_requires_all_group_member_state_fields(self):
        base = dict(
            conversation_mode_active=True,
            is_admin=False,
            is_bot=False,
            karma=0,
            message_text="hello",
            observed_at=OBSERVED_AT,
            telegram_user_id=42,
        )
        cases = (
            {"member_message_count": 5},
            {"member_first_seen_at": OBSERVED_AT - timedelta(days=3)},
            {"member_was_seen_in_spam": True},
        )

        for overrides in cases:
            values = {
                **base,
                "member_first_seen_at": OBSERVED_AT - timedelta(days=4),
                "member_message_count": 6,
                "member_was_seen_in_spam": False,
                **overrides,
            }
            with self.subTest(overrides=overrides):
                eligibility = evaluate_eligibility(AntiSpamDecisionInput(**values))
                self.assertTrue(eligibility.checked)
                self.assertEqual(eligibility.karma_gate, "karma_non_positive")

    def test_positive_karma_checks_only_high_risk_messages(self):
        clean = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=1,
                message_text="hello",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )
        risky = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=1,
                message_text="ставки",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )

        self.assertFalse(clean.checked)
        self.assertEqual(clean.karma_gate, "positive_karma_skipped")
        self.assertTrue(risky.checked)
        self.assertEqual(risky.karma_gate, "positive_karma_high_risk")
        self.assertEqual(risky.high_risk_signals, ("contains_scam_keyword",))

    def test_positive_karma_checks_ru_private_message_job_scam_pattern(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=3,
                message_text="подработка 2700 в день, пишите в лс",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )

        self.assertTrue(eligibility.checked)
        self.assertEqual(eligibility.karma_gate, "positive_karma_high_risk")
        self.assertEqual(eligibility.high_risk_signals, ("contains_scam_keyword",))

    def test_positive_karma_checks_mostly_non_cyrillic_latin_text(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=3,
                message_text="你好世界!!!",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )

        self.assertTrue(eligibility.checked)
        self.assertEqual(eligibility.karma_gate, "positive_karma_high_risk")
        self.assertEqual(eligibility.high_risk_signals, ("mostly_non_cyrillic_latin",))

    def test_non_positive_karma_still_checks_ru_private_message_job_scam_pattern(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=0,
                message_text="подработка 2700 в день, пишите в лс",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )

        self.assertTrue(eligibility.checked)
        self.assertEqual(eligibility.karma_gate, "karma_non_positive")
        self.assertEqual(eligibility.high_risk_signals, ("contains_scam_keyword",))


class ThresholdDecisionTests(unittest.TestCase):
    def test_non_positive_karma_threshold_matrix(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=0,
                message_text="hello",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )

        self.assertEqual(
            decide_spam_review(
                eligibility=eligibility, spam_probability=0.39, karma=0
            ).verdict,
            "allow",
        )
        self.assertEqual(
            decide_spam_review(
                eligibility=eligibility, spam_probability=0.4, karma=0
            ).recommended_action,
            "warn_and_vote",
        )
        self.assertEqual(
            decide_spam_review(
                eligibility=eligibility, spam_probability=0.8, karma=0
            ).recommended_action,
            "warn_and_vote",
        )
        auto_ban = decide_spam_review(
            eligibility=eligibility,
            spam_probability=0.81,
            karma=0,
        )
        self.assertEqual(auto_ban.verdict, "spam")
        self.assertEqual(auto_ban.recommended_action, "delete_and_ban")

    def test_positive_karma_high_risk_never_auto_bans(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=5,
                message_text="airdrop https://example.com",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )

        decision = decide_spam_review(
            eligibility=eligibility,
            spam_probability=0.99,
            karma=5,
        )

        self.assertEqual(decision.verdict, "needs_vote")
        self.assertEqual(decision.recommended_action, "warn_and_vote")

    def test_thresholds_are_injectable_from_config_values(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=0,
                message_text="hello",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )
        thresholds = SpamReviewThresholds(
            vote_threshold=0.5,
            auto_ban_threshold=0.9,
        )

        below_vote = decide_spam_review(
            eligibility=eligibility,
            spam_probability=0.49,
            karma=0,
            thresholds=thresholds,
        )
        below_auto_ban = decide_spam_review(
            eligibility=eligibility,
            spam_probability=0.89,
            karma=0,
            thresholds=thresholds,
        )
        auto_ban = decide_spam_review(
            eligibility=eligibility,
            spam_probability=0.91,
            karma=0,
            thresholds=thresholds,
        )

        self.assertEqual(below_vote.verdict, "allow")
        self.assertEqual(below_auto_ban.recommended_action, "warn_and_vote")
        self.assertEqual(auto_ban.recommended_action, "delete_and_ban")

    def test_review_thresholds_require_vote_below_auto_ban(self):
        with self.assertRaises(ValueError):
            SpamReviewThresholds(vote_threshold=0.8, auto_ban_threshold=0.8)

    def test_skipped_eligibility_does_not_require_probability(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=True,
                is_bot=False,
                karma=0,
                message_text="airdrop",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )

        decision = decide_spam_review(
            eligibility=eligibility,
            spam_probability=None,
            karma=0,
        )

        self.assertEqual(decision.verdict, "skipped")
        self.assertEqual(decision.recommended_action, "none")

    def test_missing_permission_is_representable_as_action_result(self):
        eligibility = evaluate_eligibility(
            AntiSpamDecisionInput(
                conversation_mode_active=True,
                is_admin=False,
                is_bot=False,
                karma=0,
                message_text="airdrop",
                observed_at=OBSERVED_AT,
                telegram_user_id=42,
            )
        )
        decision = decide_spam_review(
            eligibility=eligibility,
            spam_probability=0.9,
            karma=0,
        )

        failed = with_missing_permission(decision)

        self.assertEqual(failed.recommended_action, "warn_missing_permissions")
        self.assertEqual(failed.action_status, "failed_missing_permissions")
        self.assertEqual(
            failed.failure_error_code,
            "E503_TELEGRAM_PERMISSION_MISSING",
        )


class PublicMessageTests(unittest.TestCase):
    def test_display_name_prefers_username_full_name_then_user_id(self):
        self.assertEqual(
            display_name_for_author(
                SpamAuthorDisplay(
                    telegram_user_id=42,
                    username="author",
                    full_name="Author Name",
                )
            ),
            "@author",
        )
        self.assertEqual(
            display_name_for_author(
                SpamAuthorDisplay(telegram_user_id=42, full_name="Author Name")
            ),
            "Author Name",
        )
        self.assertEqual(
            display_name_for_author(SpamAuthorDisplay(telegram_user_id=42)),
            "42",
        )

    def test_public_messages_include_author_and_probability_but_not_reviewed_text(self):
        author = SpamAuthorDisplay(telegram_user_id=42, full_name="Author Name")
        reviewed_text = "free money secret payload"

        messages = (
            build_voting_warning(author=author, spam_probability=0.456),
            build_auto_ban_warning(author=author, spam_probability=0.91),
            build_missing_permission_warning(author=author, spam_probability=0.8),
        )

        for message in messages:
            with self.subTest(message=message):
                self.assertIn("Author Name", message)
                self.assertNotIn(reviewed_text, message)
        self.assertIn("46%", messages[0])
        self.assertIn("91%", messages[1])
        self.assertIn("80%", messages[2])

    def test_auto_ban_warning_includes_username_and_full_name_when_available(self):
        message = build_auto_ban_warning(
            author=SpamAuthorDisplay(
                telegram_user_id=42,
                username="author",
                full_name="Author Name",
            ),
            spam_probability=0.95,
        )

        self.assertIn("@author (Author Name)", message)
        self.assertIn("забанен за спам", message)


if __name__ == "__main__":
    unittest.main()
