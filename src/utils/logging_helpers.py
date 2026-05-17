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
        self._groups_by_chat_id: dict[int, str] = {}
        self._spam_reasons_by_message: dict[tuple[int, int], str] = {}

    def format(self, record: logging.LogRecord) -> str:
        message = self._operator_message(record)
        if record.exc_info:
            message = f"{message}; traceback в файле логов"
        timestamp = self.formatTime(record, "%H:%M:%S")
        level = self._styled(record.levelname.ljust(7), _LEVEL_COLORS.get(record.levelname))
        category = self._category(record, message)
        category = self._styled(category.ljust(7), _CATEGORY_COLORS.get(category))
        return f"{timestamp} {level} {category} {message}"

    def _operator_message(self, record: logging.LogRecord) -> str:
        event = getattr(record, "audit_event", None)
        if isinstance(event, dict):
            self._remember_event_context(event)
            return summarize_audit_event(
                event,
                group_name=self._group_for_event(event),
                short_reason=self._spam_reason_for_event(event),
            )
        message = record.getMessage()
        self._remember_message_context(message)
        if "L1.1 audit event" in message:
            return "Аудит записан"
        return sanitize_console_message(_summarize_known_message(message))

    def _remember_message_context(self, message: str) -> None:
        group = _quoted_field(message, "group")
        chat_id = _message_int_field(message, "chat_id")
        if group and chat_id is not None:
            self._groups_by_chat_id[chat_id] = group

    def _remember_event_context(self, event: dict[str, object]) -> None:
        group = _clean_display(event.get("group_title")) or _clean_display(
            event.get("group_name")
        )
        chat_id = _int_value(event.get("telegram_chat_id"))
        if group and chat_id is not None:
            self._groups_by_chat_id[chat_id] = group

        key = _event_message_key(event)
        if key is None:
            return
        event_type = str(event.get("event_type", ""))
        if event_type == "spam_review_completed":
            reason = _review_reason(event)
        elif event_type in {"spam_vote_resolved", "spam_vote_expired"}:
            reason = _resolution_reason(event.get("resolution_reason")) or _label(
                event.get("outcome")
            )
        else:
            reason = None
        if reason:
            self._spam_reasons_by_message[key] = reason

    def _group_for_event(self, event: dict[str, object]) -> str | None:
        explicit = _clean_display(event.get("group_title")) or _clean_display(
            event.get("group_name")
        )
        if explicit:
            return explicit
        chat_id = _int_value(event.get("telegram_chat_id"))
        if chat_id is None:
            return None
        return self._groups_by_chat_id.get(chat_id)

    def _spam_reason_for_event(self, event: dict[str, object]) -> str | None:
        explicit = _clean_display(event.get("short_reason")) or _clean_display(
            event.get("operator_reason")
        )
        if explicit:
            return explicit
        reason = _resolution_reason(event.get("resolution_reason"))
        if reason:
            return reason
        key = _event_message_key(event)
        if key is None:
            return None
        return self._spam_reasons_by_message.get(key)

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
        if "антиспам" in text or "спам" in text:
            return "SPAM"
        if "moderation" in name or "moderation" in text or "модерац" in text:
            return "MOD"
        if "reputation" in name or "reputation" in text or "репутац" in text:
            return "REPUTE"
        if (
            "conversation" in name
            or "group message" in text
            or "assistant" in text
            or "ассистент" in text
            or "сообщение в группе" in text
        ):
            return "CHAT"
        if "history" in name or "history" in text or "истори" in text:
            return "HISTORY"
        if "main" in name or "bot" in text or "бот" in text or "bootstrap" in text:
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


