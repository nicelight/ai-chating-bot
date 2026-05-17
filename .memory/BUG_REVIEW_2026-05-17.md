# Project Bug Review - 2026-05-17

ROLE: ORCHESTRATOR

This file is a handoff for independent subagents. It records the consolidated
project review findings after the GroupMemberState spec update. Do not assume
the list is exhaustive forever; it is the current prioritized review snapshot.

## Context

The canonical spec layer now requires:

- `GroupMemberState` as the source of truth for current group-local member state.
- Karma keyed by `(telegram_chat_id, telegram_user_id)`, not globally by user.
- `ParticipantReputation` retained only as deprecated legacy state.
- Trusted spam skip when `message_count > 5`, `now - first_seen_at > 3 days`,
  and `was_seen_in_spam == false`.
- Deterministic profanity moderation as the authority for mutes/karma penalty.
- Classifier profanity output is optional diagnostics only.

Runtime `GroupMemberState` migration for current karma and quiz state has been
implemented. The remaining issues below are still open unless removed from this
file.

## Severity Scale

Each issue has three 1-10 scores:

- Importance: user/product/security impact.
- Fix necessity: how soon it should be fixed.
- Fix complexity: expected implementation complexity.

## P0 / P1 Findings

### BUG-004 - Hardcoded default owner allowlist grants privileged access

Scores: importance 9, fix necessity 9, fix complexity 2.

Problem:

If `BOT_OWNER_USER_IDS` is omitted, config defaults to concrete Telegram IDs.
Any deployment that forgets the env var grants those users owner-level access.

Known references:

- `src/config.py`
- `src/handlers/conversation/commands.py`

Nuances:

- Owner IDs should be explicit deployment config.
- Tests may need dummy owner env setup or runtime validation changes.

### BUG-006 - Caption/media messages are missed by regular group route

Scores: importance 8, fix necessity 8, fix complexity 4.

Problem:

Regular group handler is filtered by `F.text`, while Telegram media captions
arrive as `caption`. Downstream code can extract captions, but those updates
usually never reach the handler.

Known references:

- `src/handlers/conversation/messages.py`
- `src/handlers/conversation/message_context.py`
- `src/handlers/anti_spam/integration.py`

Nuances:

- Captioned spam/profanity and captioned `бригадир` triggers can be ignored.
- Tests currently call handlers directly and may not exercise router filters.

### BUG-007 - SpamReviewInput requires group_member_state for non-user authors

Scores: importance 8, fix necessity 7, fix complexity 3.

Problem:

Spec API requires `group_member_state` for every spam review input, but
anonymous admin, bot, and sender_chat authors can produce skipped audit records
without a normal `(chat_id, user_id)` member state.

Known references:

- `spec/api/telegram-interface.yaml`
- `spec/policies/anti-spam-policy.md`
- `spec/schemas/spam-review-core.json`

Nuances:

- This is a spec bug, not runtime.
- Make member state optional or conditional on a normal Telegram user author.

### BUG-008 - group_member_state appears as a slice in specs

Scores: importance 8, fix necessity 8, fix complexity 2.

Problem:

`group_member_state` appears in API owned slices / controlled slices, but
architecture and L1 scope treat `GroupMemberState` as state owned by
`participant_reputation`, not a vertical slice.

Known references:

- `spec/api/telegram-interface.yaml`
- `spec/schemas/group-control-profile-core.json`
- `spec/architecture.md`
- `spec/l1-scope.md`

Nuances:

- Fix by removing `group_member_state` from slice enums/lists unless the
  product explicitly promotes it to a slice.

### BUG-009 - Spam vote persistence loses privileged-vote metadata

Scores: importance 8, fix necessity 8, fix complexity 6.

Problem:

Votes are created with sender/admin/privileged metadata, but persistence stores
only user id, choice, and timestamp. Reloaded sessions synthesize resolution
reason as `vote_threshold`, losing privileged resolution data.

Known references:

- `src/slices/anti_spam/infrastructure/spam_vote_repository.py`
- `src/slices/anti_spam/infrastructure/spam_vote_sql.py`
- `src/slices/anti_spam/infrastructure/spam_vote_mapping.py`
- `src/database/database.py`

Nuances:

- Durable state should preserve enough metadata to distinguish privileged
  resolution from threshold resolution.
- Existing spec allowed omitting some privileged diagnostics if final status
  and resolution action are preserved, but current reconstruction is still
  misleading.

### BUG-011 - Import-time config validation requires secrets

Scores: importance 8, fix necessity 8, fix complexity 4.

Problem:

`src.config` raises on import without `BOT_TOKEN` and `VOIDAI_API_KEY`. Clean CI
or import smoke tests need dummy secrets or fail before runtime startup.

Known references:

- `src/config.py`
- tests importing modules that transitively import config

Nuances:

- Prefer moving secret validation to application startup.
- Keep tests from requiring real-looking secrets.

## P2 Findings

### BUG-012 - Spam vote creation can publish duplicate warnings under race

Scores: importance 7, fix necessity 8, fix complexity 5.

Problem:

