# Anti-Spam Policy

## Scope

This policy defines cheap-model spam review, deterministic high-risk escalation, community voting, severe actions, and audit retention for Telegram groups.

## Activation

Anti-spam runs only in Telegram groups where conversation mode is active through `/startconv`.

Telegram admins are excluded from anti-spam checks.

Telegram bot accounts that author normal group messages are eligible for
anti-spam checks and actions under the same karma, trusted-member, classifier,
voting, delete, and ban rules as normal Telegram user accounts. The runtime
must keep bot authorship visible in audit eligibility fields, but `is_bot` must
not by itself skip spam review.

Messages without a normal Telegram user author, such as anonymous admin messages or channel-style `sender_chat` posts, are not eligible for anti-spam actions in v1. They may be recorded as skipped with a non-user-author reason, but they must not start voting or trigger bans.

## Model Configuration

Anti-spam uses `OPENAI_SPAM_MODEL` for cheap classification, defaulting to `gpt-6-luna`.

Missing or blank `OPENAI_SPAM_MODEL` uses `gpt-6-luna`, independently of the main conversation model. See `spec/policies/llm-provider-policy.md`.

The classifier result must include a spam probability in the range `0..1`.

The same model response may include profanity assessment fields. Profanity
assessment and actions are governed by `spec/policies/moderation-policy.md` and
must not change the spam threshold rules in this policy.

## Eligibility

Spam eligibility uses the author's canonical `GroupMemberState` for the current
group.

The trusted member gate is evaluated before routine spam review. Spam review is
fully skipped when all of the following are true for the author's
`GroupMemberState`:

- `message_count > 5`;
- `now - first_seen_at > 3 days`;
- `was_seen_in_spam == false`.

When the trusted member gate matches, no cheap spam classifier call is made, no
spam vote is started, and no spam delete/ban action is applied for that
message. Deterministic profanity moderation remains governed by
`spec/policies/moderation-policy.md` and still runs for eligible messages even
when spam review is skipped by the trusted member gate.

For users with group-local karma `<= 0` who do not match the trusted member
gate, every text message is sent to the cheap spam classifier.

For users with group-local karma `> 0` who do not match the trusted member
gate, messages are not checked unless at least one deterministic high-risk
signal is present.

Deterministic high-risk signals v1:

- `contains_url`
- `contains_telegram_invite`
- `repeated_same_text_by_author_within_10_min`
- `contains_scam_keyword`
- `mostly_non_cyrillic_latin`

`mostly_non_cyrillic_latin` means that more visible characters in the message are alphabetic characters outside Cyrillic and Latin ranges than valid characters. Latin letters, Cyrillic letters, digits, punctuation, symbols, and emoji are valid for this signal. Whitespace is ignored.

When this signal is present, the runtime assigns `spam_probability: 0.95` through a local deterministic policy result and must not call the cheap spam classifier for that message. The existing threshold rules still decide whether the result allows, starts voting, or auto-bans.

Scam keyword v1:

- `airdrop`
- `giveaway`
- `free money`
- `казино`
- `ставки`
- `заработок`
- `подработка`
- `пишите в лс`
- `инвестиции`
- `доход`
- `крипта`
- `быстрый заработок`

## Thresholds

Thresholds are group settings. Admins may set the community voting threshold with `/voteforbanlevel <percent>` and the automatic ban threshold with `/banlevel <percent>`. The automatic ban percent must always be greater than the voting percent.

For users with group-local karma `<= 0`:

- `spam_probability < vote_threshold`: allow, no public warning.
- `vote_threshold <= spam_probability <= auto_ban_threshold`: publish warning and start community voting.
- `spam_probability > auto_ban_threshold`: delete the message and permanently ban the author with Telegram `banChatMember`; publish the auto-ban warning only when public ban reports are enabled for the group.

For users with group-local karma `> 0` and a deterministic high-risk signal:

- `spam_probability < vote_threshold`: allow, no public warning.
- `spam_probability >= vote_threshold`: publish warning and start community voting.
- Auto-ban is never applied directly from classifier output.

`GroupMemberState.was_seen_in_spam` is set to `true` only after confirmed spam:
the automatic delete-and-ban spam branch succeeds or a spam vote resolves as
spam. It must not be set for `needs_vote`, classifier probability alone,
manual report creation, or skipped review.

In the single-process runtime, starting spam voting, processing a vote, and
background resolution are serialized through one shared lock. Each operation
reads its state after acquiring the lock and keeps it through Telegram actions
and final persistence. This prevents an older snapshot from overwriting a newer
verdict. Other voting operations may wait for slow Telegram actions; parallel
voting throughput is not a requirement for this implementation.

