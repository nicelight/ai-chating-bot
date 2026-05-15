import io
import logging
import unittest

from src.utils.logging_helpers import (
    OperatorConsoleFormatter,
    log_audit_event,
    make_console_handler,
)


EVENT_KEY = "telegram-group:-1001234567890:message:55:spam-review-event"


def _capture_log(*, debug: bool, emit) -> str:
    stream = io.StringIO()
    handler = make_console_handler(debug=debug, stream=stream)
    logger = logging.getLogger(f"tests.observability.{id(stream)}")
    old_handlers = logger.handlers[:]
    old_level = logger.level
    old_propagate = logger.propagate
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    try:
        emit(logger)
        return stream.getvalue()
    finally:
        logger.handlers = old_handlers
        logger.setLevel(old_level)
        logger.propagate = old_propagate


class ObservabilityLoggingTests(unittest.TestCase):
    def test_normal_console_summarizes_audit_event_without_raw_identifiers(self):
        event = {
            "id": "spam-review-event:-1001234567890:55",
            "event_key": EVENT_KEY,
            "event_type": "spam_review_completed",
            "author_display_name": "Alice",
            "message_text": "sensitive participant text",
            "outcome": "vote_started",
            "spam_probability": 0.72,
        }

        output = _capture_log(
            debug=False,
            emit=lambda logger: log_audit_event(logger, event),
        )

        self.assertIn("Spam review: vote started", output)
        self.assertIn("Alice", output)
        self.assertIn("72% spam", output)
        self.assertNotIn("telegram-group:", output)
        self.assertNotIn("event_key", output)
        self.assertNotIn("sensitive participant text", output)
        self.assertNotIn("{", output)

    def test_debug_console_keeps_verbose_logger_and_raw_audit_event(self):
        event = {
            "event_key": EVENT_KEY,
            "event_type": "spam_review_completed",
            "outcome": "vote_started",
        }

        output = _capture_log(
            debug=True,
            emit=lambda logger: log_audit_event(logger, event),
        )

        self.assertIn("tests.observability", output)
        self.assertIn("telegram-group:-1001234567890:message:55", output)
        self.assertIn("event_key", output)
        self.assertIn("{", output)

    def test_normal_console_summarizes_known_message_without_telegram_ids_or_text(self):
        output = _capture_log(
            debug=False,
            emit=lambda logger: logger.info(
                (
                    'Group message received group="ARDUINO [RU]" from="Serg" '
                    "chat_id=-1001234567890 user_id=42 msg_id=55 "
                    "is_active=True msg_count=2 period=5 "
                    "text=\"sensitive participant text\""
                )
            ),
        )

        self.assertIn("Group message observed from Serg in ARDUINO [RU]", output)
        self.assertIn("(2/5) active", output)
        self.assertNotIn("-1001234567890", output)
        self.assertNotIn("user_id", output)
        self.assertNotIn("msg_id", output)
        self.assertNotIn("sensitive participant text", output)

    def test_normal_console_summarizes_aiogram_update_log_without_ids(self):
        output = _capture_log(
            debug=False,
            emit=lambda logger: logger.info(
                "Update id=802754403 is handled. Duration 1245 ms by bot id=1932871425"
            ),
        )

        self.assertIn("Telegram update handled", output)
        self.assertNotIn("802754403", output)
        self.assertNotIn("1932871425", output)

    def test_normal_console_summarizes_vote_start_and_reputation_change(self):
        vote_output = _capture_log(
            debug=False,
            emit=lambda logger: log_audit_event(
                logger,
                {
                    "event_key": EVENT_KEY,
                    "event_type": "spam_vote_started",
                    "outcome": "vote_started",
                    "spam_count": 0,
                    "not_spam_count": 0,
                },
            ),
        )
        reputation_output = _capture_log(
            debug=False,
            emit=lambda logger: log_audit_event(
                logger,
                {
                    "event_key": EVENT_KEY,
                    "event_type": "reply_thanks_processed",
                    "outcome": "karma_incremented",
                    "karma_delta": 1,
                    "target_user_id": 42,
                },
            ),
        )

        self.assertIn("Spam vote started: vote started", vote_output)
        self.assertIn("(0 spam, 0 not spam)", vote_output)
        self.assertNotIn("telegram-group:", vote_output)
        self.assertIn("Reputation change: karma incremented (+1 karma)", reputation_output)
        self.assertNotIn("target_user_id", reputation_output)
        self.assertNotIn("telegram-group:", reputation_output)

    def test_normal_console_keeps_prompt_send_signal_visible(self):
        output = _capture_log(
            debug=False,
            emit=lambda logger: logger.info(
                'Sending prompt to VoidAI API group="ARDUINO [RU]"'
            ),
        )

        self.assertIn("\t\t\tSending PROMPT to VoidAI for ARDUINO [RU]", output)

    def test_normal_console_summarizes_assistant_flow_with_group_and_people(self):
        direct_output = _capture_log(
            debug=False,
            emit=lambda logger: logger.info(
                'Handled direct reply group="ARDUINO [RU]" from="Serg" to="assistant" chat_id=-1001234567890'
            ),
        )
        trigger_output = _capture_log(
            debug=False,
            emit=lambda logger: logger.info(
                'Handled brigadier trigger group="ARDUINO [RU]" from="Anna" to="assistant" chat_id=-1001234567890'
            ),
        )

        self.assertIn(
            "Assistant handled direct reply from Serg to assistant in ARDUINO [RU]",
            direct_output,
        )
        self.assertIn(
            "Assistant handled brigadier trigger from Anna to assistant in ARDUINO [RU]",
            trigger_output,
        )
        self.assertNotIn("-1001234567890", direct_output)
        self.assertNotIn("-1001234567890", trigger_output)

    def test_normal_console_summarizes_telegram_reconnect_retry(self):
        output = _capture_log(
            debug=False,
            emit=lambda logger: logger.warning(
                "Telegram runtime connection failed; retrying in 2.0 seconds error_type=TelegramNetworkError"
            ),
        )

        self.assertIn("Telegram connection unavailable; retrying in 2.0s", output)
        self.assertNotIn("TelegramNetworkError", output)

    def test_normal_console_formatter_can_emit_ansi_color(self):
        formatter = OperatorConsoleFormatter(use_color=True)
        record = logging.LogRecord(
            name="src.main",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Starting bot runtime debug=False database_path=/tmp/db.sqlite3",
            args=(),
            exc_info=None,
        )

        output = formatter.format(record)

        self.assertIn("\033[", output)
        self.assertIn("Bot starting", output)


if __name__ == "__main__":
    unittest.main()
