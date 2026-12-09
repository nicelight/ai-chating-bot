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
| `spec/schemas/group-member-state-core.json` | Canonical schema for group-local member state and karma. |
| `spec/schemas/participant-reputation-core.json` | Deprecated legacy schema for historical global participant reputation. |
| `spec/schemas/spam-review-core.json` | Core schema for cheap-model spam review and audit. |
| `spec/schemas/spam-vote-session-core.json` | Core schema for community spam voting. |
| `spec/api/telegram-interface.yaml` | Public Telegram commands/messages interaction contract. |
| `spec/errors/errors.yaml` | Shared error dictionary used by API contracts. |
| `spec/policies/reputation-policy.md` | Stable rules for reply-based and reaction-based karma. |
| `spec/policies/reputation-normalization-policy.md` | Stable normalization and dictionary matching rules for reply thank-you text. |
| `spec/policies/anti-spam-policy.md` | Stable rules for spam thresholds, voting, actions, and audit retention. |
| `spec/policies/moderation-policy.md` | Stable rules for profanity moderation, 24-hour mute, rules link warnings, and karma penalty. |
| `spec/policies/debate-summary-policy.md` | Eligibility, scoring, private explanations and claimable conversation rewards. |
| `spec/policies/daily-quiz-policy.md` | Stable rules for the daily quiz, knowledge crumbs, and quiz-based karma. |
| `spec/policies/source-work-policy.md` | Natural-language Codex tasks, permissions, and local releases. |
| `spec/policies/multi-agent-policy.md` | Admin-controlled OpenAI/DeepSeek two-answer mode and informational voting. |
| `spec/policies/llm-provider-policy.md` | Native OpenAI connection, model selection, failures, and legacy audit compatibility. |
| `spec/policies/model-output-policy.md` | Required strict JSON output contract for the cheap anti-spam classifier. |
| `spec/policies/conversation-assistant-policy.md` | Stable conversation assistant rules, including text-only media visibility. |
| `spec/policies/client-access-policy.md` | Stable owner allowlist and client group authorization rules. |
| `spec/policies/observability-policy.md` | Stable terminal logging rules for normal and debug runtime operation. |
| `spec/policies/runtime-resilience-policy.md` | Stable runtime retry rules for transient Telegram connectivity failures. |

## L1 Events

| Artifact | Purpose |
| --- | --- |
| `spec/events/reputation-event.json` | Audit event schema for processed reply thank-you, reaction reputation, and manual karma adjustment signals. |
| `spec/events/spam-review-event.json` | Audit event schema for spam review completion, skip, or classifier failure. |
| `spec/events/spam-vote-event.json` | Audit event schema for spam vote start, vote changes, rejections, resolutions, and expiration. |
| `spec/events/spam-action-event.json` | Audit event schema for Telegram-visible anti-spam actions and failures. |
| `spec/events/moderation-action-event.json` | Audit event schema for Telegram-visible moderation actions and failures. |

## Supporting References

The files under `spec/docs/` and `spec/contracts/` are retained as historical, operational, and implementation references. They are not canonical L1 API, schema, error, or architecture artifacts.

Conflict rule: when any `spec/docs/` or `spec/contracts/` file conflicts with `spec/intent.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/l1-trace.md`, `spec/schemas/`, `spec/api/`, `spec/errors/`, or `spec/spec-graph.yaml`, the canonical artifact wins.

Production operations runbook:

- [`../RUNBOOK.md`](../RUNBOOK.md) - primary Docker production handoff: first deploy, verification, subsequent production updates, backup, rollback, and debugging.
- [`spec/docs/runbook_deploy_first_start.md`](docs/runbook_deploy_first_start.md) - spec-layer operational reference for first Docker start.
- [`spec/docs/runbook_update_and_debug.md`](docs/runbook_update_and_debug.md) - spec-layer operational reference for production updates and debugging.

Current reference roles:

| Path | Role |
| --- | --- |
| `spec/docs/bot_logic_spec.md` | Detailed runtime behaviour reference for the current conversation assistant. |
| `spec/docs/database_schema.md` | Current SQLite implementation reference. |
| `spec/docs/llm_api_spec.md` | Historical VoidAI integration reference; superseded by `spec/policies/llm-provider-policy.md`. |
| `spec/docs/project_structure.md` | Current repository structure reference. |
| `spec/docs/runbook_*.md` | Operational Docker deployment, production update, rollback, and debugging runbooks. |
| `spec/docs/analysis_tools_and_agents.md` | Future architecture analysis, non-canonical. |
| `spec/docs/planned_features_analysis.md` | Future feature analysis, non-canonical. |
| `spec/contracts/bot_commands.md` | Legacy command reference; superseded by `spec/api/telegram-interface.yaml` for canonical Telegram API. |
| `spec/contracts/voidai_api.md` | Historical VoidAI provider reference; not the active integration. |
| `spec/contracts/VERSION.json` | Legacy contract metadata; superseded by `spec/VERSION.json`. |
