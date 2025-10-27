# Спецификация схемы базы данных

Бот использует SQLite (через `aiosqlite`). Путь к файлу задаётся переменной окружения `DATABASE_PATH` (по умолчанию `db.sqlite3`). Все таблицы создаются функцией `initialize_db()` из `src/database/database.py`.

## 1. ER-диаграмма

```mermaid
erDiagram
    Groups ||--o{ GroupMembers : "contains"
    Users ||--o{ GroupMembers : "has"
    Groups ||--|| AiConversationSettings : "has"

    Groups {
        INTEGER id PK "AUTOINCREMENT"
        INTEGER telegram_chat_id UK "Telegram chat id"
    }
    Users {
        INTEGER id PK "AUTOINCREMENT"
        INTEGER telegram_user_id UK "Telegram user id"
        TEXT username
    }
    GroupMembers {
        INTEGER user_id PK, FK "-> Users.id"
        INTEGER group_id PK, FK "-> Groups.id"
        INTEGER karma "DEFAULT 0"
    }
    AiConversationSettings {
        INTEGER group_id PK, FK "-> Groups.id"
        BOOLEAN is_active "DEFAULT 0"
        TEXT role "DEFAULT 'You are a helpful assistant.'"
        TEXT goal "DEFAULT ''"
        INTEGER message_count "DEFAULT 0"
        TIMESTAMP last_message_time
    }
```

> Примечание: на текущий момент код обращается только к `Groups` и `AiConversationSettings`, но таблицы `Users` и `GroupMembers` подготовлены для будущего расширения (учёт участников и кармы).

## 2. Таблицы

### 2.1 Groups

| Поле               | Тип     | Ограничения                     | Описание                                    |
|--------------------|---------|---------------------------------|---------------------------------------------|
| `id`               | INTEGER | PRIMARY KEY AUTOINCREMENT       | Внутренний идентификатор группы.            |
| `telegram_chat_id` | INTEGER | UNIQUE, NOT NULL                | Идентификатор группового чата Telegram.     |

### 2.2 Users

| Поле                 | Тип     | Ограничения               | Описание                                      |
|----------------------|---------|---------------------------|-----------------------------------------------|
| `id`                 | INTEGER | PRIMARY KEY AUTOINCREMENT | Внутренний идентификатор пользователя.        |
| `telegram_user_id`   | INTEGER | UNIQUE, NOT NULL          | Telegram ID пользователя.                     |
| `username`           | TEXT    | NULL                      | Username (без `@`), хранится при наличии.     |

### 2.3 GroupMembers

| Поле       | Тип     | Ограничения                                           | Описание                                              |
|------------|---------|-------------------------------------------------------|-------------------------------------------------------|
| `user_id`  | INTEGER | NOT NULL, REFERENCES `Users(id)`                      | Ссылка на пользователя.                               |
| `group_id` | INTEGER | NOT NULL, REFERENCES `Groups(id)`                     | Ссылка на группу.                                     |
| `karma`    | INTEGER | DEFAULT 0                                             | Значение кармы/рейтинга в группе.                     |
|            |         | PRIMARY KEY (`user_id`, `group_id`)                   | Обеспечивает уникальность пары пользователь–группа.   |

### 2.4 AiConversationSettings

| Поле               | Тип       | Ограничения                             | Описание                                                                 |
|--------------------|-----------|-----------------------------------------|--------------------------------------------------------------------------|
| `group_id`         | INTEGER   | PRIMARY KEY, REFERENCES `Groups(id)`    | Ссылка на группу, для которой действуют настройки.                      |
| `is_active`        | BOOLEAN   | DEFAULT 0                               | Флаг активности режима автоответов.                                     |
| `role`             | TEXT      | DEFAULT `'You are a helpful assistant.'`| Системная подсказка (persona) для LLM.                                  |
| `goal`             | TEXT      | DEFAULT `''`                            | Пользовательская цель разговора, используется в генерации промпта.      |
| `message_count`    | INTEGER   | DEFAULT 0                               | Количество новых сообщений после последнего ответа бота.                |
| `last_message_time`| TIMESTAMP | NULL                                    | Момент получения последнего учтённого сообщения (для таймера тишины).   |

## 3. Особенности работы слоя данных

1. Все операции выполняются в асинхронном контексте при помощи `aiosqlite.connect(DATABASE_PATH)`.
2. `Groups` создаётся «по требованию» при первом сообщении из чата или при вызове `/startconv`.
3. `AiConversationSettings` создаётся/обновляется через `INSERT ... ON CONFLICT(group_id) DO UPDATE`, что позволяет одной командой менять статус и роль.
4. При сбросе `message_count` (после ответа бота) значение устанавливается в `0`, что автоматически переводит чат в «паузу», пока не будет накоплено `COUNT_NEW_MSG` новых сообщений.
5. Поле `last_message_time` хранится в ISO-формате строки (стандартный формат SQLite) и используется для проверки периода тишины.
6. Колонка `goal` заполняется командами `/goal` и используется конструктором промпта; при обновлениях схемы происходит автоматическое добавление столбца (`ALTER TABLE`).

## 4. Основные операции с БД

```mermaid
flowchart LR
    A[/Входящее сообщение/] --> B[SELECT is_active, message_count]
    B --> C{is_active?}
    C -- Нет --> Z[Выход]
    C -- Да --> D[UPDATE message_count,<br/>last_message_time]
    D --> E{Порог достигнут?}
    E -- Нет --> Z
    E -- Да --> F[conversation_processing_task]
    F --> G[SELECT last_message_time]
    G --> H{Тишина?}
    H -- Нет --> Z
    H -- Да --> I[SELECT role, goal]
    I --> J[После ответа: UPDATE message_count=0]
    J --> Z
```
