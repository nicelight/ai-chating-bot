> Status banner: Current repository structure reference. Canonical artifacts win on conflict; read `spec/README.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/spec-graph.yaml`, and `spec/VERSION.json` first.

# Project Structure Overview

Reference notice: this document describes the current implementation and repository layout. It is not the canonical architecture. The canonical architecture is `spec/architecture.md`; canonical L1 scope is `spec/l1-scope.md`; canonical API, schemas, and errors live under `spec/api/`, `spec/schemas/`, and `spec/errors/`.

The repository is organised to separate configuration, handlers, services, and documentation. The tree below lists the notable paths:

```
ai-chating-bot/
|- README.md
|- requirements.txt
|- .env                  # local secrets; loaded via python-dotenv (ignored by git)
|- logs/
|  |- bot.log
|  |- final_prompt.md
|- spec/
|  |- README.md
|  |- VERSION.json
|  |- intent.md
|  |- architecture.md
|  |- l1-scope.md
|  |- l1-trace.md
|  |- spec-graph.yaml
|  |- adr/
|  |  |- ADR-0001.md
|  |- api/
|  |  |- telegram-interface.yaml
|  |- errors/
|  |  |- errors.yaml
|  |- schemas/
|  |  |- conversation-session-core.json
|  |  |- group-control-profile-core.json
|  |  |- spam-assessment-core.json
|  |- docs/
|  |- contracts/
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
|  |     |- history_registry.py
|  |     |- messages.py
|  |     |- settings.py
|  |     |- utils.py
|  |- prompts/
|  |  |- prompt_system_base.md
|  |  |- prompt_goal.md
|  |  |- prompt_answering.md
|  |  |- prompt_mode_inactivity.md
|  |  |- prompt_mode_name_trigger.md
|  |  |- prompt_mode_direct.md
|  |- services/
|  |  |- __init__.py
|  |  |- history_snapshot.py
|  |  |- prompt_builder.py
|  |  |- openai_api.py
|  |- utils/
|     |- file_utils.py
|     |- logging_helpers.py
|- run_tg_conversational_bot.bat
|- run_tg_conversational_bot.ps1
```

## Key Responsibilities

- `src/main.py` — Entrypoint: configures logging, initialises the database, registers routers, and starts polling.
- `src/config.py` — Loads environment variables (`BOT_TOKEN`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `DATABASE_PATH`, `COUNT_NEW_MSG`, `INACTIVE_TIME_SEC`).
- `src/database/database.py` — Creates tables and applies lightweight migrations for the conversation feature.
- `src/handlers/common.py` — Group administrator `/start` command.
- `src/handlers/conversation/` — Conversation feature split by concern:
  - `commands.py` — Admin and status commands.
  - `history_registry.py` — Tracks chat ids with in-memory history so shutdown snapshots know what to persist.
  - `messages.py` — Group message pipeline, history storage, background tasks, triggers.
  - `settings.py` — Database helpers (get/set settings, counters).
  - `constants.py` — Shared limits, defaults, admin role set.
  - `utils.py` — Admin detection and bot display name caching.
- `src/services/prompt_builder.py` — Assembles `PromptPayload` objects using prompt fragments stored in `src/prompts/`.
- `src/services/history_snapshot.py` — Saves and restores per-chat history snapshots under `logs/chats_history/for_startup/*.jsonl`.
- `src/services/openai_api.py` — Sends prompts to the OpenAI API and returns model responses.
- `src/utils/file_utils.py` — Small file maintenance helpers such as bounded log trimming.
- `src/utils/logging_helpers.py` — Provides `notify_console` for consistent stderr notifications.

## Supporting Artefacts

- `logs/` — Contains the runtime log and the prompt archive.
- `spec/` — Specification layer. Canonical artifacts are indexed in `spec/README.md`; `spec/docs/` and `spec/contracts/` are current implementation, operational, and legacy/reference material.
- `src/prompts/` — Prompt fragments consumed by the prompt builder at runtime: stable system rules, goal supplement, shared answer rules, and mode-specific instructions.
- `run_tg_conversational_bot.*` — Helper scripts for launching the bot on Windows.
