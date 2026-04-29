# Reputation Policy

## Scope

This policy defines the first participant reputation capability for Telegram groups.

## Activation

Reputation events are processed only in Telegram groups where conversation mode is active through `/startconv`.

## Rating Source

Telegram reactions are not used.

The only v1 rating source is a reply message that expresses thanks to the author of the replied-to message.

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

Long or ambiguous phrases are not model-classified in v1. If the normalized reply does not match the dictionary, no reputation event is produced.

## Karma Rule

One processed thank-you reply increments the replied-to message author's global karma by `+1`.

Karma is global by `telegram_user_id`, not scoped to a group.

Self-thanks are allowed in v1: if the thanking user replies to their own message with a dictionary thank-you phrase, the event increments their own global karma.

If the replied-to message has no normal Telegram user author, no reputation event is produced.

Anti-farming limits are intentionally out of scope in v1. The only required guard is idempotency: the same Telegram reply message must not produce more than one karma increment.

Spam and not-spam decisions do not change karma.
