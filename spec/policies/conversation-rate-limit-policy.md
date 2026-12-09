# Conversation Rate Limit Policy

## Scope

This policy defines the participant-facing assistant-call cap for group conversations.
It applies only when conversation mode is active for a Telegram group.

## Counted Assistant Calls

An assistant call is counted when a non-bot participant sends either:

- a direct reply to a message authored by the bot;
- a group message containing the configured literal name trigger `бригадир`;
- an admitted continuation of an active source discussion.

Regular group messages outside those cases, inactivity-triggered responses, commands, spam-vote callbacks and reputation-only thank-you signals are outside this quota. Messages sent on behalf of the current group are exempt from the per-user quota, including direct replies and source continuations.

## Sliding Window

The cap window is per `(telegram_chat_id, telegram_user_id)`.

- Window duration: 2 hours.
- Threshold: more than the group's configured `replies_cap` assistant calls within the window. The default threshold is 10.
- The assistant call that exceeds the threshold must not be sent to the LLM.
- The effective window starts at `max(now - 2 hours, start of the current calendar day)` because the calendar-day reset truncates the sliding window at midnight.

## Lockout

When a participant exceeds the cap, the bot creates a lockout for that participant in the source group.

- Lockout scope: the same `(telegram_chat_id, telegram_user_id)`.
- Lockout duration: until the next UTC calendar day.
- During lockout, direct replies to the bot and name-trigger messages from that participant must not produce an LLM response.
- The lockout state must survive bot restarts.
- At the start of a new UTC calendar day, all assistant-call counters and lockouts reset for all users.

## Visible Replies

When the cap is exceeded or an active lockout suppresses an assistant call:

- if the source group has a configured redirection group, the bot may send a visible reply directing the participant there;
- if the source group has no configured redirection group, the bot sends exactly: `об этом можем поговорить завтра`.

The configured redirection group is optional. Absence of this setting is a first-class state, not an implicit fallback group.
