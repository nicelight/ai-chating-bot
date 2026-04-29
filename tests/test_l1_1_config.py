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
                "VOIDAI_API_KEY": "voidai-key",
                "VOIDAI_MODEL": "conversation-model",
            }
        )

        self.assertEqual(config.VOIDAI_SPAM_MODEL, "conversation-model")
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
                "VOIDAI_API_KEY": "voidai-key",
                "VOIDAI_MODEL": "conversation-model",
                "VOIDAI_SPAM_MODEL": "spam-model",
            }
        )

        self.assertEqual(config.VOIDAI_MODEL, "conversation-model")
        self.assertEqual(config.VOIDAI_SPAM_MODEL, "spam-model")

    def test_spam_vote_timeout_can_be_configured(self):
        config = self.import_config(
            {
                "BOT_TOKEN": "bot-token",
                "VOIDAI_API_KEY": "voidai-key",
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
                "VOIDAI_API_KEY": "voidai-key",
                "DEBUG": "true",
            }
        )

        self.assertTrue(config.DEBUG)

    def test_required_credentials_remain_required(self):
        with self.assertRaisesRegex(
            ValueError,
            "BOT_TOKEN and VOIDAI_API_KEY must be set",
        ):
            self.import_config({"VOIDAI_MODEL": "conversation-model"})


if __name__ == "__main__":
    unittest.main()
