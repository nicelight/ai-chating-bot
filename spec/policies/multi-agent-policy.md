# Multi-agent answer mode

## Command and scope

- `/multiagent [on|off]` controls two-answer mode for one allowed Telegram group.
  No argument toggles the current setting; other arguments are rejected.
- Only group admins may change this setting, using the same anonymous-admin and
  allowlist checks as other group controls. Private chats are rejected.
- `multi_agent_enabled` is a persisted group setting, default false. Enabling
  requires a configured `DEEPSEEK_API_KEY`; without it the command explains that
  the second provider is not configured and leaves the setting unchanged.
- Only direct replies to the bot and explicit name-trigger requests use this
  mode. Inactivity replies, spam classification, and quizzes keep their existing
  models and behavior.
- Existing group authorization, active conversation, moderation, media rules,
  and participant assistant-call caps apply before either provider is called.
  A user request counts once against the existing cap and may issue two model
  requests. The mode does not bypass `/stopconv` or an authorization revocation.

## Providers

- Answer A: native OpenAI using `OPENAI_MODEL`, default `gpt-6.2-sol`.
- Answer B: native DeepSeek using `DEEPSEEK_MODEL`, default `deepseek-flash` (currently served by DeepSeek-V4.1-Flash-1017).
- `DEEPSEEK_API_KEY` is optional at process startup and never substitutes for
  `OPENAI_API_KEY`. Missing/blank DeepSeek configuration must not prevent normal
  OpenAI conversations, spam classification, or quizzes.
- DeepSeek uses `https://api.deepseek.com/chat/completions` with its own Bearer
  credential. The request contains model and system/user messages, without
  provider-specific sampling parameters. Credentials cannot cross providers.
- Each provider receives the same conversation context/current question, plus
  its own A/B slot instruction. Neither receives the other provider's answer.
  Run the two requests concurrently and show typing while waiting.
- Transport errors, malformed/empty replies and HTTP failures become typed
  provider errors. Keep 120-second total/read and 15-second connect timeouts;
  no retries, raw error-body logging, or automatic model substitution.
- HTTP 402 from DeepSeek suspends further DeepSeek requests until process
  restart. Other transient errors do not latch. OpenAI's billing suspension
  suppresses new multi-agent requests to both providers, preserving the existing
  stop-on-exhausted-credits behavior. Requests already in flight may finish.

Official DeepSeek model/endpoint reference: https://api-docs.deepseek.com/

## Output and history

- Two usable answers: send labelled `Ответ A (<model>)` and `Ответ B (<model>)`
  followed by a vote keyboard. Split long output into Telegram-safe chunks;
  attach the keyboard only to the final message.
- One usable answer: send that labelled answer without a vote keyboard. A
  provider-error placeholder is not a candidate answer.
- Neither usable: follow the existing no-response path and reset counters as
  usual; no empty vote is created. Treat explicit no-reply markers using the
  existing direct/name-trigger response decision rules.
- If the group setting is enabled but the DeepSeek key is later removed, use
  the ordinary OpenAI response path. No DeepSeek request is attempted.
- Store the successfully delivered answer text in conversation history once.
  Preserve the existing direct/name-trigger counter and pending-history rules.
  Recheck allowed-group and active-conversation gates before delivering a
  completed comparison.

## Voting

- Voting is informational; it does not change karma, prompts, model selection,
  or moderation decisions.
- Bind each vote session to the actual `(telegram_chat_id, telegram_message_id)`
  of the final delivered message. Never create sessions from callback input.
- Each non-bot participant has one vote per session, and may change it. Repeated
  identical votes are idempotent. Serialize updates per session so displayed
  counts cannot regress under concurrent callbacks.
- Require an allowed group with active conversation and a registered session.
  Reject callbacks with a missing/inaccessible message, wrong message id,
  unsupported choice, unknown/expired session, or invalid actor.
- Accept `multiagent_vote:a|b` bound to the callback message and the historical
  `multiagent_vote:<message_id>:a|b` form only when the id matches that message.
- Sessions/votes are process-local, expire after 24 hours, and retain at most
  the latest 100 sessions per group. After restart old buttons report expiry;
  they never recreate a session. No vote history migration is required.

## Acceptance

Verify admin/allowlist gates, persisted mode and migration, missing credentials,
both trigger paths and cap suppression, provider isolation/concurrency, partial
and total failure, credit suspension, long messages, chat-local voting,
forged/expired callbacks, repeat/change votes, and concurrent count updates.
Tests use fake clients and never contact live providers or Telegram.
