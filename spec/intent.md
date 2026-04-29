# Project Intent

## Summary

`ai-chating-bot` is a Telegram group assistant that helps communities keep useful discussions alive. The current product capability is an AI conversation assistant: admins enable it per group, configure persona and goal, and the bot answers direct calls or speaks proactively after a quiet period.

The spec-layer must now support growth beyond the conversation assistant. The expected product direction includes message moderation, AI-based anti-spam, and game-like relationship/reputation mechanics for group participants.

## Goals

- Keep the MVP understandable and safe to change while the project grows.
- Treat a complete user or operator capability as the primary unit of planning and delivery.
- Preserve clear boundaries between capabilities so changes in one vertical slice do not leak into unrelated slices.
- Keep current Telegram group assistant behaviour explicitly specified and traceable.
- Prepare the specification model for future slices:
  - conversation assistant;
  - moderation;
  - AI anti-spam;
  - participant relationship and game mechanics;
  - admin configuration and observability.
- Avoid premature infrastructure complexity in the MVP.

## Non-goals

- No microservices split in the MVP.
- No Redis, broker queues, distributed workflows, or separate worker fleet as a default architectural requirement.
- No implementation-code refactor is part of this spec-layer iteration.
- No direct-message product surface unless it is explicitly promoted into scope later.
- No voice, image, payment, or external knowledge-base product contract in the initial L1 core.
- No generic shared business engine unless at least two vertical slices need the same rule and its contract is stable.

## Constraints

- Runtime remains a Python Telegram bot unless a later architecture decision supersedes this.
- Current framework constraints are Python 3.10+, aiogram 3.x, SQLite, AsyncIO, and VoidAI-compatible chat completions.
- Configuration commands that mutate group behaviour remain admin-gated.
- Group-specific settings and history continuity must survive bot restarts.
- MVP architecture should remain a layered monolith organized around vertical slices.
- Shared infrastructure is allowed; shared business logic is an exception that requires an explicit reason.
- Specifications in `spec/` are the source of truth for intent and contracts; implementation details must not be encoded as architecture requirements unless they define an observable contract.

## Assumptions

- Telegram group chat remains the primary product environment.
- A vertical slice can include presentation, application, domain, and infrastructure concerns, but its business rules should remain local where possible.
- Future moderation and anti-spam features will need explicit policies and decision outcomes, not only free-form LLM prompts.
- Future game mechanics will need stable participant-facing state, such as reputation, relation, score, or status, but the exact domain model is not fixed yet.
- Admins are the primary operators for configuration, safety controls, and status inspection.

## Risks

- Current documentation mixes implemented behaviour, deployment runbooks, and future architecture drafts; without a canonical spec model this will become harder to maintain.
- Prompt text currently carries product policy. Some rules may need to become explicit policies before moderation and anti-spam features are added.
- SQLite and in-memory FSM storage are adequate for the current MVP, but future multi-process deployment could require a deliberate persistence decision.
- Anti-spam and moderation may create user trust and false-positive risks if decision reasons and admin override paths are not specified early.
- Game mechanics can distort group behaviour if incentives, abuse prevention, and reset/appeal rules are not specified.

## Open Questions (P0)

| ID | Status | Question | Why it blocks progress |
| --- | --- | --- | --- |
| L0-Q1 | resolved | Which 2-3 vertical slices should be treated as the L1 core for the next spec iteration? Answer: `conversation_assistant`, `admin_control`, `anti_spam`. | L1 core schemas and contracts must be limited. Choosing too many slices now will make the spec-layer broad and unstable. |

## L1.0 Scope Decision

The first L1 iteration focuses on these vertical slices:

- `conversation_assistant`;
- `admin_control`;
- `anti_spam`.

`moderation` and `participant_game` remain expected future slices, but they are not part of the first core contract set.
