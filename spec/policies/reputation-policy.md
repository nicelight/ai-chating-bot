# Reputation Policy

## Scope

This policy defines the first participant reputation capability for Telegram groups.

## Activation

Reputation events are processed only in Telegram groups where conversation mode is active through `/startconv`.

## Rating Source

The v1 rating sources are:

- a reply message that expresses thanks to the author of the replied-to message;
- a standalone thumbs-up reply text to a message;
- a newly added Telegram thumbs-up reaction to a known message author;
- a newly added Telegram thumbs-down reaction to a known message author.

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

One processed thank-you reply or thumbs-up reaction increments the target message author's global karma by `+1`.

One processed thumbs-down reaction decrements the target message author's global karma by `-1`.

Karma is global by `telegram_user_id`, not scoped to a group.

Self-thanks and self-reactions are allowed in v1: if the actor replies to their own message with a dictionary thank-you phrase or reacts to their own message with a supported reaction, the event changes their own global karma.

If the replied-to or reacted-to message has no normal Telegram user author, no reputation event is produced.

Anti-farming limits are intentionally out of scope in v1. The required guard is idempotency: the same Telegram reply message must not produce more than one karma increment, and the same user's same reaction signal to the same Telegram message must not produce more than one karma change.

Spam and not-spam decisions do not change karma.

## Public Rating

The public `/raiting` command shows the 30 participants with the highest global karma and the caller's own current karma.

The command is read-only and does not require admin rights.
