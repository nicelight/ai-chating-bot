import importlib
import os
import sys
import unittest
from unittest.mock import patch


class L11ConfigTestCase(unittest.TestCase):
    def import_config(self, env):
        old_src_config_attr = self.pop_module_attr("src", "config")
        old_config = sys.modules.pop("src.config", None)
        try:
            with patch.dict(os.environ, env, clear=True), patch("dotenv.load_dotenv"):
                return importlib.import_module("src.config")
        finally:
            if old_config is not None:
                sys.modules["src.config"] = old_config
            else:
                sys.modules.pop("src.config", None)
            self.restore_module_attr("src", "config", old_src_config_attr)

    def pop_module_attr(self, module_name, attr_name):
        module = sys.modules.get(module_name)
        if module is None or not hasattr(module, attr_name):
            return None
        old_attr = getattr(module, attr_name)
        delattr(module, attr_name)
        return old_attr

    def restore_module_attr(self, module_name, attr_name, old_attr):
        module = sys.modules.get(module_name)
        if module is None:
            return
        if old_attr is None:
            if hasattr(module, attr_name):
                delattr(module, attr_name)
            return
        setattr(module, attr_name, old_attr)

    def test_spam_config_defaults(self):
        config = self.import_config(
            {
                "BOT_TOKEN": "bot-token",
                "OPENAI_API_KEY": "openai-key",
                "OPENAI_MODEL": "conversation-model",
            }
        )

        self.assertEqual(config.OPENAI_SPAM_MODEL, "gpt-6-luna")
        self.assertEqual(config.SPAM_VOTE_THRESHOLD, 0.4)
        self.assertEqual(config.SPAM_AUTO_BAN_THRESHOLD, 0.8)
        self.assertEqual(config.SPAM_VOTE_TIMEOUT_MINUTES, 120)
        self.assertEqual(config.SPAM_VOTE_CHECK_INTERVAL_SECONDS, 60)
        self.assertEqual(config.SPAM_AUDIT_RETENTION_DAYS, 90)
        self.assertFalse(config.DEBUG)
        self.assertEqual(config.spam_review_thresholds().vote_threshold, 0.4)
        self.assertEqual(config.spam_review_thresholds().auto_ban_threshold, 0.8)
        self.assertEqual(config.spam_vote_thresholds().timeout_minutes, 120)
        self.assertEqual(config.spam_vote_thresholds().check_interval_seconds, 60)

    def test_spam_model_can_be_configured_separately(self):
        config = self.import_config(
            {
                "BOT_TOKEN": "bot-token",
                "OPENAI_API_KEY": "openai-key",
                "OPENAI_MODEL": "conversation-model",
                "OPENAI_SPAM_MODEL": "spam-model",
            }
        )

        self.assertEqual(config.OPENAI_MODEL, "conversation-model")
        self.assertEqual(config.OPENAI_SPAM_MODEL, "spam-model")

    def test_deepseek_is_optional_and_uses_its_own_model_default(self):
        for optional in ({}, {"DEEPSEEK_API_KEY": " \t ", "DEEPSEEK_MODEL": " \n "}):
            with self.subTest(optional=optional):
                config = self.import_config({
                    "BOT_TOKEN": "bot-token", "OPENAI_API_KEY": "openai-key", **optional,
                })
                self.assertEqual(config.DEEPSEEK_API_KEY, "")
                self.assertEqual(config.DEEPSEEK_MODEL, "deepseek-flash")
                self.assertEqual(config.OPENAI_API_KEY, "openai-key")
                self.assertEqual(config.OPENAI_MODEL, "gpt-6.2-sol")
                self.assertEqual(config.OPENAI_SPAM_MODEL, "gpt-6-luna")
                self.assertEqual(config.QUIZ_MODEL, "gpt-6.2-sol")

    def test_deepseek_settings_are_independent_and_trimmed(self):
        config = self.import_config({
            "BOT_TOKEN": "bot-token", "OPENAI_API_KEY": "openai-key",
            "DEEPSEEK_API_KEY": " deepseek-key ", "DEEPSEEK_MODEL": " custom-deepseek ",
        })
        self.assertEqual(config.DEEPSEEK_API_KEY, "deepseek-key")
        self.assertEqual(config.DEEPSEEK_MODEL, "custom-deepseek")
        self.assertEqual(config.OPENAI_API_KEY, "openai-key")

    def test_deepseek_key_cannot_replace_required_openai_key(self):
        with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
            self.import_config({"BOT_TOKEN": "bot-token", "DEEPSEEK_API_KEY": "deepseek-key"})

    def test_model_defaults_and_blank_settings(self):
        for model_settings in ({}, {"OPENAI_MODEL": " ", "OPENAI_SPAM_MODEL": "", "QUIZ_MODEL": "\t"}):
            with self.subTest(model_settings=model_settings):
                config = self.import_config({
                    "BOT_TOKEN": "bot-token",
                    "OPENAI_API_KEY": "openai-key",
                    **model_settings,
                })
                self.assertEqual(config.OPENAI_MODEL, "gpt-6.2-sol")
                self.assertEqual(config.OPENAI_SPAM_MODEL, "gpt-6-luna")
                self.assertEqual(config.QUIZ_MODEL, "gpt-6.2-sol")

    def test_quiz_model_inherits_main_or_uses_explicit_override(self):
        for quiz_setting, expected in ((None, "custom-main"), (" ", "custom-main"), (" custom-quiz ", "custom-quiz")):
            with self.subTest(quiz_setting=quiz_setting):
                env = {"BOT_TOKEN": "bot-token", "OPENAI_API_KEY": "openai-key", "OPENAI_MODEL": " custom-main "}
                if quiz_setting is not None:
                    env["QUIZ_MODEL"] = quiz_setting
                config = self.import_config(env)
                self.assertEqual(config.OPENAI_MODEL, "custom-main")
                self.assertEqual(config.QUIZ_MODEL, expected)
                self.assertEqual(config.OPENAI_SPAM_MODEL, "gpt-6-luna")

    def test_legacy_credentials_and_blank_openai_key_are_not_accepted(self):
        for extra in ({}, {"OPENAI_API_KEY": " \t "}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                self.import_config({"BOT_TOKEN": "bot-token", "VOIDAI_API_KEY": "legacy-key", **extra})

    def test_legacy_model_settings_do_not_override_openai_defaults(self):
        config = self.import_config({
            "BOT_TOKEN": "bot-token",
            "OPENAI_API_KEY": "openai-key",
            "VOIDAI_MODEL": "legacy-main",
            "VOIDAI_SPAM_MODEL": "legacy-spam",
        })
        self.assertEqual(config.OPENAI_MODEL, "gpt-6.2-sol")
        self.assertEqual(config.OPENAI_SPAM_MODEL, "gpt-6-luna")

    def test_spam_vote_timeout_can_be_configured(self):
        config = self.import_config(
            {
                "BOT_TOKEN": "bot-token",
                "OPENAI_API_KEY": "openai-key",
                "SPAM_VOTE_TIMEOUT_MINUTES": "15",
                "SPAM_VOTE_CHECK_INTERVAL_SECONDS": "5",
            }
        )

        thresholds = config.spam_vote_thresholds()

        self.assertEqual(thresholds.timeout_minutes, 15)
        self.assertEqual(thresholds.check_interval_seconds, 5)

    def test_debug_flag_can_be_enabled(self):
        config = self.import_config(
            {
                "BOT_TOKEN": "bot-token",
                "OPENAI_API_KEY": "openai-key",
                "DEBUG": "true",
            }
        )

        self.assertTrue(config.DEBUG)

    def test_required_credentials_remain_required(self):
        with self.assertRaisesRegex(
            ValueError,
            "BOT_TOKEN and OPENAI_API_KEY must be set",
        ):
            self.import_config({"OPENAI_MODEL": "conversation-model"})


if __name__ == "__main__":
    unittest.main()
