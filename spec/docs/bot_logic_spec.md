> Status banner: Reference for the current conversation bot implementation. Canonical artifacts win on conflict; read `spec/README.md`, `spec/intent.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/l1-trace.md`, `spec/api/telegram-interface.yaml`, and the related schemas in `spec/schemas/` first.

# Conversation Bot Behaviour Specification

This document describes how the Telegram bot behaves at runtime and how the conversation feature is wired into the code under `src/handlers/conversation/`.

## 1. Goals

- Let group administrators enable or disable the AI assistant per chat without redeploying.
- Persist persona (`role`), goal, message cadence, and inactivity timeout per group.
- Keep a rolling history (100 entries) that is suitable for prompt construction.
- React immediately to direct replies and name-trigger calls while also supporting proactive answers after a quiet period.
- Provide deterministic safeguards: admin-only commands, per-chat locks, bounded counters.

## 2. Command Matrix

All conversation **configuration** commands work only in group or supergroup chats. Commands marked *admin* require the sender to be a chat creator or administrator (`is_user_admin`). The `/help` command only replies privately to the administrator or creator who invokes it from their group.

| Command | Scope | Behaviour |
| --- | --- | --- |
| `/startconv` | admin | Enables conversation mode, upserts `AiConversationSettings.is_active = 1`, resets `message_count`, mirrors flag to `Groups.is_conversation_active`. |
| `/stopconv` | admin | Disables conversation mode and resets the counter. |
| `/role <text>` | admin | Stores persona text; empty payload is rejected. |
| `/goal <text>` | admin | Stores conversational goal; empty payload is rejected. |
| `/periodmsg <n>` | admin | Sets messages-per-reply threshold (`MIN_MESSAGE_PERIOD ≤ n ≤ MAX_MESSAGE_PERIOD`), then resets the counter. |
| `/stillsec <seconds>` | admin | Sets inactivity timeout (`MIN_INACTIVITY_TIMEOUT ≤ seconds ≤ MAX_INACTIVITY_TIMEOUT`). |
| `/repliescap <n>` | admin | Sets the assistant-call cap per user (`MIN_REPLIES_CAP ≤ n ≤ MAX_REPLIES_CAP`). The counted calls are direct replies to the bot and `бригадир` name-trigger messages. |
| `/redirgroup <target>` / `/redirectgroup <target>` | admin | Sets an optional public group username used for redirect replies (anti-flood). Validates the group exists and the bot can post there. |
| `/statusconv` | everyone | Displays whether the bot is active, current thresholds, role, and goal (with defaults if unset). |
| `/help` | group admin | Displays a private command reference. |

Validation failures (not a group chat, not an admin, missing argument, invalid range) produce descriptive replies for the commands that perform validation.

## 3. Persistence Model

- `Groups` table: `telegram_chat_id` + cached `is_conversation_active`.
- `AiConversationSettings`: `group_id` primary key storing `is_active`, `role`, `goal`, `message_count`, `message_period`, `inactivity_timeout`, `replies_cap`, optional `redirection_group`, `last_message_time`.
- `AssistantCallLimits`: per-user assistant-call events and lockouts scoped to one group.
- Lightweight migrations inside `initialize_db()` ensure columns exist and sync `Groups.is_conversation_active` from stored settings.
- Settings readers (`get_conversation_settings`, `get_role_and_goal`) fall back to environment defaults (`COUNT_NEW_MSG`, `INACTIVE_TIME_SEC`) and `role = "You are a helpful assistant."`, `goal = ""`.

### 3.1 History Persistence (JSON Snapshot)

- **On Shutdown**: The bot dumps per-chat `MemoryStorage` history into `logs/chats_history/for_startup/<chat_id>.jsonl` (one JSON object per line) so conversation continuity survives restarts.
- **On Startup**: The bot reads `logs/chats_history/for_startup/*.jsonl` and restores each chat's history back into FSM storage.
- **Restore Note**: During restore, only `role` and `content` are kept; any extra fields that existed in the dump (e.g. `author_id`, `is_reply_to_bot`) are intentionally dropped by the validator.
- **Log Maintenance**: To prevent indefinite growth, `logs/bot.log` and `logs/final_prompt.md` are truncated to the last 500 lines on every startup (`trim_file_lines`).

## 4. Message Flow

### 4.1 History Management

