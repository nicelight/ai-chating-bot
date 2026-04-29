---
id: context
version: 3
updated: 2026-04-29
owner: techlead
---

# Устойчивый контекст

## Среды и развёртывания
*   **Local Dev**: Запуск через `python src/main.py`. Требует `.env` файла.

## Стек и архитектура
*   **Language**: Python 3.10+
*   **Bot Framework**: Aiogram 3.x (AsyncIO)
*   **LLM Service**: VoidAI (OpenAI-compatible API)
*   **Database**: SQLite (`aiosqlite`)
*   **Logging**: Standard `logging` module + `notify_console` helper.
*   **Architecture target**: layered monolith with vertical slices under `src/slices/`.
*   **Canonical spec layer**: `spec/README.md`, `spec/intent.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/l1-trace.md`, `spec/spec-graph.yaml`, `spec/schemas/`, `spec/api/`, `spec/errors/`, `spec/policies/`, `spec/events/`.
*   **Legacy references**: `spec/docs/` and `spec/contracts/` are historical/reference material and do not override canonical spec artifacts.

## Конфигурация и секреты
*   **Файл**: `.env` (в корне, не в гите)
*   **Ключи**:
    *   `BOT_TOKEN`: Telegram Bot Token
    *   `VOIDAI_API_KEY`: API Key for LLM
    *   `VOIDAI_MODEL`: Model name (default: `gpt-4o-mini`)
    *   `VOIDAI_SPAM_MODEL`: cheaper model for anti-spam classification; may fall back to `VOIDAI_MODEL` with logging.
    *   `DATABASE_PATH`: Path to SQLite DB (default: `db.sqlite3`)

## Команды разработчика
*   **Запуск бота**: `python src/main.py`
*   **Миграции**: Автоматически при старте (`src/database/database.py`)
*   **Проверка кода**:
    *   `python -m unittest discover -s tests`
    *   `python -m compileall -q src tests`

## Текущий spec focus
*   L1.0 stabilized the existing conversation assistant, admin control, and initial anti-spam assessment contracts.
*   L1.1 adds global participant reputation, cheap-model spam review, inline spam voting, and audit/event contracts.
*   Reputation is global by `telegram_user_id`, active only where `/startconv` is active, and currently comes only from reply thank-you messages.
*   Anti-spam checks every message from users with karma `<= 0`; positive-karma users are checked only on deterministic high-risk signals.
*   Admins, bots, and non-user/sender_chat authors are exempt from anti-spam actions.
*   Reviewed message text is retained for audit for 90 days and must never be quoted in public bot messages.

## Мониторинг и Ops
*   **Logs**: Пишутся в `logs/` и частично в консоль.
*   **Health**: Бот падает при критических ошибках БД или API (нужен внешний супервизор, например systemd или Docker restart policy).
