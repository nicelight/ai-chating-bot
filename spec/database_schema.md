# Спецификация схемы базы данных

## 1. ER-диаграмма (Mermaid)

```mermaid
erDiagram
    Groups ||--o{ GroupMembers : "contains"
    Users ||--o{ GroupMembers : "is member of"
    Groups ||--|{ AiConversationSettings : "has"

    Groups {
        INTEGER id PK "Primary Key"
        INTEGER telegram_chat_id UK "Unique"
    }

    Users {
        INTEGER id PK "Primary Key"
        INTEGER telegram_user_id UK "Unique"
        TEXT username
    }

    GroupMembers {
        INTEGER user_id PK, FK "Composite PK, Foreign Key to Users"
        INTEGER group_id PK, FK "Composite PK, Foreign Key to Groups"
        INTEGER karma
    }

    AiConversationSettings {
        INTEGER group_id PK, FK "Primary Key, Foreign Key to Groups"
        BOOLEAN is_active
        TEXT role
        INTEGER message_count
        TIMESTAMP last_message_time
    }
```

## 2. Обзор

Для хранения состояния и настроек бота используется реляционная база данных SQLite. Схема спроектирована с учетом будущей расширяемости для таких функций, как модерация и система кармы. Взаимодействие с базой данных осуществляется асинхронно с помощью библиотеки `aiosqlite`.

## 2. Структура таблиц

### Таблица `Groups`
Хранит информацию о чатах, в которых установлен бот.

| Имя колонки      | Тип     | Ограничения                  | Описание                               |
| ---------------- | ------- | ---------------------------- | -------------------------------------- |
| `id`             | INTEGER | PRIMARY KEY AUTOINCREMENT    | Внутренний уникальный идентификатор.   |
| `telegram_chat_id` | INTEGER | UNIQUE, NOT NULL             | Уникальный ID чата из Telegram.        |

---

### Таблица `Users`
Хранит информацию об уникальных пользователях, которые взаимодействовали с ботом.

| Имя колонки        | Тип     | Ограничения                  | Описание                                 |
| ------------------ | ------- | ---------------------------- | ---------------------------------------- |
| `id`               | INTEGER | PRIMARY KEY AUTOINCREMENT    | Внутренний уникальный идентификатор.     |
| `telegram_user_id` | INTEGER | UNIQUE, NOT NULL             | Уникальный ID пользователя из Telegram.  |
| `username`         | TEXT    |                              | Последнее известное имя пользователя.    |

---

### Таблица `GroupMembers`
Связующая таблица между пользователями и группами. Позволяет хранить уникальные для пары "пользователь-группа" данные, например, карму.

| Имя колонки | Тип     | Ограничения                               | Описание                               |
| ----------- | ------- | ----------------------------------------- | -------------------------------------- |
| `user_id`   | INTEGER | NOT NULL, FOREIGN KEY (`Users.id`)        | Ссылка на `id` пользователя.           |
| `group_id`  | INTEGER | NOT NULL, FOREIGN KEY (`Groups.id`)       | Ссылка на `id` группы.                 |
| `karma`     | INTEGER | DEFAULT 0                                 | Карма пользователя в данной группе.    |
|             |         | PRIMARY KEY (`user_id`, `group_id`)       | Гарантирует уникальность записи.       |

---

### Таблица `AiConversationSettings`
Хранит все настройки, связанные с работой AI-ассистента в конкретной группе.

| Имя колонки         | Тип       | Ограничения                        | Описание                                                              |
| ------------------- | --------- | ---------------------------------- | --------------------------------------------------------------------- |
| `group_id`          | INTEGER   | PRIMARY KEY, FOREIGN KEY (`Groups.id`) | Ссылка на `id` группы.                                                |
| `is_active`         | BOOLEAN   | DEFAULT 0                          | Флаг, активен ли бот в данный момент.                                 |
| `role`              | TEXT      | DEFAULT 'You are a helpful assistant.' | Роль (системный промпт) для LLM.                                      |
| `message_count`     | INTEGER   | DEFAULT 0                          | Счетчик новых сообщений для выхода из режима "паузы".                 |
| `last_message_time` | TIMESTAMP |                                    | Время последнего сообщения для отслеживания неактивности.             |
цц