# Conversation Bot Behaviour Specification

This document explains the runtime behaviour of the Telegram bot and the expectations that guide the code under `src/handlers/conversation/`.

## 1. High-Level Goals

- Provide an AI-powered assistant that participates in group chats only when admins enable it.
- Let admins tailor persona, goal, message period, and inactivity timeout per group without redeploying.
- Persist the conversation activation state per group so restarts do not require re-running `/startconv`.
- Keep memory of the last messages compact (50 entries) and suitable for prompt construction.
- Handle both “initiative” replies (after inactivity) and direct replies to the bot in a predictable way.

## 2. Command Overview

All commands work only inside group or supergroup chats. Commands marked *admin* require the sender to be creator/administrator in the chat.

| Command | Scope | Behaviour |
|---------|-------|-----------|
| `/startconv` | admin | Enables conversation mode, persists the active flag, and resets message counter to 0. |
| `/stopconv` | admin | Disables conversation mode, persists the inactive state, and resets the message counter. |
| `/role <text>` | admin | Stores custom persona text for the group. |
| `/goal <text>` | admin | Stores conversational goal. Empty text is rejected. |
| `/periodmsg <n>` | admin | Sets messages-per-response threshold (`n` integer, bounded by `MIN_MESSAGE_PERIOD..MAX_MESSAGE_PERIOD`). Resets counter. |
| `/stillsec <seconds>` | admin | Sets inactivity timeout in seconds (`MIN_INACTIVITY_TIMEOUT..MAX_INACTIVITY_TIMEOUT`). |
| `/statusconv` | everyone | Displays whether the bot is active, current message period, and inactivity timeout (with defaults if unset). |

Validation: commands return an explanatory message if user is not an admin, arguments are missing, or validation fails.

## 3. Data Model

Two tables are used for the conversation feature:

- `Groups`: maps Telegram `chat_id` to internal `group_id` and caches whether conversation mode is currently active.
- `AiConversationSettings`: keyed by `group_id`, stores:
  - `is_active` — whether conversation mode is enabled.
  - `role`, `goal` — prompt modifiers.
  - `message_count` — counter of messages since last bot reply.
  - `message_period` — per-group threshold (fallback `COUNT_NEW_MSG`).
  - `inactivity_timeout` — per-group inactivity period in seconds (fallback `INACTIVE_TIME_SEC`).
  - `last_message_time` — timestamp of the most recent message contributing to the counter.

Defaults from `.env` are used whenever a field is `NULL` or not yet configured by the group.

## 4. Message Handling Flow

```
Incoming group message
   │
   ├─ If conversation disabled → ignore
   ├─ If reply to bot message → handled by direct reply routine
   └─ Otherwise:
        ├─ Ensure group exists (get_or_create_group)
        ├─ Append message to FSM history (trim to 50 entries)
        ├─ Increment message counter + update last_message_time
        ├─ If counter < message_period → stop
        └─ Else:
             ├─ Ensure AsyncLock exists for chat
             └─ Spawn background task with current inactivity timeout
```

### Direct Replies

- Triggered when a user directly replies to the bot’s message.
- Immediately updates history/pending history, increments counters, builds a “direct” prompt, and sends typing action.
- Fetches response from VoidAI and replies to the message in-thread.
- Appends assistant response to history, clears pending history, and resets message counter.

### Inactivity Flow

1. Background task sleeps for the inactivity timeout captured when scheduled.
2. After wakeup it re-reads settings:
   - If `last_message_time` is missing → abort.
   - If the most recent message is newer than the timeout → abort (new activity).
3. Builds initiative prompt from history, sends typing indicator, requests response.
4. Sends message to the group; on success appends assistant entry, clears pending history, resets counter.

### Error Handling

- Any exception in background task is logged and surfaced via `notify_console`.
- Failures to fetch admin status or send messages are logged with context.
- When VoidAI returns empty response, the bot logs an error and skips sending.

## 5. State Management

- FSM MemoryStorage keeps two arrays per chat (`history`, `pending_history`).
  - `history` contains the last 50 message objects (role + author + text).
  - `pending_history` tracks messages since the last bot reply; cleared after successful send.
- The bot’s display name is cached (`get_bot_display_name`) to stabilise assistant entries in history.

## 6. Admin Detection

- `is_user_admin` uses `bot.get_chat_member` and treats `creator` and `administrator` as admins. Failures return `False` and produce a log entry.

## 7. Integration Points

- `prompt_builder.build_prompt_content`: merges stored goal, history, and mode (`direct` or `initiative`) into the payload described in `spec/prompting`.
- `voidai_api.get_llm_response`: performs the API call to VoidAI and returns text.
- `logging_helpers.notify_console`: lightweight notifier for console/log channel.

## 8. Limits and Defaults

- History length: 50 messages (`MAX_HISTORY_MESSAGES`).
- Message period bounds: 1..500 (`MIN_MESSAGE_PERIOD`, `MAX_MESSAGE_PERIOD`).
- Inactivity timeout bounds: 5..86_400 seconds (5 seconds to one day).
- Defaults come from `.env` (`COUNT_NEW_MSG`, `INACTIVE_TIME_SEC`).

These values are centralised in `src/handlers/conversation/constants.py`.
