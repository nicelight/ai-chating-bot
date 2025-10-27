# Project Structure Overview

This document describes how the `ai-chating-bot` repository is organised and which responsibilities each module carries after the conversation handler refactor.

```
ai-chating-bot/
├── README.md
├── requirements.txt
├── .env                # not committed; contains secrets
├── db.sqlite3          # local SQLite database
├── logs/
│   └── bot.log
├── spec/
│   ├── bot_logic_spec.md
│   ├── database_schema.md
│   ├── llm_api_spec.md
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
    │   └── conversation/
    │       ├── __init__.py
    │       ├── commands.py
    │       ├── messages.py
    │       ├── settings.py
    │       ├── constants.py
    │       └── utils.py
    ├── services/
    │   ├── __init__.py
    │   ├── prompt_builder.py
    │   └── voidai_api.py
    └── utils/
        ├── __init__.py
        └── logging_helpers.py
```

## Root Files

- `README.md` — quick start guide, feature overview, and command reference.
- `.env` — environment configuration (not in VCS). Defaults loaded by `src/config.py`.
- `requirements.txt` — Python dependencies (aiogram, aiosqlite, aiohttp, python-dotenv, etc.).
- `db.sqlite3` — local SQLite database used for persistence in development.
- `logs/` — runtime logs written by `main.py`.
- `spec/` — functional documentation and prompt definitions that describe desired behaviour.

## `src/` Packages

| Path | Responsibility |
|------|---------------|
| `src/main.py` | Application entrypoint: configures logging, initialises DB, registers routers, starts polling. |
| `src/config.py` | Loads environment variables used across the code base. |
| `src/database/database.py` | Contains `initialize_db()` that creates tables and applies lightweight migrations (including new conversation settings columns). |
| `src/handlers/common.py` | Simple public commands (`/start`, health checks, etc.). |
| `src/handlers/conversation/` | Conversation logic split by responsibility: |
| ├ `commands.py` | Admin and status commands (`/startconv`, `/stopconv`, `/role`, `/goal`, `/periodmsg`, `/stillsec`, `/statusconv`). |
| ├ `messages.py` | Group message/fsm processing, background tasks, direct reply handling. |
| ├ `settings.py` | DB helper functions (get/set per-group settings, counters, roles/goals). |
| ├ `constants.py` | Shared constants (limits, default values, admin status set, history length). |
| └ `utils.py` | Utility helpers (`is_user_admin`, `get_bot_display_name`). |
| `src/services/prompt_builder.py` | Builds prompt payloads using specs under `spec/prompting/`. |
| `src/services/voidai_api.py` | Communicates with the VoidAI API for model responses. |
| `src/utils/logging_helpers.py` | Shared helpers for logging to console and files. |

Routers are gathered in `src/handlers/__init__.py` and included from `src/main.py`.

## Data & Control Flow Summary

```
Telegram update
   │
aiogram Dispatcher
   │
   ├─ handlers/common.py  → utility responses
   └─ handlers/conversation/
          ├─ commands.py  → admin & status commands
          └─ messages.py  → FSM history, background tasks, LLM requests
                 │
                 ├─ services/prompt_builder.py
                 ├─ services/voidai_api.py → VoidAI API
                 ├─ handlers/conversation/settings.py → SQLite (AiConversationSettings, Groups)
                 └─ utils/logging_helpers.py
```

`MemoryStorage` is used as FSM storage in development; production deployments can swap it for Redis or any other aiogram-compatible backend without touching conversation handlers.
