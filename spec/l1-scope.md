# L1 Scope

## Selected Vertical Slices

L1.0 focuses on three vertical slices:

| Slice | Capability | L1.0 role |
| --- | --- | --- |
| `conversation_assistant` | AI assistant answers direct calls and speaks after useful inactivity windows. | Current product core; must remain traceable. |
| `admin_control` | Admins configure group behaviour and inspect status. | Operator control surface for current and future slices. |
| `anti_spam` | Detect spam-like behaviour using deterministic and AI-based signals. | First safety slice; expanded in L1.1 with cheap-model review and community voting. |
| `participant_reputation` | Track group-local participant state and karma from reply-based thanks and supported Telegram reaction signals. | L1.1 narrow reputation slice; canonical current state is `GroupMemberState`. |
| `daily_quiz` | Ask one daily quiz question and award knowledge crumbs. | Current expansion; learning/reputation sidecar. |

Out of L1.0 scope:

- broad `moderation` beyond the narrow L1.4 profanity rule;
- broad `participant_game` mechanics beyond group-local karma and knowledge crumbs;
- broad observability contracts beyond what is needed to inspect core decisions.

## Candidate Domain Core

The first L1.0 core should stay limited to 2-3 entities. Proposed entities:

| Key entity | Owner | Where described |
| --- | --- | --- |
| `ConversationSession` | `conversation_assistant` | `spec/schemas/conversation-session-core.json` |
| `GroupControlProfile` | `admin_control` | `spec/schemas/group-control-profile-core.json` |
| `SpamAssessment` | `anti_spam` | `spec/schemas/spam-assessment-core.json` |

## Core Entity Rationale

The 2-3 entities that appear to be the L1.0 core are:

- `ConversationSession`: captures the active group conversation capability, including assistant activation, goal/persona context, cadence, and history-related state.
- `GroupControlProfile`: captures admin-owned configuration and controls that affect one Telegram group.
- `SpamAssessment`: captures the observable result of anti-spam evaluation for a message or participant action.

These entities are confirmed as the first L1.0 core and are described by `spec/schemas/*core*.json`.

## L1.1 Domain Expansion

L1.1 keeps the L1.0 core intact and adds focused core entities for reputation and the expanded anti-spam workflow:

| Key entity | Owner | Where described |
| --- | --- | --- |
| `GroupMemberState` | `participant_reputation` | `spec/schemas/group-member-state-core.json` |
| `ParticipantReputation` | `participant_reputation` | `spec/schemas/participant-reputation-core.json` |
| `SpamReview` | `anti_spam` | `spec/schemas/spam-review-core.json` |
| `SpamVoteSession` | `anti_spam` | `spec/schemas/spam-vote-session-core.json` |

Entity rationale:

- `GroupMemberState`: captures canonical group-local karma, first-seen state, message counts, confirmed spam/profanity markers, and member flags by `(telegram_chat_id, telegram_user_id)`; karma gates anti-spam checks and changes through reply thank-you events, supported Telegram reactions, admin commands, moderation, and quiz awards.
- `ParticipantReputation`: deprecated legacy global reputation state retained for backward compatibility and historical data; new behavior must not depend on it.
- `SpamReview`: captures one cheap-model spam review, including message text retained for audit, probability, model name, gating reason, verdict, and applied action.
- `SpamVoteSession`: captures the community review state for suspicious messages below the auto-ban threshold.

## Open Questions (P0)

| ID | Status | Question | Why it blocks progress |
| --- | --- | --- | --- |
| L1-Q1 | resolved | Are `ConversationSession`, `GroupControlProfile`, and `SpamAssessment` the right first three L1 core entities? Answer: yes. | Core schemas must be limited to three artifacts. A wrong entity set will force churn in schema names, traceability, and future API contracts. |
| L1-Q2 | resolved | What is the L1 API surface for this bot? Answer: Telegram commands/messages. | API contracts must describe the observable bot interface, not an accidental transport that the product does not expose. |
| L1-Q3 | resolved | Does L1.0 need a separate anti-spam policy artifact? Answer: no, not yet. | Policy artifacts should be introduced only when verdict/action rules need to be stable independently from schemas and API contracts. |
| L1-Q4 | resolved | Is L1 draft approved for stabilization? Answer: yes. | Stabilization tightens schema and API constraints and should only happen after the draft direction is accepted. |
| L1-Q5 | resolved | Should L1.1 introduce explicit policies for reputation and anti-spam voting? Answer: yes. | Thresholds, voting outcomes, audit retention, and severe Telegram actions are stable product rules, not prompt text. |

