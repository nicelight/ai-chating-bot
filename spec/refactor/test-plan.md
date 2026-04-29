# Test Plan For Refactor

## Existing Tests

Current focused tests:

- `tests/test_contract_validation.py`;
- `tests/test_conversation_helpers.py`;
- `tests/test_telegram_message_sender.py`.

Run:

```powershell
python -m unittest tests.test_contract_validation tests.test_conversation_helpers tests.test_telegram_message_sender
```

## Before Moving More From `messages.py`

Add handler-level tests with fake bot, fake state, and fake LLM for:

- inactive chat ignored;
- direct reply calls LLM once;
- direct reply response uses `reply_to_message_id`;
- direct reply over cap redirects and skips LLM;
- name trigger appends trigger message to history and sends response;
- inactivity `__NO_REPLY__` clears only processed pending entries;
- new activity during LLM request aborts send.

## Before Splitting `commands.py`

Add command-level tests for:

- `_parse_redirection_group`;
- group-only gate;
- admin-only gate for mutating commands;
- public `/statusconv`;
- public `/help`;
- validation ranges for `/periodmsg`, `/stillsec`, `/repliescap`;
- `/redirgroup` permission and access failures.

## Before Introducing DTO Mappers

Add mapper tests:

- current DB settings -> `ConversationSession`;
- current DB settings -> `GroupControlProfile`;
- direct reply cap decision -> `SpamAssessment`;
- invalid legacy data fails clearly or is normalized before DTO creation.

## Before DB Migration

Add integration tests with temporary SQLite database:

- `initialize_db` migrations;
- current `AiConversationSettings` compatibility reads;
- compatibility write path still works;
- migration can run twice safely.

## Before Router Composition Refactor

Add smoke tests:

- all routers are registered;
- `/start` still works;
- conversation/admin/anti-spam routers can be imported without side effects;
- `main.py` only composes adapters and startup/shutdown concerns.

