import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def resolve_project_path(value: str) -> str:
    """Resolve relative runtime paths from the project root, not process cwd."""
    if value.startswith("/"):
        return value
    path = Path(value)
    if path.is_absolute():
        return str(path)
    return str(PROJECT_ROOT / path)

BOT_TOKEN = os.getenv("BOT_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "").strip() or "gpt-6.2-sol"
OPENAI_SPAM_MODEL = os.getenv("OPENAI_SPAM_MODEL", "").strip() or "gpt-6-luna"
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "").strip() or "deepseek-flash"
QUIZ_MODEL = os.getenv("QUIZ_MODEL", "").strip() or OPENAI_MODEL
DATABASE_PATH = resolve_project_path(os.getenv("DATABASE_PATH", "db.sqlite3"))
INACTIVE_TIME_SEC = int(os.getenv("INACTIVE_TIME_SEC", 30))
COUNT_NEW_MSG = int(os.getenv("COUNT_NEW_MSG", 5))
SPAM_VOTE_THRESHOLD = float(os.getenv("SPAM_VOTE_THRESHOLD", 0.4))
SPAM_AUTO_BAN_THRESHOLD = float(os.getenv("SPAM_AUTO_BAN_THRESHOLD", 0.8))
SPAM_VOTE_TIMEOUT_MINUTES = int(os.getenv("SPAM_VOTE_TIMEOUT_MINUTES", 120))
SPAM_VOTE_CHECK_INTERVAL_SECONDS = int(os.getenv("SPAM_VOTE_CHECK_INTERVAL_SECONDS", 60))
SPAM_AUDIT_RETENTION_DAYS = int(os.getenv("SPAM_AUDIT_RETENTION_DAYS", 90))
QUIZ_VOTE_DURATION_MINUTES = int(os.getenv("QUIZ_VOTE_DURATION_MINUTES", 10))
QUIZ_CHECK_INTERVAL_SECONDS = int(os.getenv("QUIZ_CHECK_INTERVAL_SECONDS", 60))
BOT_OWNER_USER_IDS = frozenset(
    int(part.strip())
    for part in os.getenv("BOT_OWNER_USER_IDS", "5281851429,242849534").split(",")
    if part.strip()
)
DEBUG = os.getenv("DEBUG", "false").strip().casefold() in {
    "1",
    "true",
    "yes",
    "on",
}


def spam_review_thresholds():
    from src.slices.anti_spam.application.policy_decisions import SpamReviewThresholds

    return SpamReviewThresholds(
        vote_threshold=SPAM_VOTE_THRESHOLD,
        auto_ban_threshold=SPAM_AUTO_BAN_THRESHOLD,
    )


def spam_vote_thresholds():
    from src.contracts import SpamVoteThresholds

    return SpamVoteThresholds(
        check_interval_seconds=SPAM_VOTE_CHECK_INTERVAL_SECONDS,
        timeout_minutes=SPAM_VOTE_TIMEOUT_MINUTES,
    )


if not BOT_TOKEN or not OPENAI_API_KEY:
    raise ValueError("BOT_TOKEN and OPENAI_API_KEY must be set in the .env file")
