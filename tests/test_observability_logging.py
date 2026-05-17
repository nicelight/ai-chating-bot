import io
import logging
import re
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
    def assertHasTimestampPrefix(self, output: str) -> None:
        self.assertRegex(output, r"^\d{2}:\d{2}:\d{2}\s+")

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

        self.assertHasTimestampPrefix(output)
        self.assertIn("Спам-проверка в группе: голосование начато", output)
        self.assertIn("Alice", output)
        self.assertIn("72% спам", output)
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

        self.assertHasTimestampPrefix(output)
        self.assertIn("Сообщение в группе от Serg в ARDUINO [RU]", output)
        self.assertIn("(2/5) активно", output)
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

        self.assertIn("Обновление Telegram обработано", output)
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
                    "group_name": "ARDUINO [RU]",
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

        self.assertIn("Голосование по спаму в ARDUINO [RU]: начато", vote_output)
        self.assertIn("0 спам, 0 не спам", vote_output)
        self.assertNotIn("telegram-group:", vote_output)
        self.assertIn("Репутация: карма увеличена (+1 карма)", reputation_output)
        self.assertNotIn("target_user_id", reputation_output)
        self.assertNotIn("telegram-group:", reputation_output)

    def test_normal_console_summarizes_spam_actions_with_group_and_reason(self):
        stream = io.StringIO()
        handler = make_console_handler(debug=False, stream=stream)
        logger = logging.getLogger(f"tests.observability.actions.{id(stream)}")
        old_handlers = logger.handlers[:]
        old_level = logger.level
        old_propagate = logger.propagate
        logger.handlers = [handler]
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        try:
            logger.info(
                'Group message received group="ARDUINO [RU]" from="Serg" '
                "chat_id=-1001234567890 user_id=42 msg_id=55 "
                "is_active=True msg_count=1 period=5"
            )
            log_audit_event(
                logger,
                {
                    "event_key": EVENT_KEY,
                    "event_type": "spam_review_completed",
                    "telegram_chat_id": -1001234567890,
                    "telegram_message_id": 55,
                    "author_display_name": "Spam Author",
                    "outcome": "vote_started",
                    "spam_probability": 0.88,
                },
            )
            log_audit_event(
                logger,
                {
                    "event_key": EVENT_KEY,
                    "event_type": "spam_vote_recorded",
                    "telegram_chat_id": -1001234567890,
                    "target_message_id": 55,
                    "outcome": "vote_accepted",
                    "spam_count": 2,
                    "not_spam_count": 0,
                },
            )
            log_audit_event(
                logger,
                {
                    "event_key": EVENT_KEY,
                    "event_type": "spam_action_attempted",
                    "telegram_chat_id": -1001234567890,
                    "target_message_id": 55,
                    "action": "delete_voting_message",
                    "status": "succeeded",
                },
            )
            log_audit_event(
                logger,
                {
                    "event_key": EVENT_KEY,
                    "event_type": "spam_action_attempted",
                    "telegram_chat_id": -1001234567890,
                    "target_message_id": 55,
                    "action": "delete_reviewed_message",
                    "status": "succeeded",
                },
            )
            log_audit_event(
                logger,
                {
                    "event_key": EVENT_KEY,
                    "event_type": "spam_action_attempted",
                    "telegram_chat_id": -1001234567890,
                    "target_message_id": 55,
                    "action": "ban_author",
                    "status": "succeeded",
                },
            )
            output = stream.getvalue()
        finally:
            logger.handlers = old_handlers
            logger.setLevel(old_level)
            logger.propagate = old_propagate

        self.assertIn("Голосование по спаму в ARDUINO [RU]: 2 спам, 0 не спам", output)
        self.assertIn("Спам: удалено сообщение голосования в ARDUINO [RU]", output)
        self.assertIn("Спам: удалено проверяемое сообщение в ARDUINO [RU]", output)
        self.assertIn(
            "Спамер забанен в ARDUINO [RU] по причине: вероятность спама 88%",
            output,
        )
        self.assertNotIn("-1001234567890", output)
        self.assertNotIn("telegram-group:", output)
        self.assertNotIn("{", output)

    def test_normal_console_keeps_prompt_send_signal_visible(self):
        output = _capture_log(
            debug=False,
            emit=lambda logger: logger.info(
                'Sending prompt to VoidAI API group="ARDUINO [RU]"'
            ),
        )

        self.assertIn("\t\t\tSending PROMPT в VoidAI для ARDUINO [RU]", output)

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
            "Ассистент обработал прямой ответ от Serg для бота в ARDUINO [RU]",
            direct_output,
        )
        self.assertIn(
            "Ассистент обработал вызов бригадира от Anna для бота в ARDUINO [RU]",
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

        self.assertIn("Telegram недоступен; повтор через 2.0с", output)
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
        stripped = re.sub(r"\x1b\[[0-9;]*m", "", output)

        self.assertIn("\033[", output)
        self.assertRegex(stripped, r"^\d{2}:\d{2}:\d{2}\s+")
        self.assertIn("Бот запускается", output)


if __name__ == "__main__":
    unittest.main()