def summarize_audit_event(
    event: dict[str, object],
    *,
    group_name: str | None = None,
    short_reason: str | None = None,
) -> str:
    """Return a compact, non-sensitive operator summary for an audit event."""
    event_type = str(event.get("event_type", "audit_event"))
    if event_type == "spam_review_completed":
        parts = [f"Спам-проверка{_group_suffix(group_name)}: {_label(event.get('outcome'))}"]
        author = _clean_display(event.get("author_display_name"))
        if author:
            parts.append(f"для {author}")
        probability = _probability(event.get("spam_probability"))
        if probability is not None:
            parts.append(f"({probability}% спам)")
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
        counts = _vote_counts(event)
        prefix = f"Голосование по спаму{_group_suffix(group_name)}"
        if event_type == "spam_vote_recorded":
            return f"{prefix}: {counts or _label(event.get('outcome'))}"
        if event_type == "spam_vote_started":
            suffix = f" ({counts})" if counts else ""
            return f"{prefix}: начато{suffix}"
        if event_type == "spam_vote_rejected":
            suffix = f" ({counts})" if counts else ""
            return f"{prefix}: голос отклонен - {_label(event.get('outcome'))}{suffix}"
        if event_type == "spam_vote_resolved":
            suffix = f" ({counts})" if counts else ""
            reason = short_reason or _label(event.get("outcome"))
            return f"{prefix}: решено - {reason}{suffix}"
        if event_type == "spam_vote_expired":
            suffix = f" ({counts})" if counts else ""
            return f"{prefix}: истекло время{suffix}"
        return f"{prefix}: обновлено"

    if event_type in {"spam_action_attempted", "moderation_action_attempted"}:
        return _spam_action_summary(event, group_name=group_name, short_reason=short_reason)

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
            delta = f" ({sign}{karma_delta} карма)"
        return f"Репутация: {outcome}{delta}"

    return f"Аудит записан: {_label(event_type)}"


def sanitize_console_message(message: str) -> str:
    """Remove low-level identifiers and verbose payload fragments from console text."""
    sanitized = _EVENT_ID_RE.sub("[event-id]", message)
    sanitized = _SENSITIVE_KV_RE.sub("", sanitized)
    sanitized = sanitized.replace("event_key", "event key")
    sanitized = _SPACES_RE.sub(" ", sanitized)
    sanitized = re.sub(r"\s+([,;:])", r"\1", sanitized)
    sanitized = sanitized.strip(" ,")
    return sanitized or "Событие выполнения записано"


