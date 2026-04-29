# Work Packages For Independent Agents

Each worker must pick exactly one package unless explicitly assigned otherwise.

## WP-01 - Add Direct Reply Handler Tests

Write-scope:

- `tests/**`

Do not touch:

- `src/**`
- `spec/**`

Acceptance:

- inactive chat ignored;
- direct reply calls LLM once;
- response is sent in reply thread;
- over-cap direct reply redirects and skips LLM.

## WP-02 - Add Command Handler Tests

Write-scope:

- `tests/**`

Do not touch:

- `src/**`
- `spec/**`

Acceptance:

- public `/help`;
- public `/statusconv`;
- admin-only mutation command rejection;
- valid and invalid `/periodmsg`, `/stillsec`, `/repliescap`;
- redirection group parsing remains covered.

## WP-03 - Add Current Settings To DTO Mappers

Write-scope:

- `src/slices/conversation_assistant/application/**`
- `src/slices/admin_control/application/**`
- `src/slices/anti_spam/application/**`
- `tests/**`

Do not touch:

- `src/database/database.py`
- `src/handlers/**`

Acceptance:

- mapper creates valid `ConversationSession`;
- mapper creates valid `GroupControlProfile`;
- mapper creates valid `SpamAssessment` for direct-reply cap decisions;
- no DB schema changes.

## WP-04 - Extract Admin Policy Helper

Write-scope:

- `src/slices/admin_control/**`
- `src/handlers/conversation/utils.py`
- `src/handlers/conversation/commands.py`
- `tests/**`

Acceptance:

- Telegram-specific `bot.get_chat_member` remains adapter-level;
- admin decision has a small testable boundary;
- mutating command permission behaviour remains unchanged.

## WP-05 - Extract Message Flow Use Cases

Precondition:

- WP-01 tests are merged and passing.

Write-scope:

- `src/slices/conversation_assistant/application/**`
- `src/handlers/conversation/messages.py`
- `tests/**`

Acceptance:

- handlers become thinner;
- use cases do not import aiogram domain types unless explicitly adapter-bound;
- all message-flow regression tests pass.

## WP-06 - Router Composition

Precondition:

- command and message handler tests exist.

Write-scope:

- `src/infrastructure/telegram/**`
- `src/main.py`
- `src/handlers/__init__.py`
- `tests/**`

Acceptance:

- router composition is centralized;
- `main.py` does not import concrete slice internals directly;
- startup/shutdown behaviour unchanged.

## WP-07 - DB Compatibility Mapper Tests

Write-scope:

- `tests/**`
- optional test helpers

Do not touch:

- production DB code

Acceptance:

- temporary SQLite test setup;
- migrations run;
- compatibility settings read/write validated;
- no persistent project DB files modified.

