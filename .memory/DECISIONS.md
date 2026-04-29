---
id: decisions
updated: 2026-04-29
canonical_store: spec/adr
---

# ADR-lite

## Активные решения

| ID | Статус | Файл | Кратко |
| --- | --- | --- | --- |
| ADR-0001 | accepted | `spec/adr/ADR-0001.md` | Runtime target is a layered monolith organized around vertical slices. |
| SPEC-0001 | accepted | `spec/README.md` | Canonical spec layer lives under `spec/`; `spec/docs/` and `spec/contracts/` are reference/legacy when conflicting. |
| SPEC-0002 | accepted | `spec/l1-scope.md` | L1.0 core: `ConversationSession`, `GroupControlProfile`, `SpamAssessment`. |
| SPEC-0003 | accepted | `spec/l1-scope.md` | L1.1 expansion: `ParticipantReputation`, `SpamReview`, `SpamVoteSession`. |
| REP-0001 | accepted | `spec/policies/reputation-policy.md` | Reputation uses only reply thank-you messages, not reactions; self-thanks and farming are allowed in v1 except event idempotency. |
| REP-0002 | accepted | `spec/policies/reputation-normalization-policy.md` | Thank-you matching is deterministic dictionary matching after explicit normalization; no LLM interpretation in v1. |
| SPAM-0001 | accepted | `spec/policies/anti-spam-policy.md` | Anti-spam is active only with `/startconv`; admins, bots, and non-user authors are exempt from actions. |
| SPAM-0002 | accepted | `spec/policies/anti-spam-policy.md` | Karma `<= 0` users are classified on every text message; positive-karma users only on deterministic high-risk signals. |
| SPAM-0003 | accepted | `spec/policies/anti-spam-policy.md` | Probability thresholds: `<0.4` allow, `0.4..0.8` vote, `>0.8` auto-delete+permanent ban only for karma `<= 0`. |
| SPAM-0004 | accepted | `spec/policies/anti-spam-policy.md` | Voting uses inline keyboard; author cannot vote; spam decision deletes original and bans, not-spam decision deletes vote and sends apology. |
| SPAM-0005 | accepted | `spec/policies/model-output-policy.md` | Cheap classifier must return strict JSON with probability, confidence, category, and short reason; classifier failure never produces warning, vote, delete, or ban. |


## Процесс обновления

1. Создавай новые ADR в `spec/adr/ADR-XXXX.md` (Markdown с front matter).
2. Обновляй таблицу выше после изменения статусов.
3. Фиксируй связи в `.memory/INDEX.yaml` и `spec/VERSION.json`.