## API Surface Decision

The L1 API surface is `Telegram commands/messages`.

API artifacts under `spec/api/` describe Telegram bot interactions as public product contracts. They do not imply that the bot exposes an HTTP REST server.

Public Telegram commands include `/about`, `/statusconv`, `/raiting`, `/debate_summary`, and `/report`. `/about` is a public informational command that links to the source repository and MIT license. Bot-owner users may use `/addclientgroup <group_id>` to authorize one Telegram group for bot operation. `/statusconv` is a read/status command available to non-admin actors in group and supergroup chats. `/raiting` is a read-only participant reputation command for group admins and users with more than 3 karma in the current allowed group. `/report` is a public group command used in reply to a message that should be reviewed by community spam voting. Mutating group-control and moderation commands, including `/startconv`, `/stopconv`, `/role`, `/goal`, `/periodmsg`, `/stillsec`, `/repliescap`, `/redirgroup`, `/redirectgroup`, `/banreport`, `/banlevel`, `/voteforbanlevel`, `/censure`, `/rulesurl`, `/mute`, `/victorina`, `/ask`, `/victorinathematic`, `/victorinavotetime`, and `/victorinapin`, require a Telegram group admin actor and an allowed client group. `/carma` is an admin-only participant reputation command.

In group chats, command replies to group administrators and creators are visible to the group. This includes commands sent on behalf of the same group, usage replies, and access-denied replies. For ordinary users, replies to `/about`, `/statusconv`, `/raiting`, and `/karma` are Telegram ephemeral messages addressed to the caller. Ephemeral replies have no public fallback.

Telegram slash suggestions in groups list `/about`, `/statusconv`, `/karma`, `/raiting`, `/debate_summary`, and `/report`. Group administrators also see `/start`, `/help`, and `/multiagent`. The `/start` and `/help` commands only respond to admins and creators of the current group, including when they send as that group.

The literal conversation assistant name trigger for L1.0 is `бригадир`.

L1.1 adds observable Telegram interactions for reply-based and reaction-based reputation signals, spam review of eligible messages, and inline spam vote callbacks.

L1.2 extends the conversation assistant Telegram message contract with a participant-level assistant-call cap. The cap counts both direct replies to the bot and literal `бригадир` name-trigger messages, uses a 2-hour sliding window, and locks the participant out of assistant responses in that group until the next UTC calendar day after the cap is exceeded.

L1.3 adds `/report` as a manual anti-spam escalation command. `/report` starts the standard spam vote session for the replied-to message. The report initiator's vote is not counted automatically; the initiator may vote later through the same inline voting buttons as other eligible participants.

The conversation assistant is a text-only Telegram participant. It must not claim visual access to images, stickers, GIFs, videos, or other visual media, and must ask the user to describe visual media in text when asked to judge or describe it. Visual media sent as a normal group message is ignored. Visual media sent as a direct reply to a bot-authored message receives the deterministic reply `Если хочешь, чтобы я распознавал твои изображения, можно задонатить на эту привелегию. За вопросами к @ustoelectro`.

## Policy Decision

L1.0 does not introduce a separate `spec/policies/` artifact for anti-spam.

Anti-spam is represented by:

- `spec/schemas/spam-assessment-core.json`;
- the Telegram interaction contract in `spec/api/telegram-interface.yaml`;
- shared errors in `spec/errors/errors.yaml`.

L1.1 adds explicit policy artifacts:

- `spec/policies/reputation-policy.md`;
- `spec/policies/debate-summary-policy.md`;
- `spec/policies/reputation-normalization-policy.md`;
- `spec/policies/anti-spam-policy.md`;
- `spec/policies/model-output-policy.md`;
- `spec/policies/conversation-assistant-policy.md`;
- `spec/policies/client-access-policy.md`.

