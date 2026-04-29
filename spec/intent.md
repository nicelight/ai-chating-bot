# Project Intent

## Summary

`ai-chating-bot` is a Telegram group assistant that helps communities keep useful discussions alive and safer. The current product capability is an AI conversation assistant: admins enable it per group, configure persona and goal, and the bot answers direct calls or speaks proactively after a quiet period.

The spec-layer now also covers a first safety and reputation expansion: global participant karma from reply-based thanks signals, cheap-model spam review for low-karma users, deterministic high-risk escalation for positive-karma users, and community voting for uncertain spam decisions.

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
- Use cheaper LLM classification for anti-spam decisions without forcing the conversation assistant onto the same model.
- Reward useful participants through simple global karma signals based on reply thank-you messages.
- Let the community resolve uncertain spam decisions through inline voting before severe actions are applied.
- Keep public anti-spam messages privacy-conscious by naming the author and probability without quoting the original message.
- Avoid premature infrastructure complexity in the MVP.

## Non-goals

- No microservices split in the MVP.
- No Redis, broker queues, distributed workflows, or separate worker fleet as a default architectural requirement.
- No implementation-code refactor is part of this spec-layer iteration.
- No direct-message product surface unless it is explicitly promoted into scope later.
- No voice, image, payment, or external knowledge-base product contract in the initial L1 core.
- No generic shared business engine unless at least two vertical slices need the same rule and its contract is stable.
- No Telegram reaction-based reputation in the first reputation expansion.
- No Telegram command surface for anti-spam settings in the first anti-spam expansion; settings are configuration/environment driven.
- No rating anti-farming limits beyond idempotency of one processed thank-you reply event.

## Constraints

- Runtime remains a Python Telegram bot unless a later architecture decision supersedes this.
- Current framework constraints are Python 3.10+, aiogram 3.x, SQLite, AsyncIO, and VoidAI-compatible chat completions.
- Configuration commands that mutate group behaviour remain admin-gated.
- Group-specific settings and history continuity must survive bot restarts.
- MVP architecture should remain a layered monolith organized around vertical slices.
- Shared infrastructure is allowed; shared business logic is an exception that requires an explicit reason.
- Specifications in `spec/` are the source of truth for intent and contracts; implementation details must not be encoded as architecture requirements unless they define an observable contract.
- Anti-spam and reputation are active only in groups where conversation mode is enabled through `/startconv`.
- Anti-spam public notices must not quote the text of the reviewed message.
- Spam audit records store reviewed message text for 90 days and must be treated as sensitive data.

## Assumptions

- Telegram group chat remains the primary product environment.
- A vertical slice can include presentation, application, domain, and infrastructure concerns, but its business rules should remain local where possible.
- Future moderation and anti-spam features will need explicit policies and decision outcomes, not only free-form LLM prompts.
- Future game mechanics will need stable participant-facing state, such as reputation, relation, score, or status, but the exact domain model is not fixed yet.
- Admins are the primary operators for configuration, safety controls, and status inspection.
- Participant karma is global by `telegram_user_id`, not group-local.
- Telegram admins and bots are excluded from anti-spam checks.
- Permanent Telegram `banChatMember` is the intended severe action for confirmed spam.

## Risks

- Current documentation mixes implemented behaviour, deployment runbooks, and future architecture drafts; without a canonical spec model this will become harder to maintain.
- Prompt text currently carries product policy. Some rules may need to become explicit policies before moderation and anti-spam features are added.
- SQLite and in-memory FSM storage are adequate for the current MVP, but future multi-process deployment could require a deliberate persistence decision.
- Anti-spam and moderation may create user trust and false-positive risks if decision reasons and admin override paths are not specified early.
- Game mechanics can distort group behaviour if incentives, abuse prevention, and reset/appeal rules are not specified.
- Global karma can be farmed because the first version intentionally allows repeated thank-you events.
- Storing audit text increases privacy and operational risk; retention and access discipline are required.
- Auto-ban for low-karma users can create false-positive harm if model output is malformed or Telegram permissions are missing.

## Open Questions (P0)

| ID | Status | Question | Why it blocks progress |
| --- | --- | --- | --- |
| L0-Q1 | resolved | Which 2-3 vertical slices should be treated as the L1 core for the next spec iteration? Answer: `conversation_assistant`, `admin_control`, `anti_spam`. | L1 core schemas and contracts must be limited. Choosing too many slices now will make the spec-layer broad and unstable. |
| L0-Q2 | resolved | Should the first reputation expansion use Telegram reactions or only reply-based thanks? Answer: only reply-based thanks. | The rating event source determines Telegram update requirements and idempotency keys. |
| L0-Q3 | resolved | Should anti-spam inspect every message or only selected users? Answer: inspect every message from non-admin, non-bot users with global karma `<= 0`; inspect positive-karma users only when deterministic high-risk signals fire. | This controls cost, latency, and false-positive exposure. |
| L0-Q4 | resolved | Should spam voting be required for uncertain decisions and what happens on confirmed spam? Answer: uncertain decisions use inline voting; confirmed spam deletes the message and permanently bans the author. | This defines the observable safety workflow and Telegram permission requirements. |

## L1.0 Scope Decision

The first L1 iteration focuses on these vertical slices:

- `conversation_assistant`;
- `admin_control`;
- `anti_spam`.

`moderation` and `participant_game` remain expected future slices, but they are not part of the first core contract set.

## L1.1 Expansion Decision

The next specification expansion adds:

- `participant_reputation` as a narrow reputation slice for global karma;
- expanded `anti_spam` for cheap-model spam review, audit, and inline voting.

These capabilities remain gated by conversation mode in the group. They do not introduce new Telegram admin commands in v1; anti-spam thresholds and model selection are configuration/environment driven.
