# L1.1 Implementation Handoff

This document is the implementation handoff for moving the runtime toward the L1.1 specification:

- global participant reputation from reply thank-you signals;
- cheap-model spam review;
- deterministic high-risk escalation;
- inline spam voting;
- audit retention for reviewed message text.

It is not a canonical product contract. Canonical rules live in:

- `spec/l1-scope.md`;
- `spec/policies/reputation-policy.md`;
- `spec/policies/reputation-normalization-policy.md`;
- `spec/policies/anti-spam-policy.md`;
- `spec/policies/model-output-policy.md`;
- `spec/schemas/participant-reputation-core.json`;
- `spec/schemas/spam-review-core.json`;
- `spec/schemas/spam-vote-session-core.json`;
- `spec/events/reputation-event.json`;
- `spec/events/spam-review-event.json`;
- `spec/events/spam-vote-event.json`;
- `spec/events/spam-action-event.json`;
- `spec/api/telegram-interface.yaml`;
- `spec/errors/errors.yaml`.

## Read Order

1. `spec/README.md`
2. `spec/l1-scope.md`
3. `spec/policies/reputation-policy.md`
4. `spec/policies/reputation-normalization-policy.md`
5. `spec/policies/anti-spam-policy.md`
6. `spec/policies/model-output-policy.md`
7. `spec/schemas/participant-reputation-core.json`
8. `spec/schemas/spam-review-core.json`
9. `spec/schemas/spam-vote-session-core.json`
10. `spec/events/*.json`
11. `spec/api/telegram-interface.yaml`
12. `spec/refactor/l1-1-work-packages.md`

## Current Runtime Baseline

The codebase already has:

- vertical slice skeletons under `src/slices/`;
- runtime contract dataclasses under `src/contracts/`;
- `conversation_assistant` application helpers for message flow and history;
- `admin_control` policy helper;
- Telegram router composition under `src/infrastructure/telegram/routes.py`;
- message sender adapter under `src/infrastructure/telegram/message_sender.py`;
- compatibility SQLite storage in `src/database/database.py` and `src/handlers/conversation/settings.py`;
- focused tests under `tests/`.

Baseline verification before and after each package:

```powershell
python -m unittest discover -s tests
python -m compileall -q src tests
```

## Implementation Rules

- Keep Telegram handlers as presentation adapters.
- Keep domain and application decisions independent of aiogram types.
- Do not change existing conversation assistant behavior unless a work package explicitly says so.
- Keep `/startconv` as the activation gate for conversation, reputation, and anti-spam L1.1 behavior.
- Do not introduce new Telegram commands for anti-spam v1.
- Do not use Telegram reactions for reputation.
- Do not auto-ban admins, bots, or positive-karma users.
- Do not quote reviewed message text in public bot messages.
- Store reviewed message text only in audit storage and treat it as sensitive.
- Do not change existing SQLite tables destructively. Add compatibility migrations only.
- Do not commit local SQLite database files.

## Target Runtime Shape

Recommended target slices:

```text
src/slices/participant_reputation/
  domain/
  application/
  infrastructure/

src/slices/anti_spam/
  domain/
  application/
  infrastructure/
```

Recommended shared infrastructure:

```text
src/infrastructure/telegram/
  moderation.py      # delete message, ban user, permission-safe wrappers
  inline_voting.py   # inline keyboard creation and callback helpers

src/infrastructure/llm/
  spam_classifier.py # optional if not kept under anti_spam infrastructure
```

Existing `src/infrastructure/voidai_api.py` may be extended or wrapped, but conversation LLM and spam-classifier model selection must remain separable.

## Runtime Flow Summary

For every group message:

1. If conversation mode is inactive, skip L1.1 reputation and anti-spam.
2. If the message is a reply thank-you, increment global karma for the replied-to author idempotently.
3. If author is a bot or group admin, skip anti-spam.
4. If author karma `<= 0`, run cheap spam classifier.
5. If author karma `> 0`, run deterministic high-risk checks; classify only if at least one high-risk signal is present.
6. If `spam_probability < 0.4`, allow silently.
7. If `0.4 <= spam_probability <= 0.8`, publish warning and create inline vote session.
8. If `spam_probability > 0.8` and author karma `<= 0`, publish warning, delete message, permanently ban author.
9. If Telegram permissions are missing, publish missing-permission warning and record audit failure.

For active vote sessions:

1. Accept one vote per Telegram user, excluding the reviewed message author.
2. Allow vote changes.
3. Check sessions every 60 seconds.
4. Resolve not-spam when `not_spam_votes > 3` and `spam_votes <= not_spam_votes - 3`.
5. Resolve spam when `spam_votes > 2` and `spam_votes >= not_spam_votes + 3`.
6. Expire unresolved sessions after 120 minutes.

## Test Strategy

Add tests before integrating runtime behavior into `messages.py`.

Minimum test groups:

- contract validation for new dataclasses;
- pure thank-you detection and idempotency;
- deterministic high-risk signal detection;
- spam threshold decision matrix;
- classifier JSON parsing and fallback model config;
- event emission/audit shape for reputation, review, vote, and action events;
- temporary SQLite migrations and repository round trips;
- Telegram adapter tests for warning text, inline keyboard, callback voting, delete, and ban wrappers;
- message handler regression tests for inactive group, admin/bot exemption, low-karma classification, positive-karma high-risk classification, and missing permissions.

## Integration Order

1. Runtime contracts and pure policies.
2. SQLite compatibility schema and repositories.
3. Reputation slice.
4. Anti-spam decision engine.
5. Cheap-model classifier adapter.
6. Telegram moderation and voting adapters.
7. Message handler integration.
8. Vote session background lifecycle.
9. Audit retention cleanup.

Do not start handler integration before pure policy, repository, classifier, and Telegram adapter tests exist.