def _summarize_known_message(message: str) -> str:
    if message.startswith("Starting bot runtime"):
        return "Бот запускается"
    if message.startswith("Update id=") and " is handled" in message:
        return "Обновление Telegram обработано"
    if message.startswith("Update id=") and " is not handled" in message:
        return "Обновление Telegram пропущено"
    if message.startswith("Telegram runtime connection failed"):
        retry_delay = _retry_delay(message)
        suffix = f"; повтор через {retry_delay}с" if retry_delay else "; повтор"
        return f"Telegram недоступен{suffix}"
    if message.startswith("Telegram runtime stopped after connectivity was restored"):
        return "Telegram восстановлен; опрос остановлен"
    if message.startswith("Fatal error during bot runtime"):
        return "Критическая ошибка бота"
    if message.startswith("Bot stopped by user"):
        return "Бот остановлен пользователем"
    if message.startswith("Dumping history for chats"):
        return "Сохраняю снимки истории чатов"
    if message.startswith("Group message received"):
        parts = ["Сообщение в группе"]
        author = _quoted_field(message, "from")
        group = _quoted_field(message, "group")
        if author:
            parts.append(f"от {author}")
        if group:
            parts.append(f"в {group}")
        counter = _message_counter(message)
        if counter:
            parts.append(counter)
        return " ".join(parts)
    if message.startswith("Appended message to history"):
        return "Сообщение добавлено в историю диалога"
    if message.startswith("Still in pause window"):
        return "Ответ ассистента ждет паузу в группе"
    if message.startswith("Start inactivity timer"):
        return "Таймер ответа ассистента запущен"
    if message.startswith("Sent AI response"):
        return "Ответ ассистента отправлен"
    if message.startswith("Handled direct reply"):
        return _assistant_flow_summary(message, "Ассистент обработал прямой ответ")
    if message.startswith("LLM chose no reply"):
        return "Ассистент не ответил по решению модели"
    if message.startswith("New activity detected"):
        return "Ответ ассистента отменен: есть новые сообщения"
    if message.startswith("No pending history"):
        return "Ответ ассистента отменен: нет истории"
    if message.startswith("LLM returned no response"):
        return "VoidAI не вернул ответ ассистенту"
    if message.startswith("Assistant call blocked"):
        return "Запрос ассистента пропущен: лимит вызовов"
    if message.startswith("Anti-spam stopped"):
        return "Антиспам остановил обработку сообщения"
    if message.startswith("Anti-spam background job tick failed"):
        return "Фоновая задача антиспама завершилась с ошибкой"
    if message.startswith("Anti-spam background jobs stopped"):
        return "Фоновые задачи антиспама остановлены"
    if message.startswith("Processed reputation reaction"):
        return "Репутация: реакция обработана"
    if message.startswith("Reputation signal handled"):
        return "Репутация: сигнал обработан"
    if message.startswith("Sending prompt to VoidAI API"):
        group = _quoted_field(message, "group")
        suffix = f" для {group}" if group else ""
        return f"\t\t\tSending PROMPT в VoidAI{suffix}"
    if message.startswith("Handled brigadier trigger"):
        return _assistant_flow_summary(message, "Ассистент обработал вызов бригадира")
    if message.startswith("Error from VoidAI API"):
        return "VoidAI вернул ошибку"
    if message.startswith("An exception occurred while contacting VoidAI API"):
        return "Запрос к VoidAI завершился с ошибкой"
    if message.startswith("VOIDAI_SPAM_MODEL is not configured"):
        return "Модель спам-классификатора не задана; используется основная"
    if message.startswith("Spam classifier provider failed"):
        return "Провайдер спам-классификатора упал"
    if message.startswith("Spam classifier failed"):
        return "Спам-классификатор завершился с ошибкой"
    if message.startswith("Failed to write final prompt log"):
        return "Не удалось записать финальный промпт"
    if message.startswith("Failed to configure file logging"):
        return "Не удалось настроить файловый лог"
    if message.startswith("Failed to write boot banner"):
        return "Не удалось записать отметку запуска в файл логов"
    return message


_RU_LABELS = {
    "allowed": "разрешено",
    "allow": "разрешено",
    "already_satisfied": "уже выполнено",
    "auto_action_requested": "авто-модерация",
    "ban_author": "бан автора",
    "classifier_failed": "классификатор ошибся",
    "delete_reviewed_message": "удаление проверяемого сообщения",
    "delete_voting_message": "удаление сообщения голосования",
    "duplicate_event": "дубль",
    "expired": "истекло время",
    "failed_missing_permissions": "нет прав",
    "failed_provider_error": "ошибка Telegram",
    "karma_decremented": "карма уменьшена",
    "karma_incremented": "карма увеличена",
    "not_spam": "не спам",
    "privileged_vote": "голос администратора",
    "provider_error": "ошибка провайдера",
    "rejected_author_vote": "автор не может голосовать",
    "rejected_closed_session": "голосование закрыто",
    "resolved_not_spam": "не спам",
    "resolved_spam": "спам",
    "send_apology": "отправка извинения",
    "send_missing_permission_warning": "предупреждение о правах",
    "send_warning": "предупреждение",
    "spam": "спам",
    "succeeded": "успешно",
    "timeout": "таймаут",
    "vote_accepted": "голос принят",
    "vote_already_started": "уже начато",
    "vote_changed": "голос изменен",
    "vote_started": "голосование начато",
    "vote_threshold": "порог голосов",
}


def _label(value: object) -> str:
    text = "unknown" if value is None else str(value)
    normalized = text.strip()
    if not normalized:
        return "неизвестно"
    return _RU_LABELS.get(normalized, normalized.replace("_", " "))


