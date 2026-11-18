# LLM Provider Policy

## Native OpenAI integration

The primary provider sends conversation, anti-spam, and daily quiz requests directly to
`https://api.openai.com/v1/chat/completions`, authenticated with
`OPENAI_API_KEY`. No VoidAI proxy or implicit provider fallback is used.
The user requested this migration and selected the models below on 2026-11-18.
The optional second answer in `/multiagent` uses native DeepSeek as specified
in `multi-agent-policy.md`; it does not replace the primary OpenAI provider.

- `OPENAI_MODEL` defaults to `gpt-6.2-sol` for conversation.
- `OPENAI_SPAM_MODEL` defaults to `gpt-6-luna`, independently of the main model.
- `QUIZ_MODEL` defaults to `OPENAI_MODEL`.
- Missing or whitespace-only model settings use their respective defaults.
- Startup requires `BOT_TOKEN` and `OPENAI_API_KEY`; a VoidAI key cannot satisfy
  the OpenAI credential requirement. Credentials must never appear in logs.

Use a shared asynchronous HTTP adapter, preserving system/user prompt roles and
the existing text-only behavior. The request contains `model` and `messages`;
no unsupported sampling or reasoning parameters are imposed on these models.
Keep the existing 120-second total request timeout and 15-second connect timeout.
Do not automatically retry provider requests or switch to a different model.

## Results and errors

Only non-empty assistant text from a successful, well-formed completion is
usable. HTTP errors (including exhausted credits), timeouts, transport errors,
and malformed/empty responses are provider failures. Conversations retain their
existing no-response behavior; quiz and classifier callers retain typed errors.
Classifier failures continue to follow `model-output-policy.md`, including no
spam action based on a failed classification. Prompts and moderation thresholds
are unaffected by this migration.

New model-based audit records identify `classifier.provider` as `openai` and
record the actual selected model. Historical `voidai` records remain readable;
`deterministic_policy` records retain their existing meaning. No audit data
migration or deletion is required. The classifier never falls back to the main
model, so `fallback_to_primary_model` is false for new OpenAI classifications.

## Billing suspension

The user selected suspension of paid AI functions while retaining non-AI bot
functions. When OpenAI returns HTTP 429 with `error.code` equal to
`credit_balance_exhausted`, `organization_spend_limit_exceeded`,
`project_spend_limit_exceeded`, `organization_usage_limit_exceeded`, or legacy
`insufficient_quota`, the shared adapter suspends further provider requests for
the lifetime of this bot process. It reports a typed provider error to existing
callers; subsequent calls fail locally without an HTTP request. An absent code
with `error.type: insufficient_quota` is also a billing suspension. Ordinary
rate-limit 429s and transient transport errors must not latch the suspension.
Do not log provider response bodies or secrets. Log the suspension reason using
only a recognized error code. The operator restores credits/limits and restarts
the bot to resume AI. A process restart clears this local suspension; if the
account is still blocked, the first billing failure suspends it again.

Conversation answers, AI spam classification, and AI quiz generation use this
shared suspension. Existing non-AI commands, deterministic moderation, karma,
and already-created quiz/vote lifecycle behavior continue. No broadcast or
automatic private notification is introduced.

The user subsequently withdrew the $5 reserve and hard-limit requirement: the
objective is to avoid automatic purchases when prepaid/free credits run out.
No local dollar budget, account balance polling, or hard spend limit is added.
The account's Auto Recharge setting is operator-managed and must remain off
when automatic top-ups are unwanted. The adapter reacts to provider billing
errors; it cannot guarantee an exact zero balance, because provider-side billing
and cutoff may be delayed. Repository changes do not change account billing.

## Verification and operations

Validate endpoint/authentication, model selection for all three paths, successful
text extraction, malformed responses, HTTP/network failures, and preservation
of historical audit records without making paid requests in automated tests.
Operators supply a project API key from the organization holding their credits.
Creating credentials, activating credits, and production restart are deployment
steps; editing this repository alone does not activate the integration.

Official model references checked on 2026-11-18:

- https://developers.openai.com/api/docs/models/gpt-6.2-sol
- https://developers.openai.com/api/docs/models/gpt-6-luna

Both models support the Chat Completions endpoint.
