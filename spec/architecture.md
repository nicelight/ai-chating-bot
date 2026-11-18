# Architecture

## 1. Purpose

The architecture exists to keep the MVP simple, predictable, and friendly to AI-first development while leaving room for the product to grow into moderation, anti-spam, and participant game mechanics.

The architecture should:

- deliver features as complete end-to-end capabilities, not as disconnected technical modules;
- keep local changes inside one capability safe for neighbouring capabilities;
- make behaviour traceable from product intent to contracts;
- avoid premature infrastructure and framework abstractions in the MVP;
- keep implementation choices subordinate to observable product contracts.

## 2. Canonical Model

The project uses a `layered monolith` organized around `vertical slices`.

This is the canonical model for future specs and implementation refactors unless superseded by a later ADR.

## 3. Primary Unit of Design

The primary unit of planning, specification, implementation, and review is a vertical slice.

Each vertical slice should:

- deliver one user-facing or operator-facing capability;
- have a clear owner and boundary;
- pass through all needed layers of the system;
- define at least one acceptance scenario;
- define a minimal verification path;
- be demonstrable without unrelated slices being complete;
- minimize cross-slice changes.

Expected slices for this product direction:

| Slice | Capability | Status |
| --- | --- | --- |
| `conversation_assistant` | AI assistant answers direct calls and speaks after useful inactivity windows. | current; L1.0 core |
| `admin_control` | Admins configure group behaviour and inspect status. | current; L1.0 core |
| `moderation` | Detect and act on rule-breaking messages. | current expansion; L1.4 profanity moderation |
| `anti_spam` | Detect spam-like behaviour using deterministic and AI-based signals. | current expansion; L1.0/L1.1 core |
| `participant_reputation` | Track group-local member state and karma from explicit participant gratitude, moderation, admin, and quiz signals. | current expansion; canonical state is GroupMemberState; ParticipantReputation is deprecated legacy state |
| `participant_game` | Model broader relationships, rewards, penalties, or statuses. | future |
| `observability` | Expose logs, diagnostics, decisions, and operator feedback loops. | supporting |

## 4. Layered Architecture

Inside a vertical slice, the following layers may exist:

- `presentation`: Telegram commands, message handlers, callbacks, and user-visible responses.
- `application`: orchestration of one use case, policy application, persistence coordination, and calls to external services.
- `domain`: business rules, state transitions, invariants, and decision models.
- `infrastructure`: database, filesystem, Telegram API adapters, LLM API adapters, logging, and deployment-specific integrations.

## 5. Dependency Rules

- Presentation may depend on application contracts for the same slice.
- Application may depend on domain contracts and infrastructure interfaces.
- Domain rules must not depend on Telegram, aiogram, SQLite, OpenAI, files, or environment variables.
- Infrastructure may implement interfaces needed by application code.
- Shared infrastructure is allowed when it reduces duplication without hiding business behaviour.
- Shared business logic is allowed only when it is stable and shared by at least two slices.
- A slice must not mutate another slice's domain state except through an explicit contract.

## 6. Specification Rules

- L0 intent is recorded in `spec/intent.md`.
- This architecture is recorded in `spec/architecture.md`.
- L1 core scope must be recorded in `spec/l1-scope.md` before new schemas are introduced.
- Core schemas belong in `spec/schemas/`.
- API contracts belong in `spec/api/`.
- Event contracts belong in `spec/events/` only when an event is part of the observable contract.
- Policies belong in `spec/policies/` when behaviour cannot be safely left as prompt text or implementation detail.
- Errors belong in `spec/errors/errors.yaml` and are referenced by API contracts.
- `spec/spec-graph.yaml` records dependencies between specification artifacts, not runtime execution flow.

## 7. MVP Boundaries

For the MVP and near-term refactor:

- keep one deployable bot process;
- keep SQLite as the default database;
- keep aiogram as the Telegram presentation adapter;
- keep native OpenAI chat completions as the primary LLM integration contract, with a native DeepSeek adapter for optional two-answer conversation mode;
- do not introduce queues, Redis, microservices, or a general plugin system as architecture requirements;
- prefer explicit vertical-slice contracts over generic framework abstractions.

## 8. Growth Principles

Moderation, anti-spam, and participant game mechanics should not be implemented as ad hoc additions to the conversation assistant.

They should become separate vertical slices with explicit:

- owned state;
- observable decisions;
- admin controls;
- failure behaviour;
- audit or diagnostic surface;
- abuse and false-positive considerations.
