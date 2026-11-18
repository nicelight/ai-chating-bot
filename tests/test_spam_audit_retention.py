import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "test-bot-token")
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key")

import src.config as config_module
import src.database.database as database_module
import src.slices.anti_spam.infrastructure.spam_review_repository as review_module
from src.contracts import (
    SpamClassifierReview,
    SpamReview,
    SpamReviewAuthor,
    SpamReviewEligibility,
    TelegramGroupOwner,
    TelegramMessageRef,
)
from src.slices.anti_spam.application.spam_vote_lifecycle import (
    run_spam_audit_cleanup_once,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECT_DB_PATHS = (
    PROJECT_ROOT / "db.sqlite3",
    PROJECT_ROOT / "src" / "db.sqlite3",
)
NOW = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)
CHAT_ID = -1001234567890


def file_snapshot(path):
    if not path.exists():
        return (False, None, None)
    stat = path.stat()
    return (True, stat.st_size, stat.st_mtime_ns)


class SpamAuditRetentionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.project_db_before = {
            db_path: file_snapshot(db_path) for db_path in PROJECT_DB_PATHS
        }
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "audit.sqlite3")
        self.patchers = [
            patch.object(config_module, "DATABASE_PATH", self.db_path),
            patch.object(database_module, "DATABASE_PATH", self.db_path),
            patch.object(review_module, "DATABASE_PATH", self.db_path),
        ]
        for patcher in self.patchers:
            patcher.start()
        await database_module.initialize_db()

    async def asyncTearDown(self):
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp_dir.cleanup()
        self.assertEqual(
            self.project_db_before,
            {db_path: file_snapshot(db_path) for db_path in PROJECT_DB_PATHS},
        )

    async def test_cleanup_deletes_expired_review_rows_and_retained_text(self):
        repository = review_module.SpamReviewRepository()
        expired = make_review(
            message_id=55,
            message_text="expired reviewed text",
            audit_retention_until=NOW - timedelta(seconds=1),
        )
        retained = make_review(
            message_id=56,
            message_text="retained reviewed text",
            audit_retention_until=NOW + timedelta(days=1),
        )
        await repository.save_review(expired)
        await repository.save_review(retained)

        deleted = await run_spam_audit_cleanup_once(
            review_repository=repository,
            now=NOW,
        )

        self.assertEqual(deleted, 1)
        self.assertIsNone(await repository.get_review(expired.review_key))
        retained_after_cleanup = await repository.get_review(retained.review_key)
        self.assertIsNotNone(retained_after_cleanup)
        self.assertEqual(retained_after_cleanup.message_text, "retained reviewed text")


def make_review(*, message_id, message_text, audit_retention_until):
    return SpamReview(
        id=f"spam-review:{CHAT_ID}:{message_id}",
        review_key=f"telegram-group:{CHAT_ID}:message:{message_id}:spam-review",
        created_at=NOW - timedelta(days=90),
        owner=TelegramGroupOwner(telegram_chat_id=CHAT_ID, title="Group"),
        target_message=TelegramMessageRef(
            telegram_chat_id=CHAT_ID,
            telegram_message_id=message_id,
            voting_message_id=700 + message_id,
        ),
        author=SpamReviewAuthor(
            telegram_user_id=42,
            username="author",
            full_name="Author",
            display_name="Author",
            karma_at_review=0,
        ),
        message_text=message_text,
        eligibility=SpamReviewEligibility(
            conversation_mode_active=True,
            is_admin=False,
            is_bot=False,
            karma_gate="karma_non_positive",
            checked=True,
            high_risk_signals=("contains_url",),
        ),
        classifier=SpamClassifierReview(
            provider="voidai",
            model="gpt-5.5",
            fallback_to_primary_model=False,
        ),
        spam_probability=0.75,
        confidence=0.8,
        category="promo",
        short_reason="unsolicited promotion",
        verdict="needs_vote",
        recommended_action="warn_and_vote",
        action_status="not_attempted",
        audit_retention_until=audit_retention_until,
    )


if __name__ == "__main__":
    unittest.main()
