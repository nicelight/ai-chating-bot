"""Utility helpers for consistent logging behaviour across the bot."""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import TextIO

VERBOSE_LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"

_RESET = "\033[0m"
_LEVEL_COLORS = {
    "DEBUG": "\033[2m",
    "INFO": "\033[36m",
    "WARNING": "\033[33m",
    "ERROR": "\033[31m",
    "CRITICAL": "\033[1;31m",
}
_CATEGORY_COLORS = {
    "BOT": "\033[35m",
    "CHAT": "\033[36m",
    "ASSIST": "\033[32m",
    "VOIDAI": "\033[34m",
    "SPAM": "\033[33m",
    "VOTE": "\033[35m",
    "MOD": "\033[31m",
    "REPUTE": "\033[32m",
    "HISTORY": "\033[36m",
    "LOG": "\033[2m",
}

_SENSITIVE_KV_RE = re.compile(
    r"\b(?:"
    r"chat_id|telegram_chat_id|message_id|telegram_message_id|msg_id|"
    r"user_id|telegram_user_id|author_id|actor_user_id|target_user_id|"
    r"sender_chat_id|author_sender_chat_id|voter_user_id|voter_sender_chat_id|"
    r"reply_msg_id|reply_user_id|reply_sender_chat_id|database_path|"
    r"path|model|body|content|text|raw_text"
    r")=(?:\"[^\"]*\"|'[^']*'|\[[^\]]*\]|\{[^}]*\}|[^,\s]+)"
)
_EVENT_ID_RE = re.compile(r"telegram-group:[^\s,'\"}]+")
_QUOTED_FIELD_RE_TEMPLATE = r'\b{field}="([^"]*)"'
_SPACES_RE = re.compile(r" {2,}")


class OperatorConsoleFormatter(logging.Formatter):
    """Compact normal-mode formatter for operators watching stderr."""

    def __init__(self, *, use_color: bool) -> None:
        super().__init__()
        self.use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        message = self._operator_message(record)
        if record.exc_info:
            message = f"{message}; check logs for traceback"
        level = self._styled(record.levelname.ljust(7), _LEVEL_COLORS.get(record.levelname))
        category = self._category(record, message)
        category = self._styled(category.ljust(7), _CATEGORY_COLORS.get(category))
        return f"{level} {category} {message}"

    def _operator_message(self, record: logging.LogRecord) -> str:
        event = getattr(record, "audit_event", None)
        if isinstance(event, dict):
            return summarize_audit_event(event)
        message = record.getMessage()
        if "L1.1 audit event" in message:
            return "Audit event recorded"
        return sanitize_console_message(_summarize_known_message(message))

    def _category(self, record: logging.LogRecord, message: str) -> str:
        event = getattr(record, "audit_event", None)
        if isinstance(event, dict):
            event_type = str(event.get("event_type", ""))
            if event_type.startswith("spam_vote"):
                return "VOTE"
            if event_type in {"spam_action_attempted", "moderation_action_attempted"}:
                return "MOD"
            if event_type == "spam_review_completed":
                return "SPAM"
        name = record.name.casefold()
        text = message.casefold()
        if "voidai" in name or "voidai" in text or "llm" in text:
            return "VOIDAI"
        if "spam_vote" in name or "spam vote" in text:
            return "VOTE"
        if "anti_spam" in name or "anti-spam" in text or "spam" in text:
            return "SPAM"
        if "moderation" in name or "moderation" in text:
            return "MOD"
        if "reputation" in name or "reputation" in text:
            return "REPUTE"
        if "conversation" in name or "group message" in text or "assistant" in text:
            return "CHAT"
        if "history" in name or "history" in text:
            return "HISTORY"
        if "main" in name or "bot" in text or "bootstrap" in text:
            return "BOT"
        return "LOG"

    def _styled(self, text: str, color: str | None) -> str:
        if not self.use_color or color is None:
            return text
        return f"{color}{text}{_RESET}"


def supports_ansi(stream: TextIO) -> bool:
    """Return whether ANSI colors are appropriate for this stream."""
    if os.getenv("NO_COLOR"):
        return False
    isatty = getattr(stream, "isatty", None)
    return bool(callable(isatty) and isatty())


def make_console_handler(*, debug: bool, stream: TextIO | None = None) -> logging.Handler:
    """Build the stderr logging handler for the selected runtime mode."""
    stream = stream or sys.stderr
    handler = logging.StreamHandler(stream)
    if debug:
        handler.setFormatter(logging.Formatter(VERBOSE_LOG_FORMAT))
    else:
        handler.setFormatter(OperatorConsoleFormatter(use_color=supports_ansi(stream)))
    return handler


