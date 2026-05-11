# AGENTS.md

## Roles

This project is developed AI-first with one top-level orchestrator and delegated
subagents.

Every agent task should start with one role header:

```text
ROLE: ORCHESTRATOR
```

```text
ROLE: SUBAGENT
TYPE: explorer | spec-writer | implementer | tester | reviewer
```

If no role is supplied, act as `ORCHESTRATOR`.

`ORCHESTRATOR` is the only role that may make final decisions about product
behavior, architecture, safety rules, public contracts, scope, and acceptance.

`SUBAGENT` owns only the bounded task in its prompt. It must not make product,
architecture, safety, public-contract, or scope decisions. When such a decision
is needed, it reports options, risks, and a recommendation to the orchestrator.

`SUBAGENT` must not spawn more agents unless explicitly instructed.

## Orchestrator Invariants

- Delegate work that does not require orchestrator-level judgment.
- Wait for required subagent results before making dependent decisions.
- Keep the human in the loop for product, architecture, safety, contract, and
  scope changes.
- Treat subagent output as input to judgment, not as automatic truth.

## Spec Before Code

The `spec/` layer is the project source of truth.

Every non-trivial change starts by identifying the affected spec artifacts. If
the requested behavior is missing from `spec/` or conflicts with it, update or
draft the relevant spec first and get human confirmation when the change affects
product behavior, architecture, safety, or public contracts. Implement only
after the relevant spec is clear.

Canonical entry points:

- `spec/README.md` - canonical spec index.
- `spec/intent.md` - L0 product intent.
- `spec/architecture.md` - architecture model.
- `spec/l1-scope.md` - vertical slices and L1 scope.
- `spec/l1-trace.md` - L0 to L1 traceability.
- `spec/spec-graph.yaml` - spec dependency graph.
- `spec/VERSION.json` - spec-layer version metadata.

Canonical artifact families:

- `spec/schemas/*.json`
- `spec/api/*.yaml`
- `spec/errors/*.yaml`
- `spec/policies/*.md`
- `spec/events/*.json`
- `spec/adr/*.md`

`spec/docs/` and `spec/contracts/` are historical or operational references.
When they conflict with canonical artifacts, canonical artifacts win.

## Memory Bank

`.memory/` is a working memory bank, not the source of truth. If `.memory/`
conflicts with `spec/`, trust `spec/` and update `.memory/` only after the
canonical spec is corrected.

Memory entry point: `.memory/INDEX.yaml`.

## Subagent Task Template

```text
ROLE: SUBAGENT
TYPE: <explorer|spec-writer|implementer|tester|reviewer>

Task:
<bounded task>

Scope:
<owned files, directories, modules, or spec artifacts>

Rules:
- Follow this project's AGENTS.md.
- Stay inside scope; report blockers instead of expanding scope silently.
- Do not make product/spec/architecture/safety decisions.

Return:
- Result
- Files inspected
- Files changed
- Checks run
- Blockers/risks
- Recommendation
```

## Project Shape

Runtime target:

- Python 3.10+;
- aiogram 3.x;
- SQLite through `aiosqlite`;
- VoidAI-compatible chat completions;
- layered monolith organized around vertical slices under `src/slices/`.

Primary slices:

- `conversation_assistant`;
- `admin_control`;
- `anti_spam`;
- `participant_reputation`.

Common verification commands:

- `python -m compileall -q src tests`
- `python -m unittest discover -s tests`
- `pytest`

When specs change, also validate JSON/YAML syntax and ensure
`spec/spec-graph.yaml` references existing artifacts.
