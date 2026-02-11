---
id: context
version: 2
updated: 2025-12-26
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

## Конфигурация и секреты
*   **Файл**: `.env` (в корне, не в гите)
*   **Ключи**:
    *   `BOT_TOKEN`: Telegram Bot Token
    *   `VOIDAI_API_KEY`: API Key for LLM
    *   `VOIDAI_MODEL`: Model name (default: `gpt-4o-mini`)
    *   `DATABASE_PATH`: Path to SQLite DB (default: `db.sqlite3`)

## Команды разработчика
*   **Запуск бота**: `python src/main.py`
*   **Миграции**: Автоматически при старте (`src/database/database.py`)

## Мониторинг и Ops
*   **Logs**: Пишутся в `logs/` и частично в консоль.
*   **Health**: Бот падает при критических ошибках БД или API (нужен внешний супервизор, например systemd или Docker restart policy).
