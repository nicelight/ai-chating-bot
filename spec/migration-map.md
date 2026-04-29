# Spec Migration Map

This file records how the previous `spec/` documents relate to the canonical spec-layer.

Rule of interpretation: `spec/contracts/` and `spec/docs/` are legacy/reference material unless explicitly listed in the canonical set below. When they conflict with canonical artifacts, the canonical artifact wins.

## Canonical Set

| Path | Status |
| --- | --- |
| `spec/README.md` | canonical index |
| `spec/VERSION.json` | canonical version metadata |
| `spec/intent.md` | canonical L0 |
| `spec/architecture.md` | canonical architecture |
| `spec/l1-scope.md` | canonical L1.0 scope |
| `spec/l1-trace.md` | canonical traceability |
| `spec/spec-graph.yaml` | canonical spec dependency graph |
| `spec/schemas/*.json` | canonical L1 core schemas |
| `spec/api/telegram-interface.yaml` | canonical Telegram interaction API |
| `spec/errors/errors.yaml` | canonical errors dictionary |
| `spec/refactor/*.md` | implementation refactor handoff and migration guidance |

## Legacy And Reference Artifacts

These files may describe historical contracts, current implementation details, or operational procedures. They must not be used to override canonical L1 API, schemas, errors, architecture, scope, or traceability.

| Path | New role | Action |
| --- | --- | --- |
| `spec/contracts/bot_commands.md` | legacy command reference | Superseded by `spec/api/telegram-interface.yaml`; keep as historical reference until code refactor validates the new contract. |
| `spec/contracts/voidai_api.md` | upstream provider reference | Keep as integration reference; not part of canonical public L1 product API. |
| `spec/contracts/VERSION.json` | legacy contract version metadata | Superseded by `spec/VERSION.json`; keep for compatibility with existing references. |
| `spec/docs/bot_logic_spec.md` | current runtime reference | Keep; useful for validating code refactor against existing behaviour. |
| `spec/docs/database_schema.md` | current SQLite reference | Keep; implementation reference, not canonical domain model. |
| `spec/docs/llm_api_spec.md` | current VoidAI reference | Keep; integration reference, not public product API. |
| `spec/docs/project_structure.md` | current structure reference | Keep until code refactor updates the repository layout. |
| `spec/docs/runbook_deploy_first_start.md` | operational runbook | Keep. |
| `spec/docs/runbook_update_and_debug.md` | operational runbook | Keep. |
| `spec/docs/analysis_tools_and_agents.md` | future analysis | Keep as non-canonical analysis. |
| `spec/docs/planned_features_analysis.md` | future analysis | Keep as non-canonical analysis. |
| `spec/adr/ADR-0001.md` | accepted architecture decision | Replaced template with actual ADR for layered monolith + vertical slices. |

## Conflict Resolution Rules

- If old documents conflict with `spec/intent.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/schemas/`, `spec/api/`, or `spec/errors/`, the canonical artifact wins.
- `spec/api/telegram-interface.yaml` is the canonical Telegram commands/messages contract; `spec/contracts/bot_commands.md` is historical/reference only.
- VoidAI documents describe an upstream provider integration. They do not define the public product API.
- Runtime references may describe current implementation details that are not yet aligned with the target architecture. For `GroupControlProfile`, L1.0 deliberately preserves current-compatible control semantics: `/repliescap` uses the `2..20` range, and `redirection_group` uses the public Telegram group username form such as `@groupname`.
- Future-analysis documents are informative only and must not create implementation obligations without a canonical L0/L1 update.
