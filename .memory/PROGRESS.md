---
id: progress
updated: 2026-04-29
---

# Progress (changelog — одна строка на событие)

- 2026-04-29: Refactor plan docs from previous `spec/refactor` generation were removed after the spec-layer refactor was completed.
- 2026-04-29: Committed `ec47525 Align codebase with spec layer refactor`.
- 2026-04-29: Stopped tracking local SQLite database files; committed `a4899c8 Stop tracking local SQLite databases`.
- 2026-04-29: Stabilized L1.1 spec for global reputation, cheap-model spam review, inline spam voting, permanent ban/delete actions, and 90-day audit retention.
- 2026-04-29: Added canonical L1.1 event schemas under `spec/events/*.json`.
- 2026-04-29: Added `model-output-policy.md` and `reputation-normalization-policy.md`, integrated them into README, spec graph, trace, migration map, API, schemas, and work packages.
- 2026-04-29: Ran independent subagent review of new events/policies; no P0 issues, P1/P2 findings were resolved in spec.
- 2026-04-29: Validation passed for JSON specs, YAML specs, API error-code references, and spec-graph paths/edge pairs.