`GroupMemberState.is_privileged` is a reserved future donor flag. It grants no
current anti-spam skip, no voting privilege, no admin status, and no elevated
permissions.

## Manual Reports

`/report` starts the standard spam voting workflow for the replied-to message.

`/report` may be initiated by a normal Telegram user or by Telegram's
`GroupAnonymousBot` actor when an anonymous admin sends the command on behalf of
the group. Other bot actors must be rejected as report initiators.

`/report` may report only messages authored by Telegram user accounts, including bot accounts. Messages authored by Telegram admins, anonymous admins, or channel-style group/sender_chat actors must be rejected and must not start voting.

The report command does not run the cheap spam classifier and does not use or display a spam probability.

The report initiator's vote is not counted when the vote session is created. A normal-user report initiator may later vote through the same inline keyboard as other eligible participants. An anonymous group-admin initiator is represented as the group actor until a concrete user votes through Telegram.

## Public Messages

Public anti-spam messages name the message author and spam probability, but must not quote the reviewed message text.

Manual report voting messages name the report initiator instead of showing a spam probability. For anonymous group-admin reports, the initiator name is the group title.

The admin command `/banreport off` disables the public auto-ban warning for future automatic spam bans in the group.

The admin command `/banreport on` enables the public auto-ban warning again.

The ban report setting affects only the auto-ban warning for the group-local low-karma `spam_probability > auto_ban_threshold` branch. It does not disable message deletion, permanent bans, voting warnings, missing-permission warnings, not-spam apologies, or audit records.

Display name preference:

1. `@username`
2. `full_name`
3. `telegram_user_id`

Voting warning:

```text
Сообщение пользователя {display_name} похоже на спам. Вероятность: {probability}%.
Подтвердите: это спам?
```

Manual report voting warning:

```text
Пользователь {reporter_display_name} пожаловался на сообщение пользователя {display_name}.
Подтвердите: это спам?
```

Manual report voting warning for anonymous group-admin reports:

```text
Группа {group_display_name} пожаловалась на сообщение пользователя {display_name}.
Подтвердите: это спам?
```

Auto-ban warning:

```text
Пользователь {display_name} забанен за спам. Сообщение удалено. Вероятность: {probability}%.
```

Missing permission warning:

```text
Сообщение пользователя {display_name} похоже на спам. Вероятность: {probability}%.
Не могу применить действие: недостаточно прав.
```

Not-spam voting apology:

```text
приношу извинения что принял ваше сообщение за спам, я еще только учусь
```

## Voting

Voting uses an inline keyboard with `Спам` and `Не спам`.

All group participants may vote except the author of the reviewed message. One Telegram user has one active vote per vote session and may change that vote while the session remains active.

A vote from a Telegram group admin or from the group/sender_chat actor is privileged. The first privileged vote immediately resolves the vote session according to that choice:

- privileged `Спам`: resolve as spam;
- privileged `Не спам`: resolve as not spam.

After a privileged vote resolves the session, later votes are rejected as closed-session votes.

The durable vote session must preserve the final status and resolution action. It may omit privileged-vote diagnostic metadata, such as which admin or group actor cast the final vote, when that metadata is not needed for runtime action application.

Voting is checked once per minute.

Voting expires after 2 hours if no decision threshold is reached. On expiration, the voting message is deleted and no action is applied to the original message or author.

Decision thresholds:

- Not spam: `not_spam_votes > 3` and `spam_votes <= not_spam_votes - 3`.
- Spam: `spam_votes > 2` and `spam_votes >= not_spam_votes + 3`.

Not-spam decision:

- delete the voting message;
- send the apology message;
- do not change author karma.

Spam decision:

- delete the voting message;
- delete the original message;
- permanently ban the author with Telegram `banChatMember`;
- do not change author karma.

Privileged vote decisions use the same not-spam and spam resolution actions as threshold-based decisions.

## Telegram Permission Failures

If a spam decision requires deleting a message or banning a user, but the bot lacks permission, the bot publishes a missing-permission warning and records the failed action in audit.

The runtime does not automatically retry and does not replace the action with community voting.

If the original message was already deleted when a spam action runs, deletion is treated as already satisfied and the ban may still proceed. Other Telegram provider failures should be recorded as provider failures and must not be silently treated as success.

## Audit Retention

Reviewed message text is stored for audit.

Audit records are retained for 90 days. Public bot messages must not quote the reviewed message text.
