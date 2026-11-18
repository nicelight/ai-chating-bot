import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from src.contracts import ConversationSession, GroupControlProfile, SpamAssessment
from src.slices.admin_control.application.dto_mappers import (
    group_control_profile_from_current_settings,
)
from src.slices.anti_spam.application.dto_mappers import (
    spam_assessment_from_direct_reply_cap_decision,
)
from src.slices.conversation_assistant.application.dto_mappers import (
    conversation_session_from_current_settings,
)


CREATED_AT = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)
LAST_MESSAGE_AT = datetime(2026, 4, 29, 12, 30, tzinfo=timezone.utc)
TELEGRAM_CHAT_ID = -1001234567890


class ConversationSessionMapperTests(unittest.TestCase):
    def test_maps_current_settings_mapping_with_optional_state(self):
        settings = {
            "is_active": 1,
            "message_period": "7",
            "inactivity_timeout": "60",
            "role": "You are a concise assistant.",
            "goal": "Keep the group moving.",
            "last_message_time": "2026-04-29T12:00:00+00:00",
        }

        session = conversation_session_from_current_settings(
            settings,
            telegram_chat_id=TELEGRAM_CHAT_ID,
            group_title="Test group",
            session_state={
                "history_window_limit": 50,
                "last_message_at": LAST_MESSAGE_AT,
            },
            history=[{"role": "user", "content": "hello"}],
            created_at=CREATED_AT,
        )

        self.assertIsInstance(session, ConversationSession)
        self.assertEqual(session.id, f"telegram-group:{TELEGRAM_CHAT_ID}:conversation")
        self.assertEqual(session.assistant_status, "active")
        self.assertEqual(session.cadence.message_period, 7)
        self.assertEqual(session.cadence.inactivity_timeout_seconds, 60)
        self.assertEqual(session.role, "You are a concise assistant.")
        self.assertEqual(session.goal, "Keep the group moving.")
        self.assertEqual(session.history_window_limit, 50)
        self.assertEqual(session.last_message_at, LAST_MESSAGE_AT)

    def test_maps_current_settings_object_and_inactive_status(self):
        settings = SimpleNamespace(
            telegram_chat_id=TELEGRAM_CHAT_ID,
            is_active=False,
            message_period=3,
            inactivity_timeout_seconds=30,
        )

        session = conversation_session_from_current_settings(
            settings,
            created_at=CREATED_AT,
        )

        self.assertEqual(session.assistant_status, "inactive")
        self.assertEqual(session.telegram_chat_id, TELEGRAM_CHAT_ID)
        self.assertEqual(session.cadence.message_period, 3)
        self.assertEqual(session.cadence.inactivity_timeout_seconds, 30)


class GroupControlProfileMapperTests(unittest.TestCase):
    def test_maps_current_settings_object(self):
        settings = SimpleNamespace(
            telegram_chat_id=TELEGRAM_CHAT_ID,
            replies_cap="10",
            redirection_group=" @Deaf_Gif_Bot ",
            anti_spam_public_ban_reports_enabled=False,
            spam_vote_threshold=0.3,
            spam_auto_ban_threshold=0.8,
            moderation_censure_enabled=False,
            daily_quiz_vote_time_minutes=15,
            daily_quiz_pin_enabled=False,
            multi_agent_enabled=True,
        )

        profile = group_control_profile_from_current_settings(
            settings,
            group_title="Test group",
            created_at=CREATED_AT,
        )

        self.assertIsInstance(profile, GroupControlProfile)
        self.assertEqual(profile.id, f"telegram-group:{TELEGRAM_CHAT_ID}:control")
        self.assertEqual(
            profile.controlled_slices,
            (
                "conversation_assistant",
                "admin_control",
                "anti_spam",
                "participant_reputation",
                "moderation",
                "daily_quiz",
            ),
        )
        self.assertTrue(profile.admin_policy.configuration_requires_admin)
        self.assertEqual(
            profile.admin_policy.accepted_admin_roles,
            ("creator", "administrator"),
        )
        self.assertTrue(profile.status_visible_to_members)
        self.assertEqual(profile.replies_cap, 10)
        self.assertIsNone(profile.redirection_group)
        self.assertFalse(profile.anti_spam_public_ban_reports_enabled)
        self.assertEqual(profile.anti_spam_vote_threshold_percent, 30)
        self.assertEqual(profile.anti_spam_auto_ban_threshold_percent, 80)
        self.assertIs(profile.moderation_censure_enabled, False)
        self.assertTrue(profile.daily_quiz_enabled)
        self.assertIsNone(profile.daily_quiz_thematic)
        self.assertEqual(profile.daily_quiz_vote_time_minutes, 15)
        self.assertIs(profile.daily_quiz_pin_enabled, False)
        self.assertTrue(profile.multi_agent_enabled)

    def test_maps_internal_ban_report_setting_to_public_contract_name(self):
        profile = group_control_profile_from_current_settings(
            {"auto_ban_report_enabled": False},
            telegram_chat_id=TELEGRAM_CHAT_ID,
            created_at=CREATED_AT,
        )

        self.assertFalse(profile.anti_spam_public_ban_reports_enabled)

    def test_defaults_public_ban_report_setting_to_enabled(self):
        profile = group_control_profile_from_current_settings(
            {},
            telegram_chat_id=TELEGRAM_CHAT_ID,
            created_at=CREATED_AT,
        )

        self.assertTrue(profile.anti_spam_public_ban_reports_enabled)
        self.assertTrue(profile.moderation_censure_enabled)
        self.assertFalse(profile.multi_agent_enabled)

    def test_rejects_invalid_spam_threshold_order(self):
        with self.assertRaises(ValueError):
            group_control_profile_from_current_settings(
                {
                    "spam_vote_threshold": 0.8,
                    "spam_auto_ban_threshold": 0.8,
                },
                telegram_chat_id=TELEGRAM_CHAT_ID,
                created_at=CREATED_AT,
            )

    def test_rejects_invalid_current_replies_cap(self):
        with self.assertRaises(ValueError):
            group_control_profile_from_current_settings(
                {"replies_cap": 21},
                telegram_chat_id=TELEGRAM_CHAT_ID,
                created_at=CREATED_AT,
            )


class SpamAssessmentMapperTests(unittest.TestCase):
    def test_maps_over_cap_direct_reply_decision(self):
        assessment = spam_assessment_from_direct_reply_cap_decision(
            {"replies_cap": 10},
            telegram_chat_id=TELEGRAM_CHAT_ID,
            telegram_message_id=55,
            telegram_user_id=42,
            previous_direct_replies=10,
            created_at=CREATED_AT,
        )

        self.assertIsInstance(assessment, SpamAssessment)
        self.assertEqual(
            assessment.assessment_key,
            f"telegram-group:{TELEGRAM_CHAT_ID}:message:55:spam-assessment",
        )
        self.assertEqual(assessment.verdict, "suspicious")
        self.assertEqual(assessment.recommended_action, "warn")
        self.assertEqual(assessment.target.telegram_user_id, 42)

    def test_maps_under_cap_direct_reply_decision_as_allowed(self):
        assessment = spam_assessment_from_direct_reply_cap_decision(
            SimpleNamespace(telegram_chat_id=TELEGRAM_CHAT_ID, replies_cap=10),
            telegram_message_id=56,
            telegram_user_id=42,
            previous_direct_replies=9,
            created_at=CREATED_AT,
        )

        self.assertEqual(assessment.verdict, "allow")
        self.assertEqual(assessment.recommended_action, "none")


if __name__ == "__main__":
    unittest.main()