def log_audit_event(
    logger: logging.Logger,
    event: dict[str, object],
    *,
    level: int = logging.INFO,
) -> None:
    """Log a raw audit event while exposing structured metadata to console formatting."""
    logger.log(level, "L1.1 audit event %s", event, extra={"audit_event": event})


def summarize_audit_event(event: dict[str, object]) -> str:
    """Return a compact, non-sensitive operator summary for an audit event."""
    event_type = str(event.get("event_type", "audit_event"))
    if event_type == "spam_review_completed":
        parts = [f"Spam review: {_label(event.get('outcome'))}"]
        author = _clean_display(event.get("author_display_name"))
        if author:
            parts.append(f"for {author}")
        probability = _probability(event.get("spam_probability"))
        if probability is not None:
            parts.append(f"({probability}% spam)")
        if event.get("error_code"):
            parts.append(f"- {_failure_reason(event.get('error_code'))}")
        return " ".join(parts)

    if event_type in {
        "spam_vote_started",
        "spam_vote_recorded",
        "spam_vote_rejected",
        "spam_vote_resolved",
        "spam_vote_expired",
    }:
        verb = {
            "spam_vote_started": "started",
            "spam_vote_recorded": "recorded",
            "spam_vote_rejected": "rejected",
            "spam_vote_resolved": "resolved",
            "spam_vote_expired": "expired",
        }.get(event_type, "updated")
        counts = _vote_counts(event)
        detail = _label(event.get("outcome"))
        return f"Spam vote {verb}: {detail}{counts}"

    if event_type in {"spam_action_attempted", "moderation_action_attempted"}:
        action = _label(event.get("action"))
        status = _label(event.get("status"))
        reason = _failure_reason(event.get("error_code"))
        prefix = "Moderation action"
        if event_type == "spam_action_attempted":
            prefix = "Spam moderation action"
        message = f"{prefix}: {action} {status}"
        if reason != "provider error":
            message = f"{message} - {reason}"
        elif str(event.get("status", "")).startswith("failed_"):
            message = f"{message} - {reason}"
        return message

    if event_type in {
        "reply_thanks_processed",
        "reaction_thumbs_up_processed",
        "reaction_thumbs_down_processed",
        "manual_karma_adjusted",
        "profanity_penalty_applied",
    }:
        outcome = _label(event.get("outcome"))
        karma_delta = event.get("karma_delta")
        delta = ""
        if isinstance(karma_delta, int):
            sign = "+" if karma_delta > 0 else ""
            delta = f" ({sign}{karma_delta} karma)"
        return f"Reputation change: {outcome}{delta}"

    return f"Audit event recorded: {_label(event_type)}"


def sanitize_console_message(message: str) -> str:
    """Remove low-level identifiers and verbose payload fragments from console text."""
    sanitized = _EVENT_ID_RE.sub("[event-id]", message)
    sanitized = _SENSITIVE_KV_RE.sub("", sanitized)
    sanitized = sanitized.replace("event_key", "event key")
    sanitized = _SPACES_RE.sub(" ", sanitized)
    sanitized = re.sub(r"\s+([,;:])", r"\1", sanitized)
    sanitized = sanitized.strip(" ,")
    return sanitized or "Runtime event recorded"


