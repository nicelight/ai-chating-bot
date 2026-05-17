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
- a correct daily quiz vote that reaches a 10-crumb boundary;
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

Self-reaction rejection has highest precedence for concrete Telegram users. Admin and group-actor weights apply before ordinary actor-karma thresholds.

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
crumbs remain stored as a total counter.

`/carma +N` and `/carma -N` without a username require a reply to the target user's message.

`/carma +N @username` and `/carma -N @username` do not require a reply, but must resolve `@username` from local bot data to a Telegram user id. Telegram Bot API username search is not a product requirement; if the username is unknown locally, the command must be rejected with guidance to use the reply form.

`/carma` has no product-level maximum for `N`; the command payload must still start with a non-zero signed integer.

Karma is group-local by `(telegram_chat_id, telegram_user_id)`.

`GroupMemberState.is_privileged` is reserved for a future donor flag. It grants
no current behavior, no anti-spam bypass, no moderation bypass, no extra karma
weight, and no elevated permissions.

Self-thanks are allowed in v1: if the actor replies to their own message with a dictionary thank-you phrase, the event changes their own group-local karma.

Self-reactions are ignored and must not change karma.

If the replied-to or reacted-to message has no normal Telegram user author, no reputation event is produced.

Reply-form `/carma` may target only messages authored by Telegram user actors. Messages authored by bots or sender_chat/group actors must be rejected and must not change karma. The target author's admin status is not a rejection criterion for `/carma`.

Telegram reactions made on behalf of the group are accepted as group-actor
reaction signals. Telegram does not expose the concrete anonymous admin behind
that reaction, so the group reaction uses Telegram's `GroupAnonymousBot` service
actor id for idempotency and audit event actor fields.

Anti-farming limits are intentionally out of scope in v1. The required guard is idempotency: the same Telegram reply message must not produce more than one karma increment, the same user's or group actor's same reaction signal to the same Telegram message must not produce more than one karma change, and the same `/carma` command message must not produce more than one manual adjustment. The same `/mute` command message must not produce more than one mute-related karma decrement.

Spam and not-spam decisions do not change karma. Profanity moderation is a
separate moderation signal and may decrement karma even when the spam verdict is
allowed, starts voting, or later resolves separately.

## Public Rating

The public `/raiting` command shows the 30 participants with the highest
group-local karma in the current group and the caller's own current group-local
karma.
For each displayed participant, `/raiting` also shows group-local knowledge
crumbs for the current group.

The command is read-only and does not require admin rights.
