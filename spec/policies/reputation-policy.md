# Reputation Policy

## Scope

This policy defines the canonical participant reputation capability for Telegram groups.

Current reputation state is group-local and stored in `GroupMemberState` by
`(telegram_chat_id, telegram_user_id)`. `ParticipantReputation` is a deprecated
legacy artifact and must not be used for new reputation behavior.

## Activation

Reputation events are processed only in Telegram groups where conversation mode is active through `/startconv`.

## Rating Source

The v1 rating sources are:

- a reply message that expresses thanks to the author of the replied-to message;
- a standalone thumbs-up reply text to a message;
- a newly added Telegram thumbs-up reaction to a known message author;
- a newly added Telegram thumbs-down reaction to a known message author;
- an admin `/carma +N` or `/carma -N` command sent in reply to the target user's message;
- an admin `/carma +N @username` or `/carma -N @username` command when the username can be resolved to a locally known Telegram user id;
- an admin `/mute` reply command whose duration is longer than 1 day;
- a correct daily quiz vote or a claimed debate reward crossing a shared 10-crumb boundary;
- a profanity moderation penalty defined by `spec/policies/moderation-policy.md`.

## Thank-You Dictionary

A reply is treated as a thank-you signal when its normalized text is a short gratitude phrase from this dictionary:

- `спасибо`
- `спс`
- `благодарю`
- `спасибо большое`
- `спасибо тебе`
- `thanks`
- `thank you`
- `thx`
- `thumbs_up`

Long or ambiguous phrases are not model-classified in v1. If the normalized reply does not match a dictionary entry or contain a dictionary phrase as allowed by `spec/policies/reputation-normalization-policy.md`, no reputation event is produced.

## Karma Rule

One processed thank-you reply increments the target message author's
group-local karma by `+1` in the group where the reply was sent.

Reaction-based karma depends on the reaction actor's group-local state in the
same group and on the reaction signal:

| Actor condition | Thumbs-up reaction | Thumbs-down reaction |
| --- | ---: | ---: |
| Same concrete user as the target message author | ignored | ignored |
| Non-admin actor with group-local karma `< 0` | ignored | ignored |
| Non-admin actor with group-local karma `0` | ignored | `-1` |
| Non-admin actor with group-local karma `1..50` | `+1` | `-1` |
| Non-admin actor with group-local karma `> 50` | `+2` | `-2` |
| Group admin actor | `+3` | `-1` |
| Group actor / anonymous admin actor | `+3` | `-1` |

Self-influence rejection has highest precedence for identified Telegram users, including admins. Admins and anonymous group/admin actors are exempt from negative-karma restrictions and frequency quotas. Existing reaction weights remain unchanged.

An admin `/carma +N` command increments the target user's group-local karma by
`N` in the current group.

An admin `/carma -N` command decrements the target user's group-local karma by
`N` in the current group.

A profanity moderation penalty decrements the target user's group-local karma by
`1` in the group where the moderation action is applied.

An admin `/mute` reply command decrements the target user's group-local karma only
when the mute duration is longer than 1 day. The decrement equals the number of
muted days, calculated as the ceiling of the total duration in days. `/mute`
without arguments is treated as `/mute 1d` and does not change karma.

Daily quiz knowledge crumbs are group-local by `(telegram_chat_id,
telegram_user_id)`. Each correct quiz vote grants 1 crumb in the group where
the quiz runs. Every 10th crumb increments that group's local karma by `+1`;
claimed debate rewards use the same total counter and conversion. Balances shown to participants are the remainder modulo 10. See `spec/policies/debate-summary-policy.md`.

`/carma +N` and `/carma -N` without a username require a reply to the target user's message.

`/carma +N @username` and `/carma -N @username` do not require a reply, but must resolve `@username` from local bot data to a Telegram user id. Telegram Bot API username search is not a product requirement; if the username is unknown locally, the command must be rejected with guidance to use the reply form.

`/carma` has no product-level maximum for `N`; the command payload must still start with a non-zero signed integer.

