> Status banner: Current SQLite implementation reference. Canonical artifacts win on conflict; read `spec/README.md`, `spec/l1-scope.md`, `spec/l1-trace.md`, and the canonical entity schemas in `spec/schemas/` first.

# Database Schema

The bot uses SQLite via `aiosqlite`. The file path is controlled by `DATABASE_PATH` (default `db.sqlite3`). Tables are created and migrated in `src/database/database.py::initialize_db`.

## 1. Entities

```
Users ---< GroupMembers >--- Groups ---1--- AiConversationSettings
Groups ---< AssistantCallLimits
```

| Table | Purpose |
| --- | --- |
| `Groups` | Maps Telegram chat IDs to internal IDs and caches whether conversation mode is active. |
| `Users` | Placeholder for future user-level features (e.g., karma). Currently unused by handlers. |
| `GroupMembers` | Junction table that links users and groups, prepared for future expansion. |
| `AiConversationSettings` | Stores per-group configuration and counters for the conversation feature. |
| `AssistantCallLimits` | Stores counted assistant-call events and per-user lockouts for the conversation rate-limit policy. |

At runtime the conversation feature touches `Groups`, `AiConversationSettings`, and `AssistantCallLimits`. The other tables allow painless feature growth.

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
| `replies_cap` | INTEGER | DEFAULT 10 | Assistant-call cap per user for direct replies and name-trigger messages (used by `/repliescap`). |
| `redirection_group` | TEXT | NULL | Optional public group for redirect replies (used by `/redirgroup`). |
| `auto_ban_report_enabled` | INTEGER | NOT NULL DEFAULT 1 | Whether automatic spam bans publish a public warning. |
| `spam_vote_threshold` | REAL | DEFAULT `SPAM_VOTE_THRESHOLD` | Spam probability at which community voting starts. |
| `spam_auto_ban_threshold` | REAL | DEFAULT `SPAM_AUTO_BAN_THRESHOLD` | Spam probability above which low-karma users are auto-banned. Must be greater than `spam_vote_threshold`. |
| `last_message_time` | TIMESTAMP | NULL | Timestamp of the last counted message. |

> When `message_period`, `inactivity_timeout`, or anti-spam thresholds are `NULL`, the runtime falls back to environment defaults (`COUNT_NEW_MSG`, `INACTIVE_TIME_SEC`, `SPAM_VOTE_THRESHOLD`, `SPAM_AUTO_BAN_THRESHOLD`).

### 2.5 `AssistantCallLimits`

| Column | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Technical row identifier. |
| `group_id` | INTEGER | NOT NULL REFERENCES `Groups(id)` | Source group. |
| `telegram_user_id` | INTEGER | NOT NULL | Telegram user being counted or locked out. |
| `call_type` | TEXT | NOT NULL | Counted call type: `direct_reply_to_bot`, `name_trigger`, or `lockout` for a lockout marker row. |
| `created_at` | TIMESTAMP | NOT NULL | Time the assistant call was observed. |
| `lockout_until` | TIMESTAMP | NULL | If set on a marker row, assistant responses are suppressed until this time. |

## 3. Access Patterns

- **Bootstrap**: `get_or_create_group(chat_id)` inserts into `Groups`. Subsequent settings updates upsert into `AiConversationSettings`.
- **Command writes**: `/startconv`, `/stopconv`, `/role`, `/goal`, `/periodmsg`, `/stillsec`, `/repliescap`, `/redirgroup`, `/redirectgroup` all use `INSERT ... ON CONFLICT(group_id) DO UPDATE` to keep rows in sync. `/startconv` and `/stopconv` also update `Groups.is_conversation_active`.
- **Counters**: `update_message_counter_and_time` increases `message_count` and stores `datetime.now()`. `reset_message_counter` sets the counter back to zero.
- **Assistant-call limits**: direct replies to the bot and `бригадир` name-trigger messages insert rows into `AssistantCallLimits`. The rate-limit check counts rows from the previous 2 hours for `(group_id, telegram_user_id)` and stores `lockout_until` when the cap is exceeded.
- **Reads**: `get_conversation_settings` joins `Groups` and `AiConversationSettings`, merges defaults, and parses ISO timestamps. `get_role_and_goal` returns persona text for prompt construction.

## 4. Migrations

`initialize_db()` checks `PRAGMA table_info` for existing tables and creates missing rate-limit storage. If new columns (`is_conversation_active`, `goal`, `message_period`, `inactivity_timeout`, `replies_cap`, `redirection_group`) are missing, it adds them in place. After migrations it synchronises `Groups.is_conversation_active` with `AiConversationSettings.is_active` and backfills `replies_cap` via `COALESCE`. `redirection_group` may remain `NULL` to represent the first-class "not configured" state.
