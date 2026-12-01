# Project Intent

## Summary

`ai-chating-bot` is a Telegram group assistant that helps communities keep useful discussions alive and safer. The current product capability is an AI conversation assistant: admins enable it per group, configure persona and goal, and the bot answers direct calls or speaks proactively after a quiet period.

The spec-layer now also covers a first safety and reputation expansion: group-local member state and karma from reply-based thanks signals, cheap-model spam review for untrusted and low-karma users, deterministic high-risk escalation for positive-karma users, community voting for uncertain spam decisions, trusted spam-review skip, and deterministic profanity moderation with a 24-hour mute plus karma penalty.

## Goals

- Keep the MVP understandable and safe to change while the project grows.
- Treat a complete user or operator capability as the primary unit of planning and delivery.
- Preserve clear boundaries between capabilities so changes in one vertical slice do not leak into unrelated slices.
- Keep current Telegram group assistant behaviour explicitly specified and traceable.
- Prepare the specification model for future slices:
  - conversation assistant;
  - moderation;
  - AI anti-spam;
  - participant relationship and game mechanics;
  - admin configuration and observability.
- Let group admins enable two independent OpenAI/DeepSeek answers with participant preference voting, without bypassing conversation limits or moderation.
- Use cheaper LLM classification for anti-spam decisions without forcing the conversation assistant onto the same model.
- Let groups evaluate recent contributions, inspect explanations privately and claim shared knowledge crumbs for substantive discussion.
- Reward useful participants through group-local karma signals based on reply thank-you messages, weighted Telegram reactions, and explicit admin adjustments.
- Let the community resolve uncertain spam decisions through inline voting before severe actions are applied.
- Let participants manually report a replied-to message as suspected spam and start the same community voting workflow without counting the report as a vote.
- Keep public anti-spam messages privacy-conscious by naming the author and probability without quoting the original message.
- Detect direct and obfuscated profanity deterministically and respond with a 24-hour mute, `-1` group-local karma, and a polite rules reminder without deleting the original message.
- Limit repeated participant-to-assistant calls in group chats so one participant cannot turn the group assistant into a long one-on-one dialogue.
- Avoid premature infrastructure complexity in the MVP.

## Non-goals

- No microservices split in the MVP.
- No Redis, broker queues, distributed workflows, or separate worker fleet as a default architectural requirement.
- No implementation-code refactor is part of this spec-layer iteration.
- No direct-message product surface unless it is explicitly promoted into scope later.
- No voice, visual-media analysis, payment, or external knowledge-base product contract in the initial L1 core.
- No generic shared business engine unless at least two vertical slices need the same rule and its contract is stable.
- Keep anti-spam and moderation settings minimal: group admins may use `/banreport on|off`, `/banlevel <percent>`, `/voteforbanlevel <percent>`, `/censure on|off`, and `/rulesurl <url>`; model selection remains configuration/environment driven.
- Reputation controls remain simple: group admins may use `/carma +N`, `/carma -N`, `/carma +N @username`, and `/carma -N @username` as explicit adjustments, with no product-level maximum for `N`.
- No rating anti-farming limits beyond self-reaction rejection, actor-karma reaction gates, admin reaction weights, idempotency of one processed thank-you reply event, and one processed reaction signal per actor/message/reaction kind.

## Constraints

