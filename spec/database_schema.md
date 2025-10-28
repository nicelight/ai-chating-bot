# Database Schema

The bot uses SQLite via `aiosqlite`. The file path is controlled by `DATABASE_PATH` (default `db.sqlite3`). Tables are created and migrated in `src/database/database.py::initialize_db`.

## 1. Entities

```
Users ---< GroupMembers >--- Groups ---1--- AiConversationSettings
```

| Table | Purpose |
| --- | --- |
| `Groups` | Maps Telegram chat IDs to internal IDs and caches whether conversation mode is active. |
| `Users` | Placeholder for future user-level features (e.g., karma). Currently unused by handlers. |
| `GroupMembers` | Junction table that links users and groups, prepared for future expansion. |
| `AiConversationSettings` | Stores per-group configuration and counters for the conversation feature. |

At runtime only `Groups` and `AiConversationSettings` are touched. The other tables allow painless feature growth.

## 2. Table Definitions

### 2.1 `Groups`

| Column | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Internal group identifier. |
| `telegram_chat_id` | INTEGER | UNIQUE NOT NULL | Telegram chat ID (negative for supergroups). |
| `is_conversation_active` | INTEGER | NOT NULL DEFAULT 0 | Cached activation flag used at startup. |

### 2.2 `Users`

| Column | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Internal user identifier. |
| `telegram_user_id` | INTEGER | UNIQUE NOT NULL | Telegram user ID. |
| `username` | TEXT | NULL | Username without `@`. |

### 2.3 `GroupMembers`

| Column | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `user_id` | INTEGER | NOT NULL REFERENCES `Users(id)` | Linked user. |
| `group_id` | INTEGER | NOT NULL REFERENCES `Groups(id)` | Linked group. |
| `karma` | INTEGER | DEFAULT 0 | Placeholder metric. |
| Primary key | (`user_id`, `group_id`) | | Prevents duplicates. |

### 2.4 `AiConversationSettings`

| Column | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `group_id` | INTEGER | PRIMARY KEY REFERENCES `Groups(id)` | One row per group. |
| `is_active` | BOOLEAN | DEFAULT 0 | Whether conversation mode is enabled. |
| `role` | TEXT | DEFAULT `"You are a helpful assistant."` | Persona seed for prompts. |
| `goal` | TEXT | DEFAULT `""` | Business goal or focus of the conversation. |
| `message_count` | INTEGER | DEFAULT 0 | Number of messages since last reply. |
| `message_period` | INTEGER | NULL | Override for `/periodmsg`. |
| `inactivity_timeout` | INTEGER | NULL | Override for `/stillsec`. |
| `last_message_time` | TIMESTAMP | NULL | Timestamp of the last counted message. |

> When `message_period` or `inactivity_timeout` is `NULL`, the runtime falls back to environment defaults (`COUNT_NEW_MSG`, `INACTIVE_TIME_SEC`).

## 3. Access Patterns

- **Bootstrap**: `get_or_create_group(chat_id)` inserts into `Groups`. Subsequent settings updates upsert into `AiConversationSettings`.
- **Command writes**: `/startconv`, `/stopconv`, `/role`, `/goal`, `/periodmsg`, `/stillsec` all use `INSERT ... ON CONFLICT(group_id) DO UPDATE` to keep rows in sync. `/startconv` and `/stopconv` also update `Groups.is_conversation_active`.
- **Counters**: `update_message_counter_and_time` increases `message_count` and stores `datetime.now()`. `reset_message_counter` sets the counter back to zero.
- **Reads**: `get_conversation_settings` joins `Groups` and `AiConversationSettings`, merges defaults, and parses ISO timestamps. `get_role_and_goal` returns persona text for prompt construction.

## 4. Migrations

`initialize_db()` checks `PRAGMA table_info` for both tables. If new columns (`is_conversation_active`, `goal`, `message_period`, `inactivity_timeout`) are missing, it adds them in place. After migrations it synchronises `Groups.is_conversation_active` with `AiConversationSettings.is_active` so existing groups keep their state.
