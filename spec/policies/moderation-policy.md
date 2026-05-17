# Moderation Policy

## Scope

This policy defines the first narrow moderation rule for Telegram groups:
deterministic profanity and obfuscated profanity detection for eligible text
messages.

The profanity rule is a moderation rule, not a spam rule. It may retain cheap
classifier profanity diagnostics when the classifier is called, but runtime
policy must map deterministic profanity signals to moderation and reputation
actions separately from spam thresholds.

This policy also defines the admin reply `/mute` command. Manual admin mutes
are moderation actions, not spam decisions, and do not require a classifier
signal.

## Activation

Profanity moderation runs only in Telegram groups where conversation mode is
active through `/startconv`.

Telegram admins and bots are excluded from profanity moderation actions.

Messages without a normal Telegram user author, such as anonymous admin messages
or channel-style `sender_chat` posts, are not eligible for profanity moderation
actions in v1.

## Group Setting

Group admins may enable or disable profanity moderation actions through
`/censure on|off`.

Profanity moderation actions are enabled by default. Absence of the stored
setting means `/censure on`.

When `/censure off` is active, the classifier may still retain profanity
assessment fields for audit, but the bot must not mute the author, decrement
karma, or publish a profanity warning for profanity alone.

## Rules Message

Group admins may configure a Telegram message URL for group rules through
`/rulesurl <url>`.

The configured rules URL is stored in the group control profile as
`moderation_rules_message_url`.

If no rules URL is configured, profanity moderation still applies. The public
warning omits the rules link instead of failing the moderation action.

## Model Signal

Profanity moderation authority comes from deterministic antimat/profanity
detection, not from the cheap spam classifier.

When a text message is sent to the cheap anti-spam classifier, the classifier
may return profanity diagnostics according to
`spec/policies/model-output-policy.md`. Those diagnostics may be retained in
audit, but they are not required for moderation action and must not be the
source of authority for a mute, warning, or karma penalty.

Deterministic antimat/profanity detection runs for eligible text messages even
when spam review is skipped by the trusted member gate in
`spec/policies/anti-spam-policy.md`.

Profanity includes direct obscene language and obfuscated forms intended to
avoid simple keyword detection.

A profanity action is eligible when all of the following are true:

- group censure is enabled;
- deterministic antimat/profanity detection finds actionable direct or
  obfuscated profanity;
- the message author is eligible under this policy.

Classifier-only profanity signals and non-actionable deterministic diagnostics
may be retained for audit but must not mute a participant or change karma.

## Action

For an eligible profanity action, the bot must:

- mute the author for 24 hours with Telegram `restrictChatMember`;
- decrement the author's group-local karma by `-1`;
- send a polite public warning;
- keep the original message visible.

The profanity action must not delete the original message.

The 24-hour mute is calculated from the moderation decision time.

The karma decrement uses the canonical `GroupMemberState` keyed by
`(telegram_chat_id, telegram_user_id)`.

`GroupMemberState.was_seen_in_profanity` is set to `true` only after actionable
deterministic profanity moderation. It must not be set for classifier profanity
diagnostics alone.

`GroupMemberState.is_privileged` is a reserved future donor flag. It grants no
current moderation bypass, no mute immunity, and no elevated permissions.

## Admin Manual Mute

Group admins may use `/mute` only as a reply to a normal user-authored message.
The command is available only in allowed group or supergroup chats.

Accepted forms:

- `/mute` means `/mute 1d`;
- `/mute Nh` mutes for `N` hours;
- `/mute Nd` mutes for `N` days.

`N` must be a positive integer. Other units and compound durations are rejected.

Manual `/mute` targets must be normal Telegram users. Messages authored by bots,
Telegram admins, anonymous admins, or sender_chat/group actors must be rejected.

The mute is applied with Telegram `restrictChatMember` until the requested
duration expires. The original replied-to message is not deleted.

`/mute` without an argument applies a 1-day mute and does not change karma.
Manual mutes longer than 1 day decrement the target user's group-local karma by the
number of muted days, calculated as `ceil(duration_seconds / 86400)`. For
example, `/mute 2d` decrements karma by `-2`, and `/mute 25h` also decrements
karma by `-2`.

The karma decrement is applied only after Telegram accepts the mute or reports
that the restriction is already satisfied. Missing mute permissions or provider
errors must not change karma.

## Interaction With Spam Decisions

Spam decisions and profanity moderation are evaluated independently from the
same reviewed message.

If the same message also starts spam voting, or if spam review is skipped by the
trusted member gate, the deterministic profanity mute and karma
decrement may still be applied immediately.

If the same message also triggers an automatic spam ban, the permanent ban is
the Telegram restriction action. The profanity karma decrement may still be
recorded, but the bot should not send a duplicate profanity warning when an
auto-ban warning is already sent.

If a later spam vote resolves as spam, the spam resolution may delete the
original message and ban the author according to `spec/policies/anti-spam-policy.md`.
That later spam action does not change the earlier profanity rule that the
profanity action itself does not delete messages.

## Public Messages

Public profanity moderation messages name the author but must not quote the
reviewed message text.

Profanity warning when a rules URL is configured:

```text
{display_name}, я ограничил отправку сообщений на 24 часа из-за ненормативной лексики.

У нас так не принято: придерживаемся спокойной и уважительной культуры общения.
Правила группы: {rules_url}
```

Profanity warning when no rules URL is configured:

```text
{display_name}, я ограничил отправку сообщений на 24 часа из-за ненормативной лексики.

У нас так не принято: придерживаемся спокойной и уважительной культуры общения.
```

Missing permission warning:

```text
{display_name}, сообщение нарушает правило уважительного общения, но я не могу выдать мут: недостаточно прав.
```

Manual `/mute` success without karma penalty:

```text
пользователь сможет писать в чат через 1 день.
```

Manual `/mute` success with karma penalty:

```text
пользователь сможет писать в чат через N дней. Теперь его рейтинг R
```

## Telegram Permission Failures

If the bot lacks permission to restrict the author, it must record the failed
mute action in audit.

Missing mute permission must not cause message deletion, spam voting, or a ban.

The karma decrement may still be applied when the profanity signal is valid,
even if the Telegram mute action fails.

## Audit

The profanity assessment is retained with the spam review audit record for the
same 90-day retention period.

Telegram-visible moderation actions are recorded as `ModerationActionEvent`.

The karma decrement is recorded as a `ReputationEvent` with
`event_type: profanity_penalty_applied`, `karma_delta: -1`, and
`outcome: karma_decremented`.
