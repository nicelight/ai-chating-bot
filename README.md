# ai-chating-bot

Telegram bot that helps to facilitate conversations inside group chats. The bot tracks messages, asks the VoidAI LLM for answers, and reacts only when group administrators allow it.

## Key Features

- Works only in group and supergroup chats.
- Administrators can start or stop the conversational mode and adjust the bot persona and goal (`/startconv`, `/stopconv`, `/role`, `/goal`).
- Per-group throttling without restarts:
  - `/periodmsg <n>` — answer once every _n_ messages (fallback to `COUNT_NEW_MSG` from `.env`).
  - `/stillsec <seconds>` — wait this long after the last message before answering on its own (fallback to `INACTIVE_TIME_SEC`).
- `/statusconv` is available to everyone in the group and shows the current activation flag, message period, and inactivity timeout.
- Direct replies to the bot trigger an immediate response, while the regular conversation flow runs in the background using a short inactivity timer.
- Chat history is kept in FSM state (last 50 messages) and flushed when the bot answers, so the prompt stays compact.

## Architecture Snapshot

```
Telegram updates
   │
   ▼
aiogram Dispatcher
   │
   ├─ src/handlers/common.py         – simple utility commands
   └─ src/handlers/conversation/     – commands, message flow, background tasks
          ├─ commands.py
          ├─ messages.py
          ├─ settings.py             – DB helpers for per-group config
          ├─ utils.py
          └─ constants.py
        │
        ├─ src/services/prompt_builder.py
        ├─ src/services/voidai_api.py
        ├─ src/database/database.py
        └─ src/utils/logging_helpers.py
```

## Getting Started

Requirements: Python 3.11+, Telegram bot token, VoidAI API key.

1. Clone the repository and create a virtual environment.
   ```bash
   python -m venv .venv
   .\.venv\Scripts\activate  # PowerShell on Windows
   # or: source .venv/bin/activate
   ```
2. Install dependencies.
   ```bash
   pip install -r requirements.txt
   ```
3. Create `.env` with the variables described below.
4. Initialize the database on the first launch (happens automatically on start).
5. Run the bot.
   ```bash
   python -m src.main
   ```

## Environment Variables

| Variable            | Description                                                        | Default            |
|---------------------|--------------------------------------------------------------------|--------------------|
| `BOT_TOKEN`         | Telegram bot token.                                                | _required_         |
| `VOIDAI_API_KEY`    | VoidAI API key.                                                     | _required_         |
| `VOIDAI_MODEL`      | Model name passed to VoidAI.                                        | `gpt-4o-mini`      |
| `DATABASE_PATH`     | SQLite database path.                                               | `db.sqlite3`       |
| `INACTIVE_TIME_SEC` | Default inactivity timeout for proactive replies (`/stillsec`).     | `30`               |
| `COUNT_NEW_MSG`     | Default message period before answering (`/periodmsg`).             | `5`                |

The defaults are used as fallbacks when a group has not yet overridden its settings through commands.

## Command Reference

| Command           | Scope                  | Description                                                                 |
|-------------------|------------------------|-----------------------------------------------------------------------------|
| `/startconv`      | group admins           | Enable conversation mode for the group.                                    |
| `/stopconv`       | group admins           | Disable conversation mode.                                                 |
| `/role <text>`    | group admins           | Set the persona that will be sent to the LLM.                              |
| `/goal <text>`    | group admins           | Set the conversation goal.                                                 |
| `/periodmsg <n>`  | group admins           | Set how many user messages should pass before the bot may respond.         |
| `/stillsec <sec>` | group admins           | Set inactivity timeout (seconds) before the bot responds on its own.       |
| `/statusconv`     | everyone in the group  | Show active flag, message period, and inactivity timeout for the group.    |

All other text messages are used to build the conversation history when conversation mode is active.

## Project Structure Highlights

```
src/
  config.py                 # loads .env values
  database/database.py      # schema creation and migrations
  handlers/
    __init__.py             # exposes common and conversation routers
    common.py               # basic commands (e.g. /start)
    conversation/
      __init__.py           # composed router
      commands.py           # admin & status commands
      messages.py           # message handling & background tasks
      settings.py           # DB helpers for groups
      constants.py          # shared constants and limits
      utils.py              # helper functions (admin check, bot name cache)
  services/
    prompt_builder.py       # builds prompt content for VoidAI
    voidai_api.py           # communicates with VoidAI API
  utils/logging_helpers.py  # shared logging helper
```

Specifications that drive prompt creation and functional behaviour live under `spec/`.

## Development Notes

- The database is initialized automatically on startup; when you add new columns, extend `initialize_db()` with migrations.
- Use `/periodmsg` and `/stillsec` to modify throttling without restarting or editing `.env`.
- History is stored in FSM (MemoryStorage). For production-scale deployments you may want to switch to Redis or another FSM backend supported by aiogram.