- Runtime remains a Python Telegram bot unless a later architecture decision supersedes this.
- Current framework constraints are Python 3.10+, aiogram 3.x, SQLite, AsyncIO, and native OpenAI chat completions; optional two-answer mode also uses native DeepSeek chat completions.
- Configuration commands that mutate group behaviour remain admin-gated.
- Groups must be explicitly authorized by a bot owner before conversation, reputation, anti-spam, spam-vote, moderation, or mutating group-control behaviour may run there.
- Group-specific settings and history continuity must survive bot restarts.
- Participant assistant-call caps and lockouts must survive bot restarts.
- MVP architecture should remain a layered monolith organized around vertical slices.
- Shared infrastructure is allowed; shared business logic is an exception that requires an explicit reason.
- Specifications in `spec/` are the source of truth for intent and contracts; implementation details must not be encoded as architecture requirements unless they define an observable contract.
- Anti-spam, moderation, and reputation are active only in groups where conversation mode is enabled through `/startconv`.
- Anti-spam public notices must not quote the text of the reviewed message.
- Spam audit records store reviewed message text for 90 days and must be treated as sensitive data.
- Profanity moderation public notices must not quote the reviewed message text.
- The conversation assistant is text-only and must not claim it can see or inspect Telegram images, stickers, GIFs, videos, or other visual media unless a later product contract adds visual-media analysis.

## Assumptions

- Telegram group chat remains the primary product environment.
- A vertical slice can include presentation, application, domain, and infrastructure concerns, but its business rules should remain local where possible.
- Future moderation and anti-spam features will need explicit policies and decision outcomes, not only free-form LLM prompts.
- Future game mechanics will need stable participant-facing state, such as reputation, relation, score, or status, but the exact domain model is not fixed yet.
- Admins are the primary operators for configuration, safety controls, and status inspection.
- The assistant-call cap applies to both direct replies to the bot and messages that invoke the literal assistant name trigger.
- Captions and surrounding chat text may be used as text context, but they are not evidence of visual-media contents.
- Participant karma is group-local by `(telegram_chat_id, telegram_user_id)` and stored in `GroupMemberState`.
- Telegram admins are excluded from anti-spam checks; Telegram bot accounts
  that author normal group messages are checked for spam under the same rules
  as ordinary user accounts.
- Permanent Telegram `banChatMember` is the intended severe action for confirmed spam.
- Telegram admins and bots are excluded from profanity moderation actions.
- Profanity moderation uses Telegram `restrictChatMember` for a 24-hour mute and does not delete the original message.

## Risks

- Current documentation mixes implemented behaviour, deployment runbooks, and future architecture drafts; without a canonical spec model this will become harder to maintain.
- Prompt text currently carries product policy. Some rules may need to become explicit policies before moderation and anti-spam features are added.
- SQLite and in-memory FSM storage are adequate for the current MVP, but future multi-process deployment could require a deliberate persistence decision.
- Anti-spam and moderation may create user trust and false-positive risks if decision reasons and admin override paths are not specified early.
- Game mechanics can distort group behaviour if incentives, abuse prevention, and reset/appeal rules are not specified.
- Group-local karma can still be farmed because reply thank-you events remain intentionally simple, although self-reactions, negative-karma reaction actors, and duplicate reaction signals are gated.
- Storing audit text increases privacy and operational risk; retention and access discipline are required.
- Auto-ban for low-karma users can create false-positive harm if model output is malformed or Telegram permissions are missing.
- Profanity detection can create false-positive trust risk, especially for obfuscated language; a confidence threshold and audit record are required before applying a mute or karma penalty.
- A per-user assistant-call lockout can suppress legitimate follow-up questions if the cap window is too aggressive or if day-boundary semantics are unclear to users.

## Open Questions (P0)

| ID | Status | Question | Why it blocks progress |
| --- | --- | --- | --- |
| L0-Q1 | resolved | Which 2-3 vertical slices should be treated as the L1 core for the next spec iteration? Answer: `conversation_assistant`, `admin_control`, `anti_spam`. | L1 core schemas and contracts must be limited. Choosing too many slices now will make the spec-layer broad and unstable. |
| L0-Q2 | resolved | Should the first reputation expansion use Telegram reactions or only reply-based thanks? Answer: reply-based thanks plus supported Telegram reactions. | The rating event source determines Telegram update requirements and idempotency keys. |
| L0-Q3 | resolved | Should anti-spam inspect every message or only selected users? Answer: inspect every message from non-admin, non-bot users with group-local karma `<= 0` unless the trusted member skip applies; inspect positive-karma users only when deterministic high-risk signals fire unless the trusted member skip applies. | This controls cost, latency, and false-positive exposure. |
| L0-Q4 | resolved | Should spam voting be required for uncertain decisions and what happens on confirmed spam? Answer: uncertain decisions use inline voting; confirmed spam deletes the message and permanently bans the author. | This defines the observable safety workflow and Telegram permission requirements. |
| L0-Q5 | resolved | What happens when profanity or obfuscated profanity is detected deterministically? Answer: mute the author for 24 hours, decrement group-local karma by `-1`, warn politely with the group rules link when configured, and do not delete the original message. | This defines the first concrete moderation action and its interaction with reputation and Telegram permissions. |