These policies define stable product rules for group-local karma, cheap-model anti-spam thresholds, deterministic high-risk escalation, community voting, permanent bans, audit retention, conversation assistant media-visibility limits, and owner-controlled client group authorization.

L1.4 adds `spec/policies/moderation-policy.md` for the narrow profanity
moderation rule that reuses the cheap message review signal but applies
moderation and reputation actions separately from spam decisions.

## Stabilization Decision

L1.0 is approved for stabilization.

Stabilization rules:

- core schemas should reject unknown top-level fields;
- nested objects should reject unknown fields unless an explicit extension point is required;
- string identifiers should have bounded lengths and stable patterns;
- Telegram interaction contracts should expose allowed error codes for each operation;
- `spec/spec-graph.yaml` should contain all schema, API, and error artifacts introduced in L1.0.

## Current-Compatible Control Decisions

L1.0 intentionally models current observable group-control behaviour where it differs from broader target possibilities:

- `/repliescap` is constrained to the runtime/legacy-compatible range `2..20`.
- `redirection_group` is an optional public Telegram group username form, for example `@groupname`, rather than a Telegram integer chat id. If it is absent, cap responses use the configured no-redirect fallback text.

These are compatibility decisions for the L1.0 canonical layer. They do not introduce a target behaviour change during the code refactor.

## L1.1 Product Decisions

- Reputation events are processed only in groups where `/startconv` has enabled conversation mode.
- Reputation supports reply thank-you messages and Telegram reaction signals.
- A reply thank-you message increments the original message author's group-local karma by `+1`.
- A newly added thumbs-up reaction to a known message author changes karma according to actor weight: self-reaction ignored, negative-karma non-admin ignored, zero-karma non-admin ignored, positive non-admin `+1`, non-admin above 50 karma `+2`, admin/group actor `+3`.
- A newly added thumbs-down reaction to a known message author changes karma according to actor weight: self-reaction ignored, negative-karma non-admin ignored, zero-or-positive non-admin through 50 karma `-1`, non-admin above 50 karma `-2`, admin/group actor `-1`.
- Reactions sent on behalf of the group count as group-actor reputation reactions and use Telegram's `GroupAnonymousBot` service actor id for idempotency because Telegram does not expose the concrete anonymous admin.
- Admins may use `/carma +N` and `/carma -N` in reply to a Telegram user-authored message to manually adjust that user's group-local karma by the signed integer value. Admins may also use `/carma +N @username` and `/carma -N @username` without a reply when the username resolves from local bot data to a known Telegram user id in the current group. There is no product-level maximum for `N`.
- Group-local karma is keyed by `(telegram_chat_id, telegram_user_id)` in `GroupMemberState`.
- `ParticipantReputation` is deprecated legacy state and is not used for new karma, anti-spam, moderation, or quiz behavior.
- `/raiting` displays the top 30 group-local karma participants and the caller's own karma in the current allowed group. Admins can use the command at any karma. Ordinary users need more than 3 karma. Commands sent as the group omit the caller's own score. Ineligible requests receive no reply.
- `/karma` allows participants to look up their own score. Looking up another participant requires more than 3 karma for ordinary users in the current allowed group. Admins can look up any participant at any karma.
- `/raiting` also displays each listed participant's group-local knowledge crumbs next to karma, and displays the caller's own group-local knowledge crumbs when Telegram identifies the caller.
- The daily quiz runs once per UTC day per allowed group with conversation mode active. Its send time is randomly planned and stored for the day. Voting lasts 10 minutes.
- Admins may use `/victorina on|off` to enable or disable the scheduled daily quiz; `/victorina` without an argument toggles the current state. Admins may use `/ask` to start one quiz immediately. Admins may use `/victorinathematic <text>` to set the group thematic hint used for scheduled and manual quiz generation; without text it shows the current hint. Admins may use `/victorinavotetime <minutes>` to set a 1..300 minute group voting window; without minutes it shows the current value. Admins may use `/victorinapin on|off` to enable or disable active quiz message pinning; without an argument it shows the current value.
- Quiz questions have 2–3 answer options and exactly one correct answer. If no thematic hint is set, the question may be about any subject. When the quiz closes, the bot publishes the correct answer, the knowledge crumb text, and the usernames or display names of correct voters.
- A quiz participant may vote once while the quiz is active. Re-voting or changing the selected answer is rejected.
- If quiz pinning is enabled and the bot has Telegram pin permissions in the group, it pins the active quiz message and attempts to unpin it when the quiz closes. If quiz pinning is disabled, the bot does not attempt to pin new quiz messages. Pin/unpin failures do not fail the quiz.
- Group members may request a debate review with `/debate_summary`. The review publishes scores and claimable rewards. Explanations are addressed privately to members with nonnegative group karma. Quiz and discussion rewards share the same crumb counter.
- Correct quiz voters receive 1 group-local knowledge crumb in the group where the quiz runs. Every 10th knowledge crumb grants `+1` group-local karma in that group without consuming the crumb total.
- Admins may use `/mute` as a reply to a normal user-authored message. `/mute` without an argument means a 1-day mute with no karma change. `/mute Nh` mutes for `N` hours and `/mute Nd` mutes for `N` days, where `N` is a positive integer. Mutes longer than 1 day decrement the target user's group-local karma by the number of muted days, calculated as the ceiling of the total duration in days.
- User reputation influences reject self-influence for every identified user, including admins and manual `/carma`. Non-admin actors with negative group-local karma cannot influence others. Across recipients and thanks/reactions, each non-admin actor has two successful changes per rolling 30 minutes at karma 0..10, two per rolling 5 minutes at 11..30, and no quota above 30. Group admins (including `/carma`) and anonymous group/admin actors are exempt from frequency and negative-karma restrictions. Checks are persistent and atomic; system penalties and quiz rewards are exempt. Confirmations identify the recipient by username (display name/id fallback) and report the actual delta. Existing reaction weights and event idempotency remain in force.
- Anti-spam is active only in groups where `/startconv` has enabled conversation mode.
- Telegram admins are excluded from anti-spam checks; Telegram bot accounts
  that author normal group messages are checked for spam under the same rules
  as ordinary user accounts.
