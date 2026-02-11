# Conversation Bot Behaviour Specification

This document describes how the Telegram bot behaves at runtime and how the conversation feature is wired into the code under `src/handlers/conversation/`.

## 1. Goals

- Let group administrators enable or disable the AI assistant per chat without redeploying.
- Persist persona (`role`), goal, message cadence, and inactivity timeout per group.
- Keep a rolling history (100 entries) that is suitable for prompt construction.
- React immediately to direct replies while also supporting proactive answers after a quiet period.
- Provide deterministic safeguards: admin-only commands, per-chat locks, bounded counters.

## 2. Command Matrix

All commands work only in group or supergroup chats. Commands marked *admin* require the sender to be a chat creator or administrator (`is_user_admin`).

| Command | Scope | Behaviour |
| --- | --- | --- |
| `/startconv` | admin | Enables conversation mode, upserts `AiConversationSettings.is_active = 1`, resets `message_count`, mirrors flag to `Groups.is_conversation_active`. |
| `/stopconv` | admin | Disables conversation mode and resets the counter. |
| `/role <text>` | admin | Stores persona text; empty payload is rejected. |
| `/goal <text>` | admin | Stores conversational goal; empty payload is rejected. |
| `/periodmsg <n>` | admin | Sets messages-per-reply threshold (`MIN_MESSAGE_PERIOD ≤ n ≤ MAX_MESSAGE_PERIOD`), then resets the counter. |
| `/stillsec <seconds>` | admin | Sets inactivity timeout (`MIN_INACTIVITY_TIMEOUT ≤ seconds ≤ MAX_INACTIVITY_TIMEOUT`). |
| `/statusconv` | everyone | Displays whether the bot is active, current thresholds, role, and goal (with defaults if unset). |

Validation failures (not a group chat, not an admin, missing argument, invalid range) produce descriptive replies.

## 3. Persistence Model

- `Groups` table: `telegram_chat_id` + cached `is_conversation_active`.
- `AiConversationSettings`: `group_id` primary key storing `is_active`, `role`, `goal`, `message_count`, `message_period`, `inactivity_timeout`, `last_message_time`.
- Lightweight migrations inside `initialize_db()` ensure columns exist and sync `Groups.is_conversation_active` from stored settings.
- Settings readers (`get_conversation_settings`, `get_role_and_goal`) fall back to environment defaults (`COUNT_NEW_MSG`, `INACTIVE_TIME_SEC`) and `role = "You are a helpful assistant."`, `goal = ""`.

### 3.1 History Persistence (JSON Snapshot)

- **On Shutdown**: The bot dumps the in-memory `MemoryStorage` history for all active chats to `chats_history_dump.json`. This ensures conversation continuity across restarts.
- **On Startup**: The bot loads this file back into memory.
- **Log Maintenance**: To prevent indefinite growth, `logs/bot.log` and `logs/final_prompt.md` are truncated to the last 500 lines on every startup (`trim_file_lines`).

## 4. Message Flow

### 4.1 History Management

- FSM `MemoryStorage` keeps per-chat data keyed by `(bot_id, chat_id, user_id=chat_id)`.
- Stored keys: `history` (list of dicts) and `pending_history`.
- Messages are trimmed to `MAX_HISTORY_MESSAGES` (100). Each entry is `{"role": "user"|"assistant", "content": "<Author>: <text>"}`. Author name is taken from `from_user.full_name`, `sender_chat.title`, or falls back to a generic placeholder string.

### 4.2 Counters and Timers

- Every eligible group message calls `update_message_counter_and_time()` which increments `message_count` and stores the current timestamp.
- When the new `message_count` reaches `message_period`, the handler schedules a background task with the current inactivity timeout.
- `reset_message_counter()` is called after the bot sends a reply (direct, brigadier trigger, or inactivity trigger).

### 4.3 Response Triggers

1. **Direct reply**: If a user replies to the bot's message, `handle_reply_to_bot` fires immediately. It appends the reply to history, builds a `mode="direct"` prompt (highlighting the replier), requests the LLM, and responds in-thread.
2. **Keyword trigger**: If a message matches the keyword stored in `BRIGADIER_TRIGGER` (current value: lower-case «бригадир»), `_handle_brigadier_trigger` sends an immediate proactive answer using the latest history.
3. **Inactivity**: When message count reaches the threshold, `conversation_processing_task` waits for the configured inactivity timeout. After the sleep it re-reads settings; if a newer message arrived within the timeout window, the response is cancelled. Otherwise it sends a proactive reply with `mode="initiative"`.

### 4.4 Background Task Guarantees

- `chat_processing_locks` (per-chat asyncio locks) ensure only one inactivity task runs at a time.
- Each task uses `ChatActionSender` to display the typing indicator while contacting the LLM.
- Exceptions inside background tasks are logged and surfaced via `notify_console`.

## 5. Message Delivery

- `_send_text_in_chunks` splits long responses into `CHUNK_SIZE = 4000` character segments and sends them sequentially with a `SEND_DELAY_SECONDS = 2` pause to stay within Telegram limits.
- If the first chunk contains code fences, the helper adds a trailing newline + closing ``` to prevent truncated formatting.

## 6. Admin Detection and Bot Metadata

- `is_user_admin` relies on `bot.get_chat_member` and accepts `creator` and `administrator` statuses (`ADMIN_STATUSES`).
- `get_bot_display_name` caches `bot.get_me()` result to label assistant messages consistently inside the stored history.

## 7. Error Handling and Notifications

- All handlers wrap their main logic with `try/except` and log context-rich errors (chat ID, message ID, etc.).
- User-facing issues (API errors, send failures) trigger `notify_console` messages with `CONSOLE_PREFIX = "Conversation"` so the operator sees them in stderr.
- `notify_console` is also used during bootstrapping (`BOOTSTRAP_PREFIX = "Bootstrap"` in `main.py`).

## 8. Limits and Defaults

- `MAX_HISTORY_MESSAGES = 100`.
- `MIN_MESSAGE_PERIOD = 1`, `MAX_MESSAGE_PERIOD = 500`.
- `MIN_INACTIVITY_TIMEOUT = 5`, `MAX_INACTIVITY_TIMEOUT = 86_400` seconds (one day).
- Environment defaults pulled once on start: `COUNT_NEW_MSG`, `INACTIVE_TIME_SEC`.
- Responses rely on values stored in SQLite; the bot tolerates missing rows by lazily creating them.

## 9. Prompt Integration

- `prompt_builder.build_prompt_content` assembles the user payload for the LLM using:
  - Goal text supplied by `/goal` plus supplemental rules from `spec/prompting/prompt_goal.md`.
  - Conversation transcript (latest messages) and formatting rules from `spec/prompting/prompt_answering.md`.
  - Mode-specific suffix: `initiative` (proactive) vs `direct` (reply).
- The final payload is logged to `logs/final_prompt.md` alongside the system `role` before sending it to the VoidAI API (`get_llm_response`).
