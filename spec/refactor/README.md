# Refactor Handoff

This directory is the implementation handoff layer for refactoring the codebase toward the canonical architecture in `spec/architecture.md`.

It does not replace L0-L1 product contracts. It tells independent agents how to change code safely.

## Read Order

1. `spec/README.md`
2. `spec/architecture.md`
3. `spec/l1-scope.md`
4. `spec/refactor/invariants.md`
5. `spec/refactor/migration-decisions.md`
6. `spec/refactor/refactor-roadmap.md`
7. `spec/refactor/code-map.md`
8. `spec/refactor/behavior-regression-matrix.md`
9. `spec/refactor/test-plan.md`
10. `spec/refactor/work-packages.md`

## Current Status

Already done:

- canonical L0-L1 spec-layer is stabilized;
- `src/contracts` exists with DTO dataclasses and runtime validation;
- `src/slices` skeleton exists;
- `src/infrastructure` skeleton exists;
- Telegram public group username parsing is shared;
- Telegram chunked sender is extracted to infrastructure;
- pure conversation history helpers are extracted to the conversation assistant application slice;
- regression tests exist for contract validation, conversation helpers, and Telegram message sending.

Not done:

- main message orchestration is still in `src/handlers/conversation/messages.py`;
- admin commands are still mostly in `src/handlers/conversation/commands.py`;
- current SQLite table `AiConversationSettings` is still the compatibility source;
- runtime does not systematically materialize `ConversationSession`, `GroupControlProfile`, or `SpamAssessment`;
- anti-spam is not a full runtime slice yet.

## Agent Rule

Independent agents must choose one work package from `work-packages.md`, respect its write-scope, and run the listed tests before returning.

