import unittest

from src.slices.conversation_assistant.application.message_flow import (
    DEFAULT_NO_REPLY_FALLBACK,
    DIRECT_NO_REPLY_FALLBACK,
    clear_processed_pending,
    decide_model_response,
    finalize_assistant_response,
    plan_direct_reply,
    plan_group_message,
    plan_inactivity_response,
    plan_name_trigger,
)


MAX_HISTORY = 3
AUTHOR_ID = 2000


def user_entry(idx, *, author_id=AUTHOR_ID, is_reply_to_bot=False):
    return {
        "role": "user",
        "content": f"User: message {idx}",
        "author_id": author_id,
        "is_reply_to_bot": is_reply_to_bot,
        "message_id": idx,
    }


class DirectReplyUseCaseTests(unittest.TestCase):
    def test_over_cap_direct_reply_redirects_without_mutating_history(self):
        history = [
            user_entry(1, is_reply_to_bot=True),
            user_entry(2, is_reply_to_bot=True),
        ]

        plan = plan_direct_reply(
            history=history,
            author_name="User",
            message_text="question",
            author_id=AUTHOR_ID,
            message_id=3,
            replies_cap=2,
            is_redirection_group_chat=False,
            max_history_messages=MAX_HISTORY,
        )

        self.assertEqual(plan.action, "redirect")
        self.assertEqual(plan.history, history)
        self.assertEqual(plan.previous_direct_replies, 2)

    def test_redirection_group_direct_reply_bypasses_cap_and_prepares_direct_prompt(self):
        history = [
            user_entry(1, is_reply_to_bot=True),
            user_entry(2, is_reply_to_bot=True),
        ]

        plan = plan_direct_reply(
            history=history,
            author_name="User",
            message_text="question",
            author_id=AUTHOR_ID,
            message_id=3,
            replies_cap=2,
            is_redirection_group_chat=True,
            max_history_messages=MAX_HISTORY,
        )

        self.assertEqual(plan.action, "respond")
        self.assertEqual(plan.prompt_mode, "direct")
        self.assertEqual(plan.reply_user, "User")
        self.assertEqual(plan.history[-1]["is_reply_to_bot"], True)
        self.assertEqual(plan.history[-1]["content"], "User: question")


class GroupMessageUseCaseTests(unittest.TestCase):
    def test_group_message_updates_history_and_pending_windows(self):
        history = [user_entry(1), user_entry(2), user_entry(3)]
        pending = [user_entry(2), user_entry(3)]

        plan = plan_group_message(
            history=history,
            pending_history=pending,
            author_name="Other",
            message_text="new text",
            author_id=3000,
            message_id=4,
            max_history_messages=MAX_HISTORY,
        )

        self.assertEqual(plan.action, "collect")
        self.assertEqual([entry["message_id"] for entry in plan.history], [2, 3, 4])
        self.assertEqual([entry["message_id"] for entry in plan.pending_history], [2, 3, 4])
        self.assertEqual(plan.entry["content"], "Other: new text")

    def test_empty_group_message_is_ignored(self):
        plan = plan_group_message(
            history=[user_entry(1)],
            pending_history=[],
            author_name="User",
            message_text="   ",
            author_id=AUTHOR_ID,
            message_id=2,
            max_history_messages=MAX_HISTORY,
        )

        self.assertEqual(plan.action, "ignore_empty")
        self.assertEqual([entry["message_id"] for entry in plan.history], [1])


class TriggerAndInactivityUseCaseTests(unittest.TestCase):
    def test_name_trigger_appends_calling_message_to_relevant_history(self):
        plan = plan_name_trigger(
            history=[user_entry(1)],
            author_name="User",
            message_text="Бригадир, подскажи",
            author_id=AUTHOR_ID,
            message_id=2,
            max_history_messages=MAX_HISTORY,
        )

        self.assertEqual(plan.prompt_mode, "name_trigger")
        self.assertEqual(plan.relevant_history[-1]["content"], "User: Бригадир, подскажи")

    def test_inactivity_requires_pending_history_and_snapshots_processed_pending(self):
        self.assertIsNone(
            plan_inactivity_response(
                history=[user_entry(1)],
                pending_history=[],
                max_history_messages=MAX_HISTORY,
            )
        )

        pending = [user_entry(1)]
        plan = plan_inactivity_response(
            history=[user_entry(1), user_entry(2)],
            pending_history=pending,
            max_history_messages=MAX_HISTORY,
        )

        self.assertEqual(plan.prompt_mode, "inactivity")
        self.assertEqual(plan.processed_pending, pending)
        self.assertIsNot(plan.processed_pending, pending)


class ModelResponseUseCaseTests(unittest.TestCase):
    def test_inactivity_no_reply_marker_skips_send(self):
        decision = decide_model_response("__NO_REPLY__", mode="inactivity", allows_no_reply=True)

        self.assertEqual(decision.action, "skip")
        self.assertIsNone(decision.text)

    def test_direct_no_reply_marker_uses_direct_fallback(self):
        decision = decide_model_response("__NO_REPLY__", mode="direct", allows_no_reply=False)

        self.assertEqual(decision.action, "send")
        self.assertTrue(decision.used_fallback)
        self.assertEqual(decision.text, DIRECT_NO_REPLY_FALLBACK)

    def test_name_trigger_no_reply_marker_uses_default_fallback(self):
        decision = decide_model_response("__NO_REPLY__", mode="name_trigger", allows_no_reply=False)

        self.assertEqual(decision.action, "send")
        self.assertTrue(decision.used_fallback)
        self.assertEqual(decision.text, DEFAULT_NO_REPLY_FALLBACK)

    def test_missing_response_is_reported_without_fallback(self):
        decision = decide_model_response(None, mode="direct", allows_no_reply=False)

        self.assertEqual(decision.action, "missing")
        self.assertIsNone(decision.text)


class FinalizationUseCaseTests(unittest.TestCase):
    def test_finalize_appends_assistant_and_drops_processed_pending(self):
        first = user_entry(1)
        second = user_entry(2)
        third = user_entry(3)

        finalization = finalize_assistant_response(
            current_history=[first, second],
            current_pending=[first, second, third],
            processed_pending=[first, second],
            bot_display_name="Bot",
            response_text="answer",
            max_history_messages=MAX_HISTORY,
        )

        self.assertEqual(finalization.history[-1]["content"], "Bot: answer")
        self.assertEqual(finalization.pending_history, [third])

    def test_clear_processed_pending_handles_no_reply_without_assistant_entry(self):
        first = user_entry(1)
        second = user_entry(2)

        self.assertEqual(
            clear_processed_pending(
                current_pending=[first, second],
                processed_pending=[first],
                max_history_messages=MAX_HISTORY,
            ),
            [second],
        )


if __name__ == "__main__":
    unittest.main()
