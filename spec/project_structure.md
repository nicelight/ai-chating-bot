# Структура проекта

Актуальная структура репозитория `ai-chating-bot` на момент обновления:

```
ai-chating-bot/
├── available_models.txt
├── brief.md
├── db.sqlite3
├── logs/
├── requirements.txt
├── spec/
│   ├── bot_logic_spec.md
│   ├── database_schema.md
│   ├── llm_api_spec.md
│   ├── project_structure.md
│   └── prompting/
│       ├── final_prompt.md
│       ├── prompt_answering.md
│       └── prompt_goal.md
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
    ├── services/
    │   ├── __init__.py
    │   ├── prompt_builder.py
    │   └── voidai_api.py
    └── utils/
        ├── __init__.py (может отсутствовать)
        └── logging_helpers.py
```

## 1. Корневые файлы

- `.env` — рабочие значения токенов и ключей (не коммитятся). Обязательные переменные перечислены в `src/config.py`.
- `requirements.txt` — список Python-зависимостей (aiogram, aiosqlite, aiohttp, python-dotenv и др.).
- `available_models.txt` — вспомогательный список моделей VoidAI (используется вручную для подбора модели).
- `db.sqlite3` — локальная база данных по умолчанию.
- `brief.md` — текстовое описание проекта.

## 2. Каталог `src/`

| Путь                            | Назначение                                                                                                     |
|---------------------------------|-----------------------------------------------------------------------------------------------------------------|
| `src/main.py`                   | Точка входа: настройка логирования, инициализация БД, запуск `Dispatcher` и polling.                           |
| `src/config.py`                 | Загружает переменные окружения (`BOT_TOKEN`, `VOIDAI_API_KEY`, `INACTIVE_TIME_SEC`, `COUNT_NEW_MSG` и др.).    |
| `src/database/database.py`      | Создаёт таблицы `Groups`, `Users`, `GroupMembers`, `AiConversationSettings`, выполняет миграции (добавление `goal`). |
| `src/handlers/common.py`        | Общие команды, например `/start`.                                                                              |
| `src/handlers/conversation.py`  | Основная бизнес-логика: обработка команд, накопление истории, фоновые задачи, ответы на реплаи, typing-индикатор. |
| `src/services/prompt_builder.py`| Собирает текст промпта: подтягивает цель и правила из `spec/prompting`, формирует секции `# Цель`, `# Контекст`, `# Формат вывода`. |
| `src/services/voidai_api.py`    | Отправляет запросы к VoidAI, логирует промпты в `spec/prompting/final_prompt.md`, обрабатывает ошибки API.     |
| `src/utils/logging_helpers.py`  | Вспомогательные функции для вывода сообщений в консоль (`notify_console`).                                     |

## 3. Взаимосвязь основных модулей

```mermaid
graph TD
    subgraph Telegram
        A[aiogram Dispatcher]
    end
    A --> B[handlers/conversation.py]
    B --> C[services/prompt_builder.py]
    C --> D[spec/prompting/prompt_goal.md]
    C --> E[spec/prompting/prompt_answering.md]
    B --> F[services/voidai_api.py]
    F --> G[(VoidAI API)]
    B --> H[database/database.py]
    H --> I[(AiConversationSettings)]
    F --> J[spec/prompting/final_prompt.md]
    B --> K[utils/logging_helpers.py]
```

FSM-данные (`history`, `pending_history`) хранятся в памяти (`MemoryStorage`). Для продакшн-развёртывания рекомендуется заменить её на Redis или другую внешнюю память.
