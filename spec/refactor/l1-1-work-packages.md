# L1.1 Work Packages For Independent Agents

Each worker should take exactly one package unless the orchestrator explicitly assigns a combined task.

Agents are not alone in the codebase. They must respect write scopes, avoid reverting unrelated edits, and run the listed tests before returning.

Every package must also run the shared baseline unless the orchestrator explicitly waives it:

```powershell
python -m unittest discover -s tests
python -m compileall -q src tests
```

## WP-11 - Runtime Contract Dataclasses

Write scope:

- `src/contracts/**`
- `tests/test_l1_1_contract_validation.py`
- `tests/test_l1_1_event_contract_validation.py`

Do not touch:

- `src/handlers/**`
- `src/database/**`
- `spec/**`

Acceptance:

- `ParticipantReputation`, `SpamReview`, and `SpamVoteSession` dataclasses match required fields, enum domains, identifier patterns, numeric bounds, datetime validation, and unknown-field rejection from the three L1.1 schemas.
- `ReputationEvent`, `SpamReviewEvent`, `SpamVoteEvent`, and `SpamActionEvent` contract validators match `spec/events/*.json`, including idempotency keys and conditional requirements for classifier/action failures.
- Existing contracts keep passing.
- Invalid identifiers, probabilities, vote counts, vote status, action status, and retention timestamps are rejected.

Run:

```powershell
python -m unittest tests.test_contract_validation tests.test_l1_1_contract_validation
python -m unittest tests.test_l1_1_event_contract_validation
python -m compileall -q src/contracts tests/test_l1_1_contract_validation.py tests/test_l1_1_event_contract_validation.py
```

## WP-12 - Configuration For Spam Model And Thresholds

Write scope:

- `src/config.py`
- `tests/test_l1_1_config.py`

Do not touch:

- `src/handlers/**`
- `src/database/**`
- `spec/**`

Acceptance:

- Add config values for `VOIDAI_SPAM_MODEL`, vote threshold `0.4`, auto-ban threshold `0.8`, vote timeout `120` minutes, check interval `60` seconds, audit retention `90` days.
- If `VOIDAI_SPAM_MODEL` is missing, expose fallback to `VOIDAI_MODEL`.
- Existing required `BOT_TOKEN` and `VOIDAI_API_KEY` semantics remain unchanged.

Run:

```powershell
python -m unittest tests.test_l1_1_config
python -m compileall -q src/config.py tests/test_l1_1_config.py
```

## WP-13 - SQLite Compatibility Schema And Repositories

Preconditions:

- WP-11 is merged and passing.

Write scope:

- `src/database/database.py`
- `src/slices/participant_reputation/__init__.py`
- `src/slices/participant_reputation/infrastructure/__init__.py`
- `src/slices/participant_reputation/infrastructure/reputation_repository.py`
- `src/slices/anti_spam/infrastructure/spam_review_repository.py`
- `src/slices/anti_spam/infrastructure/spam_vote_repository.py`
- `tests/test_l1_1_db_compatibility.py`

Do not touch:

- `src/handlers/**`
- `src/services/**`
- `spec/**`

Acceptance:

- Add non-destructive migrations for global reputation, processed reputation events, spam reviews, vote sessions, and vote records.
- Add unique constraints for reputation event key, `telegram_user_id`/`reputation_key`, spam `review_key`, `vote_session_key`, and `(vote_session_key, voter_telegram_user_id)`.
- Add repository support for `voting_message_id`, `expires_at`, `closed_at`, resolution action/status/error fields, listing active vote sessions, closing/expiring sessions, recording missing-permission failures, and deleting spam reviews by `audit_retention_until`.
- Temporary SQLite tests prove migrations are idempotent.
- Existing project SQLite files are not modified by tests.
- Repository functions can create/read/update reputation, spam review, and vote session records.
- Repository tests cover duplicate thank-you events and vote changes through upsert/idempotent paths.
- Audit records include reviewed message text and retention timestamp.

Run:

```powershell
python -m unittest tests.test_db_compatibility tests.test_l1_1_db_compatibility
python -m compileall -q src/database src/slices/participant_reputation src/slices/anti_spam tests/test_l1_1_db_compatibility.py
```

## WP-14 - Participant Reputation Application Slice

Preconditions:

- WP-11 is merged and passing.

Write scope:

