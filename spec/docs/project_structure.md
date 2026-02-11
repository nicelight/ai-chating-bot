# Project Structure Overview

The repository is organised to separate configuration, handlers, services, and documentation. The tree below lists the notable paths:

```
ai-chating-bot/
|- README.md
|- requirements.txt
|- .env                  # local secrets; loaded via python-dotenv
|- logs/
|  |- bot.log
|  |- final_prompt.md
|- spec/
|  |- bot_logic_spec.md
|  |- database_schema.md
|  |- llm_api_spec.md
|  |- prompting/
|     |- prompt_goal.md
|     |- prompt_answering.md
|- src/
|  |- __init__.py
|  |- config.py
|  |- main.py
|  |- database/
|  |  |- __init__.py
|  |  |- database.py
|  |- handlers/
|  |  |- __init__.py
|  |  |- common.py
|  |  |- conversation/
|  |     |- __init__.py
|  |     |- commands.py
|  |     |- constants.py
|  |     |- messages.py
|  |     |- settings.py
|  |     |- utils.py
|  |- services/
|  |  |- __init__.py
|  |  |- history_snapshot.py
|  |  |- prompt_builder.py
|  |  |- voidai_api.py
|  |- utils/
|     |- __init__.py
|     |- logging_helpers.py
|- run_tg_conversational_bot.bat
|- run_tg_conversational_bot.ps1
```

## Key Responsibilities

- `src/main.py` — Entrypoint: configures logging, initialises the database, registers routers, and starts polling.
- `src/config.py` — Loads environment variables (`BOT_TOKEN`, `VOIDAI_API_KEY`, `VOIDAI_MODEL`, `DATABASE_PATH`, `COUNT_NEW_MSG`, `INACTIVE_TIME_SEC`).
- `src/database/database.py` — Creates tables and applies lightweight migrations for the conversation feature.
- `src/handlers/common.py` — Public `/start` command.
- `src/handlers/conversation/` — Conversation feature split by concern:
  - `commands.py` — Admin and status commands.
  - `messages.py` — Group message pipeline, history storage, background tasks, triggers.
  - `settings.py` — Database helpers (get/set settings, counters).
  - `constants.py` — Shared limits, defaults, admin role set.
  - `utils.py` — Admin detection and bot display name caching.
- `src/services/prompt_builder.py` — Assembles the final prompt using specs under `spec/prompting/`.
- `src/services/history_snapshot.py` — Handles saving and loading chat history to/from `chats_history_dump.json`.
- `src/services/voidai_api.py` — Sends prompts to the VoidAI API and returns model responses.
- `src/utils/logging_helpers.py` — Provides `notify_console` for consistent stderr notifications.

## Supporting Artefacts

- `logs/` — Contains the runtime log and the prompt archive.
- `spec/` — Living documentation: behaviour specification, database schema, LLM contract, prompt snippets.
- `run_tg_conversational_bot.*` — Helper scripts for launching the bot on Windows.
