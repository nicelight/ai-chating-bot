# Refactor Roadmap

The refactor must proceed in small behaviour-preserving phases.

## Phase 0 - Baseline And Guardrails

Status: mostly done.

Required:

- canonical specs stabilized;
- regression tests for pure helpers;
- contract DTOs with runtime validation;
- no P0/P1 spec blockers.

Exit criteria:

- `python -m unittest tests.test_contract_validation tests.test_conversation_helpers tests.test_telegram_message_sender` passes;
- `python -m compileall -q src tests` passes.

## Phase 1 - Mechanical Extraction

Goal: move pure or infrastructure logic behind new boundaries without changing runtime behaviour.

Allowed work:

- move pure helper logic from handlers to slice application modules;
- move Telegram-specific helper logic to `src/infrastructure/telegram`;
- keep compatibility wrappers in old modules if existing tests import private helpers;
- do not move aiogram handler orchestration yet.

Already done:

- Telegram chunked sender extracted;
- pure history helpers extracted;
- Telegram username parsing shared.

Remaining candidates:

- extract author/group name helpers only after tests exist;
- extract prompt/LLM imports through wrappers;
- introduce mapping helpers from current settings rows to DTOs.

## Phase 2 - Mapper Layer

Goal: materialize canonical contracts from current compatibility sources.

Required mappers:

- `AiConversationSettings` + FSM history -> `ConversationSession`;
- `Groups` + `AiConversationSettings` -> `GroupControlProfile`;
- direct-reply cap decision -> `SpamAssessment`.

Rules:

- do not change DB schema;
- mappers must validate DTOs;
- add tests before using mappers in handlers.

## Phase 3 - Handler-Level Regression Tests

Goal: protect message and command flows before orchestration moves.

Required coverage:

- inactive group message ignored;
- direct reply calls LLM once;
- direct reply over cap redirects and does not call LLM;
- name trigger builds name-trigger prompt;
- inactivity no-reply clears only processed pending entries;
- `/statusconv` is public;
- mutating commands reject non-admin users.

## Phase 4 - Slice Orchestration

Goal: move application orchestration out of `src/handlers/conversation/messages.py` and `commands.py`.

Rules:

- handlers remain Telegram presentation adapters;
- use-case functions live under `src/slices/*/application`;
- domain decisions do not import aiogram;
- infrastructure adapters wrap Telegram, SQLite, LLM, and filesystem.

## Phase 5 - Router Composition

Goal: make `main.py` register a composed Telegram adapter router rather than concrete conversation internals.

Target:

- `src/infrastructure/telegram/routes.py` composes routers from slices;
- `main.py` knows adapter composition, not slice internals.

## Phase 6 - Persistence Migration

Goal: split old compatibility storage only after mapper and handler tests are stable.

Not allowed before Phase 6:

- removing `AiConversationSettings`;
- renaming tables;
- changing SQLite path;
- migrating historical data without rollback notes.