Flow checks for existing vote session, sends Telegram warning, then saves
session. Concurrent reviews can send duplicate public voting messages before
the unique DB constraint resolves storage.

Known references:

- `src/handlers/anti_spam/integration.py`

Nuances:

- Claim durable session before public side effects, or use an idempotent
  creation path with a pending state.

### BUG-013 - Scheduled daily quiz publish has claim-after-side-effect race

Scores: importance 7, fix necessity 8, fix complexity 5.

Problem:

Due schedules are listed, quiz is sent, then schedule is marked sent. Multiple
workers can publish duplicate quizzes for one schedule.

Known references:

- `src/slices/daily_quiz/application/jobs.py`

Nuances:

- Claim schedule before Telegram send.

### BUG-014 - Daily quiz vote insert is not atomic/idempotent

Scores: importance 7, fix necessity 7, fix complexity 3.

Problem:

Vote recording does SELECT then INSERT. Concurrent duplicate callbacks can
raise an integrity error instead of returning duplicate/rejected.

Known references:

- `src/slices/daily_quiz/infrastructure/quiz_repository.py`

Nuances:

- Use transaction or `INSERT OR IGNORE` / catch integrity error.
- Repository should guard active-session and choice constraints, not rely only
  on caller logic.

### BUG-015 - SQLite foreign keys are not consistently enforced

Scores: importance 7, fix necessity 7, fix complexity 4.

Problem:

Tables declare FKs, but most SQLite connections do not enable
`PRAGMA foreign_keys = ON`.

Known references:

- `src/database/database.py`
- repositories opening SQLite connections

Nuances:

- Enable per connection, not only during initialization.

### BUG-016 - ModerationActionEvent does not model manual /mute

Scores: importance 7, fix necessity 7, fix complexity 4.

Problem:

Spec says manual `/mute` is a moderation action, but event schema only models
profanity 24h mute/warning fields.

Known references:

- `spec/events/moderation-action-event.json`
- `spec/policies/moderation-policy.md`

Nuances:

- Needs admin actor, manual duration, target, status, visible reply, and
  optional karma penalty linkage.

### BUG-017 - Callbacks do not enforce allowed-client-group

Scores: importance 6, fix necessity 6, fix complexity 3.

Problem:

Spam-vote and daily-quiz callbacks process stored sessions without checking the
group is still allowed.

Known references:

- `src/handlers/anti_spam/callbacks.py`
- `src/handlers/daily_quiz/callbacks.py`

Nuances:

- Matters for stale keyboards after deauthorization.

### BUG-018 - Broad reply handler emits unsolicited visual-media replies

Scores: importance 6, fix necessity 7, fix complexity 3.

Problem:

Handler for replies delegates non-bot replies to group handling; visual media
reply path can answer "I cannot see media" even if the user replied to another
human and did not address the bot.

Known references:

- `src/handlers/conversation/messages.py`

Nuances:

- Fix together with media/caption routing to avoid duplicate or noisy bot
  responses.

### BUG-019 - ReputationEvent.normalized_text is required for non-text events

Scores: importance 6, fix necessity 6, fix complexity 3.

Problem:

Schema requires `normalized_text` for all reputation event types, including
manual karma, manual mute penalty, quiz reward, and some automatic penalties
where there is no normalized text.

Known references:

- `spec/events/reputation-event.json`
- `spec/policies/reputation-policy.md`

Nuances:

- Either make conditional requirements or define explicit sentinel values per
  event type.

## P3 Findings

### BUG-020 - requirements.txt dependencies are unpinned

Scores: importance 5, fix necessity 6, fix complexity 2.

Problem:

Fresh installs can drift from tested framework behavior.

Known references:

- `requirements.txt`

### BUG-021 - Media/router tests bypass real router filters

Scores: importance 5, fix necessity 6, fix complexity 2.

Problem:

Tests call handlers directly and do not catch `F.text` routing gap.

Known references:

- `tests/test_message_direct_reply.py`
- `src/handlers/conversation/messages.py`

### BUG-022 - .env.example misses quiz runtime knobs

Scores: importance 4, fix necessity 5, fix complexity 1.

Problem:

Quiz env vars are read by code but not documented in `.env.example`.

Known references:

- `src/config.py`
- `.env.example`

### BUG-023 - Daily quiz callback response text says accepted or updated

Scores: importance 3, fix necessity 3, fix complexity 1.

Problem:

API text says quiz answer accepted or updated, but policy rejects changes.

Known references:

- `spec/api/telegram-interface.yaml`
- `spec/policies/daily-quiz-policy.md`

## Verified Checks From Review

- `.venv/bin/python -m compileall -q src tests`: passed.
- `.venv/bin/python -m unittest discover -s tests`: passed, 398 tests.
- `.venv/bin/python -m pytest`: passed, 401 tests.
- Spec JSON/YAML parse checks: passed.
- `spec/spec-graph.yaml` node/edge reference check: passed.

Some system-level commands without `.venv` failed in this environment because
`python`, global `pytest`, or dependencies were unavailable. Use `.venv/bin/python`.