def _summarize_known_message(message: str) -> str:
    if message.startswith("Starting bot runtime"):
        return "Bot starting"
    if message.startswith("Update id=") and " is handled" in message:
        return "Telegram update handled"
    if message.startswith("Update id=") and " is not handled" in message:
        return "Telegram update skipped"
    if message.startswith("Telegram runtime connection failed"):
        retry_delay = _retry_delay(message)
        suffix = f"; retrying in {retry_delay}s" if retry_delay else "; retrying"
        return f"Telegram connection unavailable{suffix}"
    if message.startswith("Telegram runtime stopped after connectivity was restored"):
        return "Telegram runtime stopped after reconnect"
    if message.startswith("Fatal error during bot runtime"):
        return "Fatal runtime error"
    if message.startswith("Bot stopped by user"):
        return "Bot stopped by user"
    if message.startswith("Dumping history for chats"):
        return "Saving chat history snapshots"
    if message.startswith("Group message received"):
        parts = ["Group message observed"]
        author = _quoted_field(message, "from")
        group = _quoted_field(message, "group")
        if author:
            parts.append(f"from {author}")
        if group:
            parts.append(f"in {group}")
        counter = _message_counter(message)
        if counter:
            parts.append(counter)
        return " ".join(parts)
    if message.startswith("Appended message to history"):
        return "Group message added to conversation history"
    if message.startswith("Still in pause window"):
        return "Assistant response waiting for more group activity"
    if message.startswith("Start inactivity timer"):
        return "Assistant response timer started"
    if message.startswith("Sent AI response"):
        return "Assistant response sent"
    if message.startswith("Handled direct reply"):
        return _assistant_flow_summary(message, "Assistant handled direct reply")
    if message.startswith("LLM chose no reply"):
        return "Assistant response suppressed by model"
    if message.startswith("New activity detected"):
        return "Assistant response suppressed by newer activity"
    if message.startswith("No pending history"):
        return "Assistant response suppressed: no pending history"
    if message.startswith("LLM returned no response"):
        return "Assistant request returned no response"
    if message.startswith("Assistant call blocked"):
        return "Assistant request suppressed by call limit"
    if message.startswith("Anti-spam stopped"):
        return "Anti-spam stopped message flow"
    if message.startswith("Anti-spam background job tick failed"):
        return "Anti-spam background job failed"
    if message.startswith("Anti-spam background jobs stopped"):
        return "Anti-spam background jobs stopped"
    if message.startswith("Processed reputation reaction"):
        return "Reputation change recorded"
    if message.startswith("Reputation signal handled"):
        return "Reputation change recorded"
    if message.startswith("Sending prompt to VoidAI API"):
        group = _quoted_field(message, "group")
        suffix = f" for {group}" if group else ""
        return f"\t\t\tSending PROMPT to VoidAI{suffix}"
    if message.startswith("Handled brigadier trigger"):
        return _assistant_flow_summary(message, "Assistant handled brigadier trigger")
    if message.startswith("Error from VoidAI API"):
        return "VoidAI API returned an error"
    if message.startswith("An exception occurred while contacting VoidAI API"):
        return "VoidAI API request failed"
    if message.startswith("VOIDAI_SPAM_MODEL is not configured"):
        return "Spam classifier model not configured; using primary model"
    if message.startswith("Spam classifier provider failed"):
        return "Spam classifier provider failed"
    if message.startswith("Spam classifier failed"):
        return "Spam classifier failed"
    if message.startswith("Failed to write final prompt log"):
        return "Failed to write final prompt log"
    return message


def _label(value: object) -> str:
    text = "unknown" if value is None else str(value)
    return text.replace("_", " ").strip() or "unknown"


def _quoted_field(message: str, field: str) -> str | None:
    match = re.search(_QUOTED_FIELD_RE_TEMPLATE.format(field=re.escape(field)), message)
    if not match:
        return None
    value = " ".join(match.group(1).split())
    return value or None


def _message_counter(message: str) -> str:
    count_match = re.search(r"\bmsg_count=([0-9]+)", message)
    period_match = re.search(r"\bperiod=([0-9]+)", message)
    active_match = re.search(r"\bis_active=(True|False)", message)
    parts: list[str] = []
    if count_match and period_match:
        parts.append(f"({count_match.group(1)}/{period_match.group(1)})")
    if active_match:
        parts.append("active" if active_match.group(1) == "True" else "inactive")
    return " ".join(parts)


def _assistant_flow_summary(message: str, fallback: str) -> str:
    parts = [fallback]
    author = _quoted_field(message, "from")
    target = _quoted_field(message, "to")
    group = _quoted_field(message, "group")
    if author:
        parts.append(f"from {author}")
    if target:
        parts.append(f"to {target}")
    if group:
        parts.append(f"in {group}")
    return " ".join(parts)


def _retry_delay(message: str) -> str | None:
    match = re.search(r"\bretrying in ([0-9]+(?:\.[0-9]+)?) seconds", message)
    if not match:
        return None
    return match.group(1)


def _clean_display(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text:
        return None
    return text[:60]


def _probability(value: object) -> int | None:
    if not isinstance(value, (float, int)):
        return None
    return round(float(value) * 100)


def _vote_counts(event: dict[str, object]) -> str:
    spam_count = event.get("spam_count")
    not_spam_count = event.get("not_spam_count")
    if isinstance(spam_count, int) and isinstance(not_spam_count, int):
        return f" ({spam_count} spam, {not_spam_count} not spam)"
    return ""


def _failure_reason(value: object) -> str:
    text = str(value or "").casefold()
    if "permission" in text:
        return "missing permissions"
    if "provider" in text:
        return "provider error"
    if text:
        return _label(value)
    return "provider error"


def notify_console(message: str, prefix: str = "Bot") -> None:
    """Send a short human-readable message to stderr so it's visible in the terminal."""
    print(f"[{prefix}] {message}", file=sys.stderr)
