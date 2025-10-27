# Структура проекта

Актуальная структура репозитория `ai-chating-bot` на момент обновления:

```
ai-chating-bot/
├── .env
├── .gitattributes
├── .gitignore
├── available_models.txt
├── brief.md
├── db.sqlite3
├── requirements.txt
├── spec/
│   ├── bot_logic_spec.md
│   ├── database_schema.md
│   ├── llm_api_spec.md
│   └── project_structure.md
└── src/
    ├── __init__.py
    ├── config.py
    ├── main.py
    ├── database/
    │   ├── __init__.py
    │   └── database.py
    ├── handlers/
    │   ├── __init__.py
    │   ├── common.py
    │   └── conversation.py
    └── services/
        ├── __init__.py
        └── voidai_api.py
```

## 1. Корневые файлы

- `.env` — рабочие значения токенов и ключей (не коммитятся). Обязательные переменные перечислены в `src/config.py`.
- `requirements.txt` — список Python-зависимостей (aiogram, aiosqlite, aiohttp, python-dotenv и др.).
- `available_models.txt` — вспомогательный список моделей VoidAI (используется вручную для подбора модели).
- `db.sqlite3` — локальная база данных по умолчанию.
- `brief.md` — текстовое описание проекта.

## 2. Каталог `src/`

| Путь                         | Назначение                                                                                         |
|------------------------------|-----------------------------------------------------------------------------------------------------|
| `src/main.py`                | Точка входа. Настраивает логирование, инициализирует БД, создаёт `Bot` и `Dispatcher`, регистрирует роутеры, запускает polling. |
| `src/config.py`              | Загружает переменные окружения через `python-dotenv`, экспортирует константы для остальных модулей. |
| `src/database/database.py`   | Содержит `initialize_db()` и SQL для создания всех таблиц (Groups, Users, GroupMembers, AiConversationSettings). |
| `src/handlers/common.py`     | Простые хендлеры общего назначения (например, `/start`).                                           |
| `src/handlers/conversation.py` | Основная бизнес-логика бота: команды `/startconv`, `/stopconv`, `/role`, сбор истории, таймеры тишины, обработка reply, вызовы LLM. |
| `src/services/voidai_api.py` | Интеграция с VoidAI: функция `get_llm_response()` выполняет POST-запрос и возвращает текст ответа. |

FSM-данные (история сообщений) хранятся в памяти (`aiogram.fsm.storage.memory.MemoryStorage`), поэтому для долгосрочной эксплуатации рекомендуется заменить её на Redis/БД.

## 3. Каталог `spec/`

Содержит синхронизированные спецификации:

- `bot_logic_spec.md` — бизнес-логика бота и сценарии общения.
- `database_schema.md` — схема SQLite и описание таблиц.
- `llm_api_spec.md` — взаимодействие с VoidAI.
- `project_structure.md` — текущий документ.

Документы следует обновлять при каждом изменении поведения/архитектуры.
