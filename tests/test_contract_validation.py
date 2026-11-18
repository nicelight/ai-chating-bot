import unittest
from datetime import datetime, timezone

from src.contracts import (
    AdminPolicy,
    Cadence,
    ConversationSession,
    GroupControlProfile,
    SpamActor,
    SpamActorType,
    SpamAssessment,
    RecommendedSpamAction,
    SpamTarget,
    SpamTargetType,
    SpamVerdict,
    TelegramGroupOwner,
)
from src.contracts.telegram import (
    normalize_group_username,
    normalize_user_username,
    parse_public_group_username,
    parse_telegram_user_username,
)


CREATED_AT = datetime(2026, 4, 29, tzinfo=timezone.utc)
OWNER = TelegramGroupOwner(telegram_chat_id=-1001234567890, title="Test group")


class TelegramPublicGroupUsernameTests(unittest.TestCase):
    def test_normalizes_plain_group_usernames(self):
        self.assertEqual(normalize_group_username("  @Public_123  "), "@public_123")
        self.assertEqual(normalize_group_username("  Public_123  "), "@public_123")
        self.assertIsNone(normalize_group_username(""))

    def test_parses_supported_public_group_inputs(self):
        self.assertEqual(parse_public_group_username("@Public_123"), "@public_123")
        self.assertEqual(
            parse_public_group_username("https://t.me/Public_123/"),
            "@public_123",
        )
        self.assertEqual(
            parse_public_group_username("http://web.telegram.org/k/#@Public_123"),
            "@public_123",
        )

    def test_rejects_invalid_public_group_inputs(self):
        self.assertIsNone(parse_public_group_username("@abcd"))
        self.assertIsNone(parse_public_group_username("Public_123"))
        self.assertIsNone(parse_public_group_username("https://example.com/Public_123"))


class TelegramUserUsernameTests(unittest.TestCase):
    def test_normalizes_user_usernames(self):
        self.assertEqual(normalize_user_username("  @User_123  "), "@user_123")
        self.assertEqual(normalize_user_username("  User_123  "), "@user_123")
        self.assertIsNone(normalize_user_username(""))

    def test_parses_only_at_usernames(self):
        self.assertEqual(parse_telegram_user_username("@User_123"), "@user_123")
        self.assertIsNone(parse_telegram_user_username("User_123"))
        self.assertIsNone(parse_telegram_user_username("@abcd"))


def make_group_control_profile(**overrides):
    values = {
        "id": "profile-1",
        "profile_key": "telegram-group:-1001234567890:control",
        "created_at": CREATED_AT,
        "owner": OWNER,
        "telegram_chat_id": -1001234567890,
        "controlled_slices": ("conversation_assistant",),
        "admin_policy": AdminPolicy(),
        "replies_cap": 2,
        "redirection_group": "@Public_123",
    }
    values.update(overrides)
    return GroupControlProfile(**values)


def make_conversation_session(**overrides):
    values = {
        "id": "session-1",
        "session_key": "telegram-group:-1001234567890:conversation",
        "created_at": CREATED_AT,
        "owner": OWNER,
        "telegram_chat_id": -1001234567890,
        "assistant_status": "active",
        "cadence": Cadence(message_period=1, inactivity_timeout_seconds=5),
    }
    values.update(overrides)
    return ConversationSession(**values)


def make_spam_assessment(**overrides):
    values = {
        "id": "assessment-1",
        "assessment_key": "telegram-group:-1001234567890:message:55:spam-assessment",
        "created_at": CREATED_AT,
        "owner": OWNER,
        "actor": SpamActor(type="system"),
        "target": SpamTarget(type="message", telegram_chat_id=-1001234567890),
        "verdict": "allow",
        "confidence": 0.5,
        "recommended_action": "none",
        "reasons": ("matched rule",),
    }
    values.update(overrides)
    return SpamAssessment(**values)


