---
id: tasks
updated: 2026-04-29
---

# Tasks (канбан)
> Политика: вместе с имплементационными пунктами обязательно веди задачи для размышлений и консультаций с тимлидом.  Формулируй их с префиксом `CONSULT` или `REFLECT`, следуя разделу «Практика CONSULT/REFLECT» в `agents.md`. 

> Формат Kanban с иерархией:  
> `[ ]` — не начато, `[~]` — в работе, `[x]` — выполнено.  
> Уровни: **EP → FEAT → US → T**.  
---
## 📘 Формат
**Уровни задач:**
- `EP` — Epic (цель, объединяет фичи)  
- `FEAT` — Feature (функциональная часть)  
- `US` — User Story (поведение пользователя)  
- `T` — Task (конкретное действие)


## TODO

- [ ] EP L1.1 — Реализация reputation + anti-spam по canonical spec layer
  [x] US L1.1.GOV — Governance & Discovery
    [x] T L1.1.GOV.1 — CONSULT — закрыть продуктовые решения по реакциям, thanks reply, karma scope, admins, ban, audit, voting.
    [x] T L1.1.GOV.2 — REFLECT — проверить новые спеки сабагентами и закрыть P1/P2 замечания.
  [ ] FEAT L1.1.1 — Runtime contracts and event validators
    [ ] T WP-11 — Implement `ParticipantReputation`, `SpamReview`, `SpamVoteSession` contracts and `spec/events/*.json` validators.
  [ ] FEAT L1.1.2 — Config and persistence
    [ ] T WP-12 — Add `VOIDAI_SPAM_MODEL` and policy thresholds/timeouts/retention config.
    [ ] T WP-13 — Add non-destructive SQLite migrations and repositories for reputation, spam reviews, vote sessions, and audit retention.
  [ ] FEAT L1.1.3 — Reputation slice
    [ ] T WP-14 — Implement deterministic thank-you normalization, idempotent reputation events, and global karma increment.
  [ ] FEAT L1.1.4 — Anti-spam decision and classifier
    [ ] T WP-15 — Implement pure anti-spam decision engine and public message builders.
    [ ] T WP-16 — Implement cheap spam classifier adapter with strict JSON parsing and failure behavior.
  [ ] FEAT L1.1.5 — Telegram integration
    [ ] T WP-17 — Implement Telegram moderation and inline voting adapters.
    [ ] T WP-18 — Implement spam vote session use cases.
    [ ] T WP-19 — Integrate reputation and anti-spam into Telegram message/callback handlers.
    [ ] T WP-20 — Add vote lifecycle and audit-retention jobs.
  [ ] FEAT L1.1.6 — Final integration
    [ ] T FINAL — Run full test suite and compile check after all work packages are merged.

## GOV Template (reference)
- [ ] EP XXX — Название эпика  
  [ ] US XXX.GOV — Governance & Discovery  
    [ ] T XXX.GOV.1 — CONSULT — ключевой вопрос к тимлиду  
    [ ] T XXX.GOV.2 — REFLECT — анализ рисков/альтернатив  
  [ ] FEAT XXX.Y — Функциональный блок (открывать после закрытия GOV)

