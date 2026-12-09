import os
import unittest
from unittest.mock import patch

from src.handlers.conversation.constants import MAX_HISTORY_MESSAGES
from src.handlers.conversation.messages import (
    _drop_processed_pending,
    _is_brigadier_trigger,
    _is_no_reply_response,
)
from src.handlers.conversation.settings import normalize_group_username
from src.services.prompt_builder import NO_REPLY_MARKER, build_system_prompt
from src.slices.conversation_assistant.application import history as history_helpers


class NormalizeGroupUsernameTests(unittest.TestCase):
    def test_normalizes_raw_username_with_or_without_at_sign(self):
        self.assertEqual(normalize_group_username("  @My_Group123  "), "@my_group123")
        self.assertEqual(normalize_group_username("  My_Group123  "), "@my_group123")

    def test_returns_none_for_empty_values(self):
        self.assertIsNone(normalize_group_username(None))
        self.assertIsNone(normalize_group_username(""))
        self.assertIsNone(normalize_group_username("   "))


class BrigadierTriggerTests(unittest.TestCase):
    def test_detects_brigadier_as_case_insensitive_word(self):
        self.assertTrue(_is_brigadier_trigger("Эй, БРИГАДИР, подскажи"))

    def test_rejects_missing_or_embedded_keyword(self):
        self.assertFalse(_is_brigadier_trigger(None))
        self.assertFalse(_is_brigadier_trigger(""))
        self.assertFalse(_is_brigadier_trigger("антибригадирский подход"))


class NoReplyResponseTests(unittest.TestCase):
    def test_detects_exact_marker_with_outer_quotes_or_backticks(self):
        self.assertTrue(_is_no_reply_response(f"  '{NO_REPLY_MARKER}'  "))
        self.assertTrue(_is_no_reply_response(f"`{NO_REPLY_MARKER}`"))

    def test_detects_marker_wrapped_in_code_fence(self):
        self.assertTrue(_is_no_reply_response(f"```\n{NO_REPLY_MARKER}\n```"))
        self.assertTrue(_is_no_reply_response(f"```text\n{NO_REPLY_MARKER}\n```"))

    def test_rejects_marker_with_extra_content(self):
        self.assertFalse(_is_no_reply_response(f"{NO_REPLY_MARKER} please"))
        self.assertFalse(_is_no_reply_response("обычный ответ"))


class PromptBuilderTests(unittest.TestCase):
    def test_source_capability_is_explained_only_when_configured(self):
        with patch.dict(os.environ, {"BRIGADIR_CODEX_SOCKET": "/private/codex.sock"}):
            configured = build_system_prompt("role")
        with patch.dict(os.environ, {"BRIGADIR_CODEX_SOCKET": ""}):
            disabled = build_system_prompt("role")
        self.assertIn("отдельную сессию Codex", configured)
        self.assertNotIn("/private/codex.sock", configured)
        self.assertNotIn("отдельную сессию Codex", disabled)

    def test_system_prompt_declares_visual_media_is_not_visible(self):
        prompt = build_system_prompt("role")

        self.assertIn("не видишь содержимое изображений", prompt)
        self.assertIn("не можешь видеть изображение в чате", prompt)
        self.assertIn("Не придумывай визуальные детали", prompt)


class DropProcessedPendingTests(unittest.TestCase):
    def test_empty_processed_keeps_recent_pending_window(self):
        pending = [{"id": idx} for idx in range(MAX_HISTORY_MESSAGES + 5)]

        self.assertEqual(
            _drop_processed_pending(pending, []),
            pending[-MAX_HISTORY_MESSAGES:],
        )

    def test_drops_processed_prefix(self):
        pending = [{"id": 1}, {"id": 2}, {"id": 3}]
        processed = [{"id": 1}, {"id": 2}]

        self.assertEqual(_drop_processed_pending(pending, processed), [{"id": 3}])

    def test_drops_matching_processed_entries_when_snapshot_is_not_prefix(self):
        first = {"id": 1}
        second = {"id": 2}
        third = {"id": 3}

        self.assertEqual(
            _drop_processed_pending([first, second, third], [second, {"id": 404}]),
            [first, third],
        )


class ApplicationHistoryHelperTests(unittest.TestCase):
    def test_drop_processed_pending_uses_explicit_history_window(self):
        pending = [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}]

        self.assertEqual(
            history_helpers.drop_processed_pending(pending, [{"id": 1}], 2),
            [{"id": 3}, {"id": 4}],
        )


if __name__ == "__main__":
    unittest.main()
