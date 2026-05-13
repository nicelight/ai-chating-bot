# Runbook

Техническая памятка по запуску, обслуживанию и проверке **Бригадира**.

## Стек

- Python 3.10+
- aiogram 3.x
- SQLite + aiosqlite
- VoidAI-compatible chat completions
- layered monolith, vertical slices в `src/slices/`

## Структура

| Путь | Назначение |
| --- | --- |
| `src/main.py` | точка входа |
| `src/handlers/conversation/` | команды и разговорный поток |
| `src/handlers/anti_spam/` | Telegram-интеграция антиспама |
| `src/slices/conversation_assistant/` | логика выбора ответа |
| `src/slices/anti_spam/` | политика спама, голосований и действий |
| `src/slices/participant_reputation/` | карма участников |
| `src/database/database.py` | SQLite-схема и миграции |
| `src/services/voidai_api.py` | клиент VoidAI |
| `src/services/prompt_builder.py` | сборка промптов |
| `spec/` | источник правды по поведению проекта |

## Локальный запуск

```bash
python -m pip install -r requirements.txt
python -m src.main
```

`.env` в корне проекта:

```env
BOT_TOKEN=telegram_bot_token
VOIDAI_API_KEY=voidai_api_key

VOIDAI_MODEL=gpt-4o-mini
VOIDAI_SPAM_MODEL=gpt-4o-mini
DATABASE_PATH=db.sqlite3
BOT_OWNER_USER_IDS=5281851429
COUNT_NEW_MSG=5
INACTIVE_TIME_SEC=30
DEBUG=false
```

`DATABASE_PATH=db.sqlite3` считается относительно корня проекта, а не текущей директории запуска.

## Docker

```bash
docker compose up -d --build
```

В Docker:

- база: `./data`;
- логи: `./logs`.

## Telegram-права

Минимум для разговорного режима:

- бот добавлен в группу;
- privacy mode у бота не мешает нужному сценарию;
- группа разрешена через `/addclientgroup <group_id>`.

Для модерации:

- удаление спама: право удалять сообщения;
- автобан: право банить участников;
- мут за мат: право ограничивать участников.

## Антиспам env

```env
SPAM_VOTE_THRESHOLD=0.4
SPAM_AUTO_BAN_THRESHOLD=0.8
SPAM_VOTE_TIMEOUT_MINUTES=120
SPAM_VOTE_CHECK_INTERVAL_SECONDS=60
SPAM_AUDIT_RETENTION_DAYS=90
```

Инварианты:

- `/banlevel` должен быть выше `/voteforbanlevel`;
- для удаления, банов и мутов бот должен быть администратором группы;
- для мутов нужно право ограничивать участников.

## Логи и данные

| Путь | Что внутри |
| --- | --- |
| `logs/bot.log` | основной лог |
| `logs/final_prompt.md` | последние промпты в VoidAI |
| `logs/chats_history/` | история чатов для восстановления после рестарта |
| `db.sqlite3` или `data/` | SQLite-база |

## Проверка

```bash
python -m compileall -q src tests
python -m unittest discover -s tests
pytest
```

Тесты покрывают команды, разговорный поток, антиспам, голосования, карму, контракты и совместимость SQLite.

## Работа со спеками

`spec/` — источник правды. Для нетривиальных изменений сначала обновлять спецификации, затем код и тесты.

Ключевые входы:

- `spec/README.md`
- `spec/intent.md`
- `spec/architecture.md`
- `spec/l1-scope.md`
- `spec/l1-trace.md`
- `spec/spec-graph.yaml`
- `spec/VERSION.json`