- FSM `MemoryStorage` keeps per-chat data keyed by `(bot_id, chat_id, user_id=chat_id)`.
- Stored keys: `history` (list of dicts) and `pending_history`.
- Messages are trimmed to `MAX_HISTORY_MESSAGES` (100). Each entry is `{"role": "user"|"assistant", "content": "<Author>: <text>"}`. Author name is taken from `from_user.full_name`, `sender_chat.title`, or falls back to a generic placeholder string.
- User entries also record metadata used by prompt and rate-limit logic: `author_id` (Telegram user id or chat id fallback), `is_reply_to_bot` (boolean), and whether a message was a name-trigger call.

### 4.2 Counters and Timers

- Every eligible group message calls `update_message_counter_and_time()` which increments `message_count` and stores the current timestamp.
- When the new `message_count` reaches `message_period`, the handler schedules a background task with the current inactivity timeout.
- `reset_message_counter()` is called after the bot sends a reply (direct, brigadier trigger, or inactivity trigger). It is also called when the inactivity prompt returns the explicit no-op marker `__NO_REPLY__`.

### 4.3 Response Triggers

1. **Direct reply**: If a user replies to the bot's message, `handle_reply_to_bot` fires immediately. It appends the reply to history, builds a `mode="direct"` prompt (highlighting the replier), requests the LLM, and responds in-thread.
   - The direct reply is a counted assistant call for the conversation rate-limit policy.
2. **Keyword trigger**: If a message contains the keyword stored in `BRIGADIER_TRIGGER` as a standalone word (current value: lower-case «бригадир»), `_handle_brigadier_trigger` appends that trigger message to `history`, sends an immediate answer using `mode="name_trigger"`, and does not append the trigger message to `pending_history`. This mode must not use the `__NO_REPLY__` suppression marker.
   - The keyword trigger is a counted assistant call for the conversation rate-limit policy.
3. **Inactivity**: When message count reaches the threshold, `conversation_processing_task` waits for the configured inactivity timeout. After the sleep it re-reads settings; if a newer message arrived within the timeout window, the response is cancelled. Otherwise it builds `mode="inactivity"`. In this mode the model may return the exact marker `__NO_REPLY__`; the bot then sends nothing, removes only pending entries covered by the processed snapshot, and resets the message counter.

### 4.4 Assistant-Call Cap

- The cap is scoped to `(group_id, telegram_user_id)`.
- Counted calls are direct replies to the bot and `бригадир` name-trigger messages.
- The cap is exceeded after more than the group's configured assistant-call cap within the previous 2 hours. The default cap is 10.
- The call that exceeds the cap is not sent to the LLM.
- After the cap is exceeded, the participant is locked out of assistant responses in that group until the next UTC calendar day.
- At the start of a new UTC calendar day, all assistant-call counters and lockouts reset for all users.
- The effective count window starts at the later of `now - 2 hours` and the current calendar-day start.
- If `redirection_group` is configured, the bot may point the user there. If it is not configured, the visible reply is exactly `об этом можем поговорить завтра`.

### 4.5 Background Task Guarantees

- `chat_processing_locks` (per-chat asyncio locks) ensure only one inactivity task processes the post-timeout LLM/send section at a time. Multiple sleeping timer tasks may exist before they reach the lock.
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

- `prompt_builder.build_prompt` returns a `PromptPayload` with:
  - `system`: group persona from `/role`, stable behaviour rules from `src/prompts/prompt_system_base.md`, and shared answer rules from `src/prompts/prompt_answering.md`.
  - `user`: goal text from `/goal`, supplemental rules from `src/prompts/prompt_goal.md`, the latest transcript, and one mode-specific prompt file.
  - `allows_no_reply`: `true` only for `mode="inactivity"`.
- Supported prompt modes are `inactivity`, `name_trigger`, and `direct`.
- The final payload is logged to `logs/final_prompt.md` as `system: ...` and `content: ...` before sending it to the VoidAI API (`get_llm_response`).

### 9.1 Prompt State Merge Rules

- Inactivity processing uses a snapshot of `history`/`pending_history` for prompt construction.
- Before writing the assistant response back to FSM storage, handlers re-read current chat state and append the assistant entry to the latest `history` to avoid overwriting messages that arrived while the LLM request was in flight.
- For inactivity no-op or sent responses, only pending entries covered by the processed snapshot are removed; newer pending entries remain for later processing.