Karma is group-local by `(telegram_chat_id, telegram_user_id)`.

`GroupMemberState.is_privileged` is reserved for a future donor flag. It grants
no current behavior, no anti-spam bypass, no moderation bypass, no extra karma
weight, and no elevated permissions.

Self-influence is forbidden: a concrete user cannot change their own karma through a thank-you reply, reaction, or manual `/carma` command, regardless of admin status.

Self-reactions are ignored and must not change karma.

If the replied-to or reacted-to message has no normal Telegram user author, no reputation event is produced.

Reply-form `/carma` may target only messages authored by Telegram user actors. Messages authored by bots or sender_chat/group actors must be rejected and must not change karma. The target author's admin status is not a rejection criterion for `/carma`.

Telegram reactions made on behalf of the group are accepted as group-actor
reaction signals. Telegram does not expose the concrete anonymous admin behind
that reaction, so the group reaction uses Telegram's `GroupAnonymousBot` service
actor id for idempotency and audit event actor fields.

Idempotency remains required in addition to the influence quota: the same Telegram reply message must not produce more than one karma increment, the same user's or group actor's same reaction signal to the same Telegram message must not produce more than one karma change, and the same `/carma` command message must not produce more than one manual adjustment. The same `/mute` command message must not produce more than one mute-related karma decrement.

Spam and not-spam decisions do not change karma. Profanity moderation is a
separate moderation signal and may decrement karma even when the spam verdict is
allowed, starts voting, or later resolves separately.

## Rating and Karma Lookups

The `/raiting` command shows the 30 participants with the highest group-local
karma in the current allowed group. It shows the caller's own karma and knowledge
crumbs when the caller is identifiable. Ordinary users need more than 3 karma
to use the command. Ineligible requests receive no reply. Each listed participant
also has their group-local knowledge crumbs displayed.

The `/karma` command shows a participant's karma in the current allowed group,
using either a reply to a user-authored message or `/karma @username`. An explicit
username takes precedence. The bot accepts the caller's current username
directly. Other usernames must resolve from local bot data to a current group
member whose Telegram username still matches. If the username cannot be verified,
the bot prompts the caller to use the reply form. An absent karma record is
displayed as zero. Ordinary users can look up their own score at any karma and
need more than 3 karma to look up another participant.

Group administrators and creators can use both commands at any karma, including
when sending as the current group. Their replies are visible to the whole group.
Replies to ordinary users are visible only to the requesting user. Bots and
messages sent on behalf of another chat are unsupported. Both commands are
read-only.

## Influence Quota and Confirmations

For non-admin thank-you replies and supported reactions, use the actor's current
group-local karma at the time of processing. A non-admin user with negative
karma cannot influence anyone's karma. The following rolling quotas combine
successful changes across all recipients and both methods within the same group:

| Actor karma | Maximum successful changes |
| --- | --- |
| `0..10` | 2 in the preceding 30 minutes |
| `11..30` | 2 in the preceding 5 minutes |
| `>30` | unlimited |

Group admins, including manual `/carma` commands, and anonymous group/admin
reaction actors are exempt from both frequency quotas and negative-karma
restrictions. Admin status does not exempt an identified user from the ban on
changing their own karma. Telegram does not expose the concrete admin behind a
group reaction, so no self-identity claim can be made for that anonymous signal.

Each successful event consumes one allowance regardless of its signed magnitude.
Rejected, duplicate and zero-delta attempts consume none. Events exactly at the
window's lower bound have expired. The check and successful event insertion must
be atomic and persistent across restarts; concurrent attempts cannot exceed the
quota. Limits in one group do not consume allowances in another group. System
moderation penalties, mute penalties and quiz rewards are outside this quota and
self-influence rule because they are not ordinary user reputation signals.

A public confirmation for a successful karma change names its recipient using
`@username` when known, otherwise their display name or Telegram user id. It
reports the actual signed change and current karma when available. A rejected
attempt must not announce a successful change.