- `src/slices/participant_reputation/__init__.py`
- `src/slices/participant_reputation/domain/**`
- `src/slices/participant_reputation/application/**`
- `tests/test_reputation_policy.py`

Do not touch:

- `src/handlers/**`
- `src/database/database.py`
- `src/slices/anti_spam/**`
- `spec/**`

Acceptance:

- Implement pure thank-you detection from `spec/policies/reputation-policy.md` and `spec/policies/reputation-normalization-policy.md`.
- Ignore Telegram reactions completely.
- Produce one idempotent reputation event key from `telegram_chat_id + telegram_message_id`.
- Emit/store event data compatible with `spec/events/reputation-event.json` for processed thank-you signals.
- Increment global karma by `+1` for the replied-to author when conversation mode is active.
- Do not add anti-farming limits beyond one-event idempotency.

Run:

```powershell
python -m unittest tests.test_reputation_policy
python -m compileall -q src/slices/participant_reputation tests/test_reputation_policy.py
```

## WP-15 - Anti-Spam Pure Decision Engine

Preconditions:

- WP-11 is merged and passing.

Write scope:

- `src/slices/anti_spam/domain/**`
- `src/slices/anti_spam/application/**`
- `tests/test_anti_spam_policy.py`

Do not touch:

- `src/handlers/**`
- `src/database/**`
- `src/infrastructure/telegram/**`
- `spec/**`

Acceptance:

- Implement deterministic high-risk signals v1.
- Define a pure detector input contract for recent message observations so `repeated_same_text_by_author_within_10_min` can be evaluated without the detector owning storage.
- Implement eligibility rules: inactive group, bot/admin exemption, karma `<= 0`, positive-karma high-risk path.
- Implement threshold matrix for allow, vote, auto-ban, and positive-karma no-auto-ban.
- Public message builders name display name and probability but never quote reviewed text.
- Missing-permission outcome is representable as a decision/action result.

Run:

```powershell
python -m unittest tests.test_anti_spam_policy
python -m compileall -q src/slices/anti_spam tests/test_anti_spam_policy.py
```

## WP-16 - Cheap Spam Classifier Adapter

Preconditions:

- WP-12 is merged and passing.

Write scope:

- `src/slices/anti_spam/infrastructure/spam_classifier.py`
- `src/infrastructure/voidai_api.py`
- optional `src/services/voidai_api.py` compatibility wrapper
- `tests/test_spam_classifier_adapter.py`

Do not touch:

- `src/handlers/**`
- `src/database/**`
- `spec/**`

Acceptance:

- Spam classifier uses spam-model config separately from conversation model config.
- Classifier requests strict JSON output according to `spec/policies/model-output-policy.md`.
- Parser accepts valid probability/category/confidence/reason output.
- Parser rejects malformed JSON, out-of-range probabilities, and missing required fields without producing auto-ban decisions.
- Adapter failures are typed. Malformed JSON/provider errors must produce no public spam warning, no vote, no ban, and a result that callers can map to `E502_LLM_PROVIDER_ERROR`.
- Fallback to main model is observable for logging/calling code.
- Tests prove spam-model selection is separate from conversation-model selection.

Run:

```powershell
python -m unittest tests.test_spam_classifier_adapter
python -m compileall -q src/slices/anti_spam src/infrastructure/voidai_api.py tests/test_spam_classifier_adapter.py
```

## WP-17 - Telegram Moderation And Voting Adapters

Write scope:

- `src/infrastructure/telegram/**`
- `tests/test_telegram_moderation.py`
- `tests/test_telegram_spam_voting.py`

Do not touch:

- `src/handlers/conversation/messages.py`
- `src/slices/**`
- `src/database/**`
- `spec/**`

Acceptance:

- Add wrappers for `delete_message`, permanent `ban_chat_member`, missing-permission-safe error mapping, inline vote keyboard creation, and callback answer helpers.
- Voting keyboard exposes `Спам` and `Не спам`.
- Adapter tests use fake bot objects only.
- Existing message sender tests keep passing.

Run:

```powershell
python -m unittest tests.test_telegram_message_sender tests.test_telegram_moderation tests.test_telegram_spam_voting
python -m compileall -q src/infrastructure/telegram tests/test_telegram_moderation.py tests/test_telegram_spam_voting.py
```