def _spam_action_summary(
    event: dict[str, object],
    *,
    group_name: str | None,
    short_reason: str | None,
) -> str:
    action = str(event.get("action", ""))
    status = str(event.get("status", ""))
    group = _group_suffix(group_name)
    failure = _failure_reason(event.get("error_code"))

    if action == "delete_voting_message":
        if status.startswith("failed_"):
            return f"Спам: не удалось удалить сообщение голосования{group} - {failure}"
        if status == "already_satisfied":
            return f"Спам: сообщение голосования уже удалено{group}"
        return f"Спам: удалено сообщение голосования{group}"

    if action == "delete_reviewed_message":
        if status.startswith("failed_"):
            return f"Спам: не удалось удалить проверяемое сообщение{group} - {failure}"
        if status == "already_satisfied":
            return f"Спам: проверяемое сообщение уже удалено{group}"
        return f"Спам: удалено проверяемое сообщение{group}"

    if action == "ban_author":
        if status.startswith("failed_"):
            return f"Спамер не забанен{group}: {failure}"
        reason = short_reason or "спам"
        return f"Спамер забанен{group} по причине: {reason}"

    if action == "send_warning":
        if status.startswith("failed_"):
            return f"Спам: не удалось отправить предупреждение{group} - {failure}"
        if status == "already_satisfied":
            return f"Спам: предупреждение уже отправлено{group}"
        return f"Спам: предупреждение отправлено{group}"

    if action == "send_apology":
        if status.startswith("failed_"):
            return f"Спам: не удалось отправить извинение{group} - {failure}"
        return f"Спам: извинение отправлено{group}"

    if action == "send_missing_permission_warning":
        if status.startswith("failed_"):
            return f"Спам: не удалось сообщить о нехватке прав{group} - {failure}"
        return f"Спам: отправлено предупреждение о нехватке прав{group}"

    if status.startswith("failed_"):
        return f"Модерация: {_label(action)}{group} - {failure}"
    return f"Модерация: {_label(action)}{group}"


def _group_suffix(group_name: str | None) -> str:
    group = _clean_display(group_name)
    return f" в {group}" if group else " в группе"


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
        parts.append("активно" if active_match.group(1) == "True" else "неактивно")
    return " ".join(parts)


def _assistant_flow_summary(message: str, fallback: str) -> str:
    parts = [fallback]
    author = _quoted_field(message, "from")
    target = _quoted_field(message, "to")
    group = _quoted_field(message, "group")
    if author:
        parts.append(f"от {author}")
    if target:
        parts.append(f"для {_assistant_target_label(target)}")
    if group:
        parts.append(f"в {group}")
    return " ".join(parts)


def _assistant_target_label(target: str) -> str:
    return "бота" if target == "assistant" else target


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
        return f"{spam_count} спам, {not_spam_count} не спам"
    return ""


def _failure_reason(value: object) -> str:
    text = str(value or "").casefold()
    if "permission" in text:
        return "нет прав"
    if "provider" in text:
        return "ошибка Telegram"
    if text:
        return _label(value)
    return "ошибка Telegram"


def _message_int_field(message: str, field: str) -> int | None:
    match = re.search(rf"\b{re.escape(field)}=(-?[0-9]+)", message)
    if not match:
        return None
    return _int_value(match.group(1))


def _int_value(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _event_message_key(event: dict[str, object]) -> tuple[int, int] | None:
    chat_id = _int_value(event.get("telegram_chat_id"))
    message_id = _int_value(event.get("telegram_message_id"))
    if message_id is None:
        message_id = _int_value(event.get("target_message_id"))
    if chat_id is None or message_id is None:
        return None
    return (chat_id, message_id)


def _review_reason(event: dict[str, object]) -> str | None:
    reason = _clean_display(event.get("short_reason"))
    if reason:
        return reason
    probability = _probability(event.get("spam_probability"))
    if probability is not None:
        return f"вероятность спама {probability}%"
    signals = event.get("high_risk_signals")
    if isinstance(signals, (list, tuple)) and signals:
        return f"риск: {_label(signals[0])}"
    return None


def _resolution_reason(value: object) -> str | None:
    if value is None:
        return None
    return _label(value)


def notify_console(message: str, prefix: str = "Bot") -> None:
    """Send a short human-readable message to stderr so it's visible in the terminal."""
    print(f"[{prefix}] {message}", file=sys.stderr)