class GroupControlProfileValidationTests(unittest.TestCase):
    def test_accepts_valid_optional_limits(self):
        profile = make_group_control_profile(
            replies_cap=20,
            redirection_group="@Group_Name_123",
            moderation_censure_enabled=False,
            daily_quiz_vote_time_minutes=300,
            daily_quiz_pin_enabled=False,
        )

        self.assertEqual(profile.replies_cap, 20)
        self.assertEqual(profile.redirection_group, "@Group_Name_123")
        self.assertIs(profile.moderation_censure_enabled, False)
        self.assertEqual(profile.daily_quiz_vote_time_minutes, 300)
        self.assertIs(profile.daily_quiz_pin_enabled, False)

    def test_rejects_invalid_replies_cap(self):
        for replies_cap in (1, 21):
            with self.subTest(replies_cap=replies_cap):
                with self.assertRaises(ValueError):
                    make_group_control_profile(replies_cap=replies_cap)

    def test_rejects_invalid_redirection_group(self):
        for redirection_group in ("groupname", "@abcd", "@bad-name", "@toolong" * 6):
            with self.subTest(redirection_group=redirection_group):
                with self.assertRaises(ValueError):
                    make_group_control_profile(redirection_group=redirection_group)

    def test_multi_agent_setting_is_boolean_and_defaults_false(self):
        self.assertFalse(make_group_control_profile().multi_agent_enabled)
        self.assertTrue(make_group_control_profile(multi_agent_enabled=True).multi_agent_enabled)
        for value in (None, "on", 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                make_group_control_profile(multi_agent_enabled=value)

    def test_rejects_invalid_censure_enabled(self):
        for value in ("on", 1):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    make_group_control_profile(moderation_censure_enabled=value)

    def test_rejects_invalid_daily_quiz_vote_time_minutes(self):
        for value in (0, 301, "10", True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    make_group_control_profile(daily_quiz_vote_time_minutes=value)

    def test_rejects_invalid_daily_quiz_pin_enabled(self):
        for value in ("on", 1):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    make_group_control_profile(daily_quiz_pin_enabled=value)

    def test_rejects_invalid_id(self):
        for profile_id in ("", "bad id", "a" * 129):
            with self.subTest(profile_id=profile_id):
                with self.assertRaises(ValueError):
                    make_group_control_profile(id=profile_id)

    def test_rejects_invalid_profile_key(self):
        for profile_key in (
            "",
            "telegram-group:abc:control",
            "telegram-group:-1001234567890:conversation",
            "x" * 129,
        ):
            with self.subTest(profile_key=profile_key):
                with self.assertRaises(ValueError):
                    make_group_control_profile(profile_key=profile_key)

    def test_rejects_invalid_controlled_slices(self):
        for controlled_slices in (
            (),
            ("conversation_assistant", "conversation_assistant"),
            ("unknown",),
        ):
            with self.subTest(controlled_slices=controlled_slices):
                with self.assertRaises(ValueError):
                    make_group_control_profile(controlled_slices=controlled_slices)

    def test_accepts_participant_reputation_controlled_slice(self):
        profile = make_group_control_profile(
            controlled_slices=("participant_reputation",)
        )

        self.assertEqual(profile.controlled_slices, ("participant_reputation",))

    def test_rejects_invalid_admin_policy(self):
        invalid_overrides = (
            {"configuration_requires_admin": False},
            {"accepted_admin_roles": ()},
            {"accepted_admin_roles": ("creator", "creator")},
            {"accepted_admin_roles": ("member",)},
        )

        for overrides in invalid_overrides:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    AdminPolicy(**overrides)


class CadenceValidationTests(unittest.TestCase):
    def test_accepts_valid_boundaries(self):
        self.assertEqual(
            Cadence(message_period=500, inactivity_timeout_seconds=86400).message_period,
            500,
        )

    def test_rejects_invalid_message_period(self):
        for message_period in (0, 501):
            with self.subTest(message_period=message_period):
                with self.assertRaises(ValueError):
                    Cadence(
                        message_period=message_period,
                        inactivity_timeout_seconds=5,
                    )

    def test_rejects_invalid_inactivity_timeout_seconds(self):
        for inactivity_timeout_seconds in (4, 86401):
            with self.subTest(inactivity_timeout_seconds=inactivity_timeout_seconds):
                with self.assertRaises(ValueError):
                    Cadence(
                        message_period=1,
                        inactivity_timeout_seconds=inactivity_timeout_seconds,
                    )


class ConversationSessionValidationTests(unittest.TestCase):
    def test_accepts_valid_history_window_limit(self):
        session = make_conversation_session(history_window_limit=1)

        self.assertEqual(session.history_window_limit, 1)

    def test_rejects_invalid_history_window_limit(self):
        for history_window_limit in (0, 101):
            with self.subTest(history_window_limit=history_window_limit):
                with self.assertRaises(ValueError):
                    make_conversation_session(
                        history_window_limit=history_window_limit
                    )

    def test_rejects_invalid_id(self):
        for session_id in ("", "bad id", "a" * 129):
            with self.subTest(session_id=session_id):
                with self.assertRaises(ValueError):
                    make_conversation_session(id=session_id)

    def test_rejects_invalid_session_key(self):
        for session_key in (
            "",
            "telegram-group:abc:conversation",
            "telegram-group:-1001234567890:control",
            "x" * 129,
        ):
            with self.subTest(session_key=session_key):
                with self.assertRaises(ValueError):
                    make_conversation_session(session_key=session_key)

    def test_rejects_invalid_assistant_status(self):
        with self.assertRaises(ValueError):
            make_conversation_session(assistant_status="paused")

    def test_rejects_invalid_role_goal_and_name_trigger(self):
        invalid_values = (
            {"role": "a" * 4001},
            {"goal": "a" * 4001},
            {"name_trigger": "brigadier"},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_conversation_session(**overrides)


class SpamAssessmentValidationTests(unittest.TestCase):
    def test_accepts_valid_confidence_and_reasons(self):
        assessment = make_spam_assessment(confidence=1, reasons=("a" * 160,))

        self.assertEqual(assessment.confidence, 1)
        self.assertEqual(assessment.reasons, ("a" * 160,))

    def test_accepts_missing_reasons(self):
        self.assertIsNone(make_spam_assessment(reasons=None).reasons)

    def test_rejects_invalid_confidence(self):
        for confidence in (-0.1, 1.1):
            with self.subTest(confidence=confidence):
                with self.assertRaises(ValueError):
                    make_spam_assessment(confidence=confidence)

    def test_rejects_too_many_reasons(self):
        with self.assertRaises(ValueError):
            make_spam_assessment(reasons=tuple(f"reason-{idx}" for idx in range(11)))

    def test_rejects_invalid_reason_length(self):
        for reason in ("", "a" * 161):
            with self.subTest(reason_length=len(reason)):
                with self.assertRaises(ValueError):
                    make_spam_assessment(reasons=(reason,))

    def test_rejects_invalid_id(self):
        for assessment_id in ("", "bad id", "a" * 161):
            with self.subTest(assessment_id=assessment_id):
                with self.assertRaises(ValueError):
                    make_spam_assessment(id=assessment_id)

    def test_rejects_invalid_assessment_key(self):
        for assessment_key in (
            "",
            "telegram-group:abc:message:55:spam-assessment",
            "telegram-group:-1001234567890:conversation",
            "telegram-group:-1001234567890:message:abc:spam-assessment",
            "telegram-group:-1001234567890:message:0:spam-assessment",
            "telegram-group:-1001234567890:participant:0:spam-assessment",
            "x" * 201,
        ):
            with self.subTest(assessment_key=assessment_key):
                with self.assertRaises(ValueError):
                    make_spam_assessment(assessment_key=assessment_key)

    def test_accepts_participant_assessment_key(self):
        assessment = make_spam_assessment(
            assessment_key=(
                "telegram-group:-1001234567890:participant:42:spam-assessment"
            )
        )

        self.assertEqual(
            assessment.assessment_key,
            "telegram-group:-1001234567890:participant:42:spam-assessment",
        )

    def test_rejects_invalid_actor_and_target_type(self):
        with self.assertRaises(ValueError):
            SpamActor(type="bot")
        with self.assertRaises(ValueError):
            SpamTarget(type="chat", telegram_chat_id=-1001234567890)

    def test_rejects_invalid_verdict_and_action(self):
        invalid_values = (
            {"verdict": "maybe"},
            {"recommended_action": "ban"},
        )

        for overrides in invalid_values:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    make_spam_assessment(**overrides)

    def test_top_level_exports_anti_spam_type_aliases(self):
        self.assertIsNotNone(RecommendedSpamAction)
        self.assertIsNotNone(SpamActorType)
        self.assertIsNotNone(SpamTargetType)
        self.assertIsNotNone(SpamVerdict)


class TelegramGroupOwnerValidationTests(unittest.TestCase):
    def test_accepts_missing_and_valid_title_boundaries(self):
        self.assertIsNone(
            TelegramGroupOwner(telegram_chat_id=-1001234567890).title
        )
        self.assertEqual(
            TelegramGroupOwner(
                telegram_chat_id=-1001234567890,
                title="a",
            ).title,
            "a",
        )
        self.assertEqual(
            TelegramGroupOwner(
                telegram_chat_id=-1001234567890,
                title="a" * 255,
            ).title,
            "a" * 255,
        )

    def test_rejects_invalid_title_length(self):
        for title in ("", "a" * 256):
            with self.subTest(title_length=len(title)):
                with self.assertRaises(ValueError):
                    TelegramGroupOwner(
                        telegram_chat_id=-1001234567890,
                        title=title,
                    )

    def test_rejects_invalid_owner_type(self):
        with self.assertRaises(ValueError):
            TelegramGroupOwner(
                telegram_chat_id=-1001234567890,
                title="Test group",
                type="channel",
            )


if __name__ == "__main__":
    unittest.main()