## L1.0 Scope Decision

The first L1 iteration focuses on these vertical slices:

- `conversation_assistant`;
- `admin_control`;
- `anti_spam`.

`moderation` and `participant_game` remain expected future slices, but they are not part of the first core contract set.

## L1.1 Expansion Decision

The next specification expansion adds:

- `participant_reputation` as a narrow reputation slice now backed by group-local `GroupMemberState` karma, while `ParticipantReputation` remains deprecated legacy state;
- expanded `anti_spam` for cheap-model spam review, audit, and inline voting.

These capabilities remain gated by conversation mode in the group. Model selection is configuration/environment driven. Anti-spam group commands are `/banreport on|off`, `/banlevel <percent>`, and `/voteforbanlevel <percent>`. Reputation admin commands include `/carma +N` and `/carma -N` when used in reply to the target user's message, plus `/carma +N @username` and `/carma -N @username` when the username is already known locally.

## L1.4 Profanity Moderation Decision

The next specification expansion adds narrow `moderation` scope for profanity:

- the cheap anti-spam classifier may return structured profanity diagnostics when called;
- group admins may control profanity moderation actions with `/censure on|off`, defaulting to `on`;
- direct and obfuscated profanity are actionable only when detected by deterministic antimat/profanity moderation;
- an eligible profanity action mutes the author for 24 hours with Telegram `restrictChatMember`;
- the same action decrements the author's group-local karma by `-1`;
- the bot sends a polite public warning and includes the configured group rules URL when present;
- profanity moderation never deletes the original message;
- admins and bots remain exempt from the action.

## L1.5 Group Member State Decision

The next specification update makes `GroupMemberState` the canonical current
member state:

- karma is group-local by `(telegram_chat_id, telegram_user_id)`;
- `ParticipantReputation` remains only as deprecated legacy state and is not
  used for new behavior;
- spam review uses `GroupMemberState.karma`, `first_seen_at`, `message_count`,
  and `was_seen_in_spam`;
- the trusted spam-review skip applies when `message_count > 5`,
  `now - first_seen_at > 3 days`, and `was_seen_in_spam == false`;
- trusted spam-review skip does not suppress deterministic profanity
  moderation for otherwise eligible messages;
- `was_seen_in_spam` becomes true only after confirmed spam;
- `was_seen_in_profanity` becomes true only after actionable deterministic
  profanity moderation;
- `is_privileged` is reserved for a future donor flag and grants no current
  behavior or elevated permissions.

## L1.2 Conversation Rate-Limit Decision

The next specification expansion extends the conversation assistant anti-flood rule:

- assistant-call limits count both direct replies to the bot and messages containing the literal name trigger `бригадир`;
- the cap threshold is exceeded only after more than the group's configured assistant-call cap by the same Telegram user in the same group within the previous 2 hours; the default cap is 10;
- once the cap is exceeded, the assistant suppresses responses to that user in that group until the next UTC calendar day;
- at the start of each new UTC calendar day, all assistant-call cap counters and lockouts are reset for all users;
- if a redirection group is configured for the source group, the cap response points the user there;
- if no redirection group is configured, the visible cap response is exactly `об этом можем поговорить завтра`;
- regular non-trigger group messages do not count toward this cap.
