# Client Access Policy

## Scope

This policy defines who may authorize Telegram groups for bot operation.

It applies before conversation assistant responses, reputation processing,
anti-spam review, spam voting, profanity moderation, and mutating group-control
commands are allowed to run in a Telegram group.

## Owner User Allowlist

Only Telegram users in the bot-owner allowlist may use `/addclientgroup`.

The initial owner allowlist contains Telegram user ids `5281851429` and
`242849534`.

Group admin status is not enough to authorize a new client group. A Telegram
group admin may configure the bot only after a bot owner has allowed that group.

## Allowed Client Groups

`/addclientgroup <group_id>` adds one Telegram group id to the allowed client
group list.

The command may be sent from any chat where the bot can receive the command,
including a private chat with the owner.

When processing `/addclientgroup`, the bot should attempt to read Telegram chat
metadata for the target group. If metadata is available, the visible success
reply should name the group. If metadata is unavailable, the group id may be
used as the fallback display name; the authorization may still be stored so the
owner can allow a group before adding the bot to it.

Conversation, reputation, anti-spam, spam-vote, profanity moderation, and mutating group-control
behaviour must not run in non-allowed groups.

Informational commands such as `/about` and administrator-only `/help` may
be available outside allowed groups because they do not activate paid or
safety-sensitive bot behaviour.
