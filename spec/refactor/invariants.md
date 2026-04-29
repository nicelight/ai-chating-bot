# Refactor Invariants

These rules are mandatory for all implementation refactor agents.

## Behaviour

- Do not change observable bot behaviour without a dedicated behaviour task and regression tests.
- Preserve current command responses unless the work package explicitly says otherwise.
- Preserve current Telegram command permissions:
  - `/help` is public;
  - `/statusconv` is public in group/supergroup chats;
  - mutating config commands require admin rights.
- Preserve `бригадир` as a word trigger.
- Preserve `__NO_REPLY__` handling for inactivity mode only.
- Preserve direct reply cap and redirection behaviour.

## Architecture

- Runtime refactor must move toward `layered monolith` + `vertical slices`.
- Domain and contract code must not import handlers.
- Slice domain code must not depend on aiogram types.
- Telegram handlers may depend on slices and contracts.
- Shared infrastructure is allowed.
- Shared business logic requires a stable reason and tests.

## Persistence

- Do not split or replace `AiConversationSettings` until mapper tests exist.
- Treat `AiConversationSettings` as a compatibility source during early refactor phases.
- Do not remove `Users` or `GroupMembers` in this refactor. They are out of L1.0 product scope but may exist as legacy implementation placeholders.

## Testing

- Every behaviour-preserving extraction must keep existing tests passing.
- Every new mapper must have contract validation tests.
- Every handler-flow refactor must have regression tests before moving orchestration.