## WP-18 - Spam Vote Session Use Cases

Preconditions:

- WP-11 is merged and passing.

Write scope:

- `src/slices/anti_spam/application/spam_vote_sessions.py`
- `tests/test_spam_vote_sessions.py`

Do not touch:

- `src/handlers/**`
- `src/infrastructure/telegram/**`
- `src/database/database.py`
- `spec/**`

Acceptance:

- One user has one active vote and can change it.
- Reviewed message author cannot vote.
- Not-spam threshold resolves at `not_spam_votes > 3` and `spam_votes <= not_spam_votes - 3`.
- Spam threshold resolves at `spam_votes > 2` and `spam_votes >= not_spam_votes + 3`.
- Sessions expire after 120 minutes.
- Resolution actions match policy.

Run:

```powershell
python -m unittest tests.test_spam_vote_sessions
python -m compileall -q src/slices/anti_spam tests/test_spam_vote_sessions.py
```

## WP-19 - Message Handler Integration Guardrails

Preconditions:

- WP-13, WP-14, WP-15, WP-16, WP-17, and WP-18 are merged and passing.

Write scope:

- `src/handlers/conversation/messages.py`
- `src/handlers/anti_spam/**`
- `src/handlers/__init__.py`
- `src/infrastructure/telegram/routes.py`
- `tests/test_l1_1_message_integration.py`
- `tests/test_spam_vote_callback_handler.py`

Do not touch:

- `src/database/database.py`
- `spec/**`

Acceptance:

- Reputation and anti-spam run only when conversation mode is active.
- Existing direct reply, name trigger, inactivity, and command tests still pass.
- Admins and bots are exempt from anti-spam.
- Low-karma messages are classified.
- Positive-karma messages are skipped unless high-risk.
- Handler integration passes timestamped recent-message observations into the pure high-risk detector for the 10-minute repeated-text signal.
- Vote-start and auto-ban branches call adapters, not raw Telegram methods.
- Public anti-spam messages do not quote reviewed text.
- Spam review, vote, and moderation action audit events are shaped according to `spec/events/spam-review-event.json`, `spec/events/spam-vote-event.json`, and `spec/events/spam-action-event.json`.
- Register and route spam vote callbacks.
- Callback handling covers callback-data parsing, author-vote rejection, closed-session rejection, vote update, and callback answer behavior.
- Malformed classifier JSON and provider errors produce no public spam warning, no vote, no ban, and clear audit/log behavior.

Run:

```powershell
python -m unittest discover -s tests
python -m compileall -q src tests
```

## WP-20 - Vote Lifecycle And Audit Retention Jobs

Preconditions:

- WP-13, WP-17, and WP-18 are merged and passing.
- WP-19 is merged and passing.

Write scope:

- `src/slices/anti_spam/application/**`
- `src/slices/anti_spam/infrastructure/**`
- `src/main.py`
- `tests/test_spam_vote_lifecycle.py`
- `tests/test_spam_audit_retention.py`

Do not touch:

- `src/handlers/conversation/messages.py` unless explicitly assigned by the orchestrator.
- `spec/**`

Acceptance:

- Active vote sessions are checked every 60 seconds while the bot is running.
- Expired sessions delete only the voting message and leave original message/user untouched.
- Resolved spam sessions delete the original message and permanently ban the author.
- Delete/ban permission failures publish the missing-permission warning, record `failed_missing_permissions`, do not retry, and do not fall back to voting.
- Resolved not-spam sessions delete the voting message and send the apology.
- Audit cleanup deletes expired spam review rows and their reviewed message text after 90 days.
- Shutdown does not leave unhandled background tasks.

Run:

```powershell
python -m unittest tests.test_spam_vote_lifecycle tests.test_spam_audit_retention
python -m compileall -q src tests
```

## Final Integration Gate

After all packages are merged:

```powershell
python -m unittest discover -s tests
python -m compileall -q src tests
```

Manual Telegram smoke test:

- `/startconv` enables conversation, reputation, and anti-spam.
- Reply `спасибо` to a user message increments global karma once.
- Low-karma suspicious message starts a vote at probability `0.4..0.8`.
- Low-karma high-probability spam deletes and permanently bans at `> 0.8`.
- Positive-karma high-risk message starts voting but never auto-bans directly.
- Missing Telegram permissions produce a visible missing-permission warning.
