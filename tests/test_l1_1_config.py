import os
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch


CONFIG_PATH = Path(__file__).resolve().parents[1] / "src/config.py"
CREDENTIALS = {"BOT_TOKEN": "bot-token", "OPENAI_API_KEY": "openai-key"}


def read_config(env):
    with patch.dict(os.environ, env, clear=True), patch("dotenv.load_dotenv"):
        return SimpleNamespace(**runpy.run_path(str(CONFIG_PATH)))


class L11ConfigTestCase(unittest.TestCase):
    def test_model_defaults(self):
        for settings in (
            {},
            {
                "OPENAI_MODEL": " ", "OPENAI_SPAM_MODEL": "", "QUIZ_MODEL": "\t",
                "DEEPSEEK_MODEL": " \n ", "DEEPSEEK_API_KEY": " \t ",
            },
            {"VOIDAI_MODEL": "legacy-main", "VOIDAI_SPAM_MODEL": "legacy-spam"},
        ):
            with self.subTest(settings=settings):
                config = read_config({**CREDENTIALS, **settings})
                self.assertEqual(config.OPENAI_MODEL, "gpt-6.2-sol")
                self.assertEqual(config.OPENAI_SPAM_MODEL, "gpt-6-luna")
                self.assertEqual(config.QUIZ_MODEL, config.OPENAI_MODEL)
                self.assertEqual(config.DEEPSEEK_API_KEY, "")
                self.assertEqual(config.DEEPSEEK_MODEL, "deepseek-flash")

    def test_model_overrides_and_quiz_fallback(self):
        env = {
            **CREDENTIALS, "OPENAI_MODEL": " custom-main ", "OPENAI_SPAM_MODEL": "spam-model",
            "DEEPSEEK_API_KEY": " deepseek-key ", "DEEPSEEK_MODEL": " custom-deepseek ",
        }
        for settings, expected in (({}, "custom-main"), ({"QUIZ_MODEL": " "}, "custom-main"),
                                   ({"QUIZ_MODEL": " custom-quiz "}, "custom-quiz")):
            with self.subTest(settings=settings):
                config = read_config({**env, **settings})
                self.assertEqual(config.QUIZ_MODEL, expected)
                self.assertEqual(config.OPENAI_MODEL, "custom-main")
                self.assertEqual(config.OPENAI_SPAM_MODEL, "spam-model")
                self.assertEqual(config.DEEPSEEK_MODEL, "custom-deepseek")
                self.assertEqual(config.DEEPSEEK_API_KEY, "deepseek-key")
                self.assertEqual(config.OPENAI_API_KEY, "openai-key")

    def test_spam_policy_defaults(self):
        config = read_config(CREDENTIALS)
        review = config.spam_review_thresholds()
        self.assertEqual(review.vote_threshold, 0.4)
        self.assertEqual(review.auto_ban_threshold, 0.8)
        vote = config.spam_vote_thresholds()
        self.assertEqual(vote.timeout_minutes, 120)
        self.assertEqual(vote.check_interval_seconds, 60)
        self.assertEqual(config.SPAM_AUDIT_RETENTION_DAYS, 90)
        self.assertFalse(config.DEBUG)

    def test_spam_timeout_and_debug_overrides(self):
        config = read_config({
            **CREDENTIALS, "DEBUG": "true",
            "SPAM_VOTE_TIMEOUT_MINUTES": "15", "SPAM_VOTE_CHECK_INTERVAL_SECONDS": "5",
        })
        self.assertTrue(config.DEBUG)
        vote = config.spam_vote_thresholds()
        self.assertEqual(vote.timeout_minutes, 15)
        self.assertEqual(vote.check_interval_seconds, 5)

    def test_missing_required_credentials(self):
        for env in (
            {"OPENAI_API_KEY": "openai-key"},
            {"BOT_TOKEN": "bot-token", "DEEPSEEK_API_KEY": "deepseek-key"},
            {"BOT_TOKEN": "bot-token", "VOIDAI_API_KEY": "legacy-key"},
            {"BOT_TOKEN": "bot-token", "VOIDAI_API_KEY": "legacy-key", "OPENAI_API_KEY": " \t "},
        ):
            with self.subTest(env=env), self.assertRaisesRegex(ValueError, "BOT_TOKEN and OPENAI_API_KEY"):
                read_config(env)


if __name__ == "__main__":
    unittest.main()