- Users with group-local karma `<= 0` have every message checked by the cheap spam classifier unless the trusted member skip applies.
- Users with group-local karma `> 0` are checked only when deterministic high-risk signals fire unless the trusted member skip applies.
- Trusted member skip fully skips spam review when `GroupMemberState.message_count > 5`, `now - GroupMemberState.first_seen_at > 3 days`, and `GroupMemberState.was_seen_in_spam == false`.
- Trusted member skip does not suppress deterministic profanity moderation for otherwise eligible messages.
- `GroupMemberState.was_seen_in_spam` becomes `true` only after confirmed spam: automatic delete-and-ban spam or spam vote resolved as spam.
- `GroupMemberState.was_seen_in_profanity` becomes `true` only after actionable deterministic profanity moderation.
- `GroupMemberState.is_privileged` is a reserved future donor flag with no current behavior or elevated permissions.
- Deterministic high-risk signals v1 are: `contains_url`, `contains_telegram_invite`, `repeated_same_text_by_author_within_10_min`, `contains_scam_keyword`, and `mostly_non_cyrillic_latin`.
- Spam thresholds are group settings: below `/voteforbanlevel` allows the message, from `/voteforbanlevel` through `/banlevel` starts community voting, and above `/banlevel` auto-spams for group-local karma `<= 0`.
- `/banlevel` must always be greater than `/voteforbanlevel`.
- Positive-karma users are never auto-banned from classifier output; suspicious or high-probability results go to voting.
- `/banreport off` disables the public auto-ban warning for future automatic spam bans in the group; `/banreport on` enables it again.
- Spam voting uses inline keyboard callbacks and expires after 2 hours without action.
- A vote from a Telegram group admin or from the group/sender_chat actor is privileged and immediately resolves the vote session according to that vote.
- Confirmed spam deletes the original message and permanently bans the author with Telegram `banChatMember`.
- A not-spam vote decision deletes the voting message and sends the visible apology: `приношу извинения что принял ваше сообщение за спам, я еще только учусь`.
- Reviewed message text is retained in audit for 90 days.

## L1.3 Product Decisions

