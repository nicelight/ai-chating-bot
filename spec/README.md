# Spec Layer Index

This directory is the canonical specification layer for `ai-chating-bot`.

## Canonical Artifacts

Read these first:

| Artifact | Purpose |
| --- | --- |
| `spec/intent.md` | L0 product intent, goals, non-goals, constraints, assumptions, risks. |
| `spec/architecture.md` | Canonical architecture: layered monolith organized around vertical slices. |
| `spec/l1-scope.md` | L1.0 vertical slices, core entities, API surface, policy decisions. |
| `spec/l1-trace.md` | Traceability from L0 goals to L1 schemas. |
| `spec/spec-graph.yaml` | Dependency graph between spec artifacts. |
| `spec/VERSION.json` | Version metadata for the canonical spec-layer. |

## L1 Contracts

| Artifact | Purpose |
| --- | --- |
| `spec/schemas/conversation-session-core.json` | Core schema for the conversation assistant slice. |
| `spec/schemas/group-control-profile-core.json` | Core schema for admin-owned group control. |
| `spec/schemas/spam-assessment-core.json` | Core schema for anti-spam assessment results. |
| `spec/api/telegram-interface.yaml` | Public Telegram commands/messages interaction contract. |
| `spec/errors/errors.yaml` | Shared error dictionary used by API contracts. |

## Refactor Handoff

| Artifact | Purpose |
| --- | --- |
| `spec/refactor/README.md` | Entry point for implementation refactor agents. |
| `spec/refactor/refactor-roadmap.md` | Phased path from current runtime to slice-oriented runtime. |
| `spec/refactor/code-map.md` | Current code to target slice/layer map. |
| `spec/refactor/behavior-regression-matrix.md` | Behaviour that must not break during refactor. |
| `spec/refactor/test-plan.md` | Tests required before each refactor phase. |
| `spec/refactor/work-packages.md` | Ready-to-assign tasks for independent agents. |
| `spec/refactor/invariants.md` | Hard rules for all refactor agents. |
| `spec/refactor/migration-decisions.md` | Fixed compatibility decisions for the current migration. |

## Supporting References

The files under `spec/docs/` and `spec/contracts/` are retained as historical, operational, and implementation references. They are not canonical L1 API, schema, error, or architecture artifacts.

Conflict rule: when any `spec/docs/` or `spec/contracts/` file conflicts with `spec/intent.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/l1-trace.md`, `spec/schemas/`, `spec/api/`, `spec/errors/`, or `spec/spec-graph.yaml`, the canonical artifact wins.

Current reference roles:

| Path | Role |
| --- | --- |
| `spec/docs/bot_logic_spec.md` | Detailed runtime behaviour reference for the current conversation assistant. |
| `spec/docs/database_schema.md` | Current SQLite implementation reference. |
| `spec/docs/llm_api_spec.md` | Current VoidAI integration reference. |
| `spec/docs/project_structure.md` | Current repository structure reference. |
| `spec/docs/runbook_*.md` | Operational Docker deployment and debugging runbooks. |
| `spec/docs/analysis_tools_and_agents.md` | Future architecture analysis, non-canonical. |
| `spec/docs/planned_features_analysis.md` | Future feature analysis, non-canonical. |
| `spec/contracts/bot_commands.md` | Legacy command reference; superseded by `spec/api/telegram-interface.yaml` for canonical Telegram API. |
| `spec/contracts/voidai_api.md` | Upstream provider reference; not canonical public product API. |
| `spec/contracts/VERSION.json` | Legacy contract metadata; superseded by `spec/VERSION.json`. |

## Refactor Rule

Implementation refactors should follow the vertical slices named in `spec/l1-scope.md`:

- `conversation_assistant`;
- `admin_control`;
- `anti_spam`.

Shared infrastructure is allowed. Shared business logic should be introduced only when the same stable rule is needed by at least two slices.
