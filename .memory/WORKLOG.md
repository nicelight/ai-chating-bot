---
id: worklog
updated: 2026-04-29
---

## 2026-04-29: Spec layer L1.1 events/policies finalized

### Цели
1. Зафиксировать canonical event contracts for reputation, spam review, spam voting, and Telegram anti-spam actions.
2. Зафиксировать policy contracts for cheap-model output and deterministic reputation text normalization.
3. Подготовить независимых implementation agents к refactor work packages без неоднозначностей в spec.

### Что сделано
1. **Events**:
    * Добавлены `spec/events/reputation-event.json`, `spam-review-event.json`, `spam-vote-event.json`, `spam-action-event.json`.
    * Добавлены conditional constraints для idempotency/failure semantics.
    * Разведены review outcome и Telegram action outcome: delete/ban/warning результаты фиксируются через `SpamActionEvent`.

2. **Policies**:
    * Добавлен `spec/policies/model-output-policy.md`: strict JSON output for cheap spam classifier, required fields, failure handling, no public action on classifier failure.
    * Добавлен `spec/policies/reputation-normalization-policy.md`: deterministic text normalization, exact dictionary matching, no LLM interpretation in v1.

3. **Spec integration**:
    * Обновлены `spec/README.md`, `spec/VERSION.json`, `spec/l1-scope.md`, `spec/l1-trace.md`, `spec/migration-map.md`, `spec/spec-graph.yaml`.
    * Обновлены L1.1 handoff/work packages; WP-11 теперь включает event contract validation.
    * `SpamReview` schema теперь явно поддерживает `classifier_failed` audit path without public warning/vote/ban.

4. **Review and validation**:
    * Запущен сабагент на независимую проверку new events/policies.
    * P0 проблем не найдено; P1/P2/P3 замечания закрыты изменениями spec.
    * Проверены JSON/YAML parse, API error-code references, spec-graph paths and allowed edge pairs.

### Итог
Spec layer готов к следующему этапу: по `spec/refactor/l1-1-work-packages.md` можно раздавать независимые implementation tasks агентам.

## 2025-12-26: Синхронизация спецификаций и создание документации

### Цели
1.  Устранить рассинхрон между кодом и файлами спецификаций (Prompts).
2.  Создать отсутствующую продуктовую документацию (BRIEF, PRD, Contracts).

### Что сделано
1.  **Refactoring**:
    *   Перенесены файлы промптов из `spec/prompting/` в `src/prompts/` (теперь это source code assets, а не дока).
    *   Обновлен `src/services/prompt_builder.py`:
        *   `PROMPT_DIR` указывает на `src/prompts`.
        *   Fallback-значения обновлены на актуальные (версия с "Бригадиром").

2.  **Contracts**:
    *   Сгенерирован `spec/contracts/bot_commands.md`: Описание публичного интерфейса команд.
    *   Сгенерирован `spec/contracts/voidai_api.md`: Описание контракта с LLM-провайдером.

3.  **Documentation**:
    *   Создан `BRIEF.md` (на русском).
    *   Обновлен `.memory/MISSION.md` (добавлены бизнес-метрики).
    *   Создан `PRD.md` (Product Requirements Document) с полным описанием функционала.
    *   Заполнен `.memory/GLOSSARY.md` (определения терминов).
    *   Заполнен `.memory/CONTEXT.md` (технический контекст).

### Итог
Проект переведен в состояние полного соответствия принципу "Code is Truth". Документация актуальна и покрывает бизнес-логику, архитектуру и контракты.
