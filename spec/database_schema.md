# Database Schema

The bot uses a lightweight SQLite database (accessed via `aiosqlite`). The database file path is controlled by `DATABASE_PATH` (defaults to `db.sqlite3`) and tables are created/migrated inside `src/database/database.py::initialize_db`.

## 1. Entity-Relationship Diagram

```
Groups 1 ──── 1 AiConversationSettings
   │               │
   └─< GroupMembers >─┘
   │
Users
```

| Table | Purpose |
|-------|---------|
| `Groups` | Stores Telegram chat identifiers and cached flags for conversation mode. |
| `Users` | Placeholder for future user-level features (karma, member metadata). |
| `GroupMembers` | Junction table (`user_id`, `group_id`) prepared for future use. |
| `AiConversationSettings` | Stores per-group configuration and counters for the conversation feature. |

Currently only `Groups` and `AiConversationSettings` are read/written by the runtime code; the other tables allow future extensions without migrations.

## 2. Table Definitions

### 2.1 `Groups`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Internal group identifier. |
| `telegram_chat_id` | INTEGER | UNIQUE NOT NULL | Telegram chat ID (can be negative for supergroups). |
| `is_conversation_active` | INTEGER | NOT NULL DEFAULT 0 | Cached flag: whether the group left conversation mode enabled. |

### 2.2 `Users`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Internal user identifier. |
| `telegram_user_id` | INTEGER | UNIQUE NOT NULL | Telegram user ID. |
| `username` | TEXT | NULL | Telegram username (without `@`). |

### 2.3 `GroupMembers`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `user_id` | INTEGER | NOT NULL REFERENCES `Users(id)` | Linked user. |
| `group_id` | INTEGER | NOT NULL REFERENCES `Groups(id)` | Linked group. |
| `karma` | INTEGER | DEFAULT 0 | Placeholder metric. |
| PK | (`user_id`, `group_id`) | | Prevents duplicates. |

### 2.4 `AiConversationSettings`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| `group_id` | INTEGER | PRIMARY KEY REFERENCES `Groups(id)` | One row per Telegram group. |
| `is_active` | BOOLEAN | DEFAULT 0 | Whether conversation mode is enabled. |
| `role` | TEXT | DEFAULT `'You are a helpful assistant.'` | Persona seed for prompts. |
| `goal` | TEXT | DEFAULT `''` | Optional conversation goal. |
| `message_count` | INTEGER | DEFAULT 0 | Counter of messages since last reply. |
| `message_period` | INTEGER | NULL | Custom message-per-response threshold (`/periodmsg`). |
| `inactivity_timeout` | INTEGER | NULL | Custom inactivity timeout in seconds (`/stillsec`). |
| `last_message_time` | TIMESTAMP | NULL | When the last counted message arrived. |

> Defaults: when `message_period` or `inactivity_timeout` are `NULL`, the runtime falls back to environment defaults (`COUNT_NEW_MSG`, `INACTIVE_TIME_SEC`).

## 3. Access Patterns

- **Group bootstrap**: `get_or_create_group(chat_id)` inserts into `Groups` (defaulting `is_conversation_active` to `0`) then ensures there is a corresponding `AiConversationSettings` row when settings are saved.
- **Command writes**: all `/role`, `/goal`, `/startconv`, `/periodmsg`, `/stillsec` commands upsert their values with `INSERT ... ON CONFLICT(group_id) DO UPDATE`. `/startconv` and `/stopconv` additionally update `Groups.is_conversation_active` so the status survives restarts.
- **Counters**: `update_message_counter_and_time` updates `message_count` and `last_message_time`; `reset_message_counter` sets `message_count` to zero after a bot reply.
- **Reads**: `get_conversation_settings` returns a dict containing is_active, counts, per-group overrides, and the parsed timestamp.

Migrations are handled by inspecting `PRAGMA table_info(Groups)` / `PRAGMA table_info(AiConversationSettings)` and adding missing columns (e.g., `goal`, `message_period`, `inactivity_timeout`, `is_conversation_active`) so the bot keeps working across versions. When `is_conversation_active` is introduced, existing data is synchronised from `AiConversationSettings.is_active` to preserve the real status of each group.