- `/report` is a public group command used as a reply to the message being reported.
- `/report` may be initiated by normal Telegram users or by Telegram's `GroupAnonymousBot` actor when an anonymous admin sends the command on behalf of the group.
- `/report` must reject other bot actors as report initiators.
- `/report` may report only messages authored by normal Telegram users.
- `/report` must reject messages authored by Telegram admins, bots, anonymous admins, or channel-style group/sender_chat actors.
- `/report` starts the standard spam voting workflow for the replied-to message.
- `/report` does not run the cheap spam classifier and does not use or display a spam probability.
- The report initiator's vote is not counted when the vote session is created.
- A normal-user report initiator may later vote through the same inline keyboard as other eligible participants; an anonymous group-admin initiator is represented as the group actor until a concrete user votes.
- The manual-report voting message names the report initiator instead of displaying a spam probability; for anonymous group-admin reports, it names the group.
- Privileged-vote diagnostics, including the exact admin or group actor that closed a vote, are not required as durable `SpamVoteSession` state when the final status and resolution action are persisted.

## L1.2 Product Decisions

- Assistant-call caps are active only in groups where `/startconv` has enabled conversation mode.
- Counted assistant calls are direct replies to the bot and group messages containing the literal name trigger `бригадир`.
- Regular non-trigger group messages, commands, spam-vote callbacks, and inactivity responses do not count toward the cap.
- The cap is scoped to `(telegram_chat_id, telegram_user_id)`.
- The cap threshold is exceeded after more than the group's configured assistant-call cap in the previous 2 hours; the default cap is 10.
- The assistant call that exceeds the threshold is not sent to the LLM.
- After the cap is exceeded, the participant is locked out from assistant responses in that group until the next UTC calendar day.
- At the start of a new UTC calendar day, all assistant-call counters and lockouts reset for all users.
- The effective count window is truncated at the start of the current calendar day, even if that is later than `now - 2 hours`.
- During lockout, counted assistant calls from the participant are suppressed without calling the LLM.
- If `redirection_group` is configured, the visible suppression reply may direct the participant to that group.
- If `redirection_group` is not configured, the visible suppression reply is exactly `об этом можем поговорить завтра`.

## L1.4 Product Decisions

- Profanity moderation is active only in groups where `/startconv` has enabled conversation mode.
- Telegram admins, bots, anonymous admins, and sender_chat/group-authored messages are excluded from profanity moderation actions.
- The cheap anti-spam classifier may return profanity diagnostics for text messages it reviews, but classifier profanity is not the source of authority for moderation action.
- Profanity includes direct obscene language and obfuscated forms intended to avoid simple keyword detection.
- Group admins may control profanity moderation actions with `/censure on|off`; absence of the setting means `on`.
- A profanity action requires censure enabled and actionable deterministic antimat/profanity detection.
- An eligible profanity action mutes the author for 24 hours with Telegram `restrictChatMember`.
- The same profanity action decrements the author's group-local karma by `-1`.
- The original message is not deleted by the profanity action.
- The bot sends a polite public warning and includes the configured group rules URL when present.
- Group admins may configure the rules URL with `/rulesurl <url>`.
- Missing mute permissions are recorded as moderation action failures; they do not delete the message, start spam voting, or ban the author.
- Admin reply `/mute` is separate from classifier-driven profanity moderation. It applies a Telegram mute to the replied normal user and never deletes the original message. Admins, bots, anonymous admins, and sender_chat/group-authored messages are not valid `/mute` targets.

## Multi-agent conversation answers

`conversation_assistant` supports admin-controlled `/multiagent [on|off]` in
allowed groups. Persist `GroupControlProfile.multi_agent_enabled`, default
false. Direct replies/name calls compare OpenAI and DeepSeek answers; votes are
informational and process-local. Provider selection, missing-key behavior,
callback validation and acceptance follow `spec/policies/multi-agent-policy.md`.

New questions are compact, test understanding and logic, and have exactly one correct answer among 2–3 concise, equally plausible options. Avoid trivia, filler and obvious distractors. Explanations contain at most two substantive sentences. Persisted 4–5 option quizzes remain readable, votable and closable. New payloads enforce 300/80/300 character limits for question/option/explanation without truncation.

## Source work

Natural-language Codex source requests extend direct conversation without changing the ordinary history window. The [source work policy](policies/source-work-policy.md) defines group eligibility, session status and owner-authorized local releases.
