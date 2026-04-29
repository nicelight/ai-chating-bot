# Anti-Spam Policy

## Scope

This policy defines cheap-model spam review, deterministic high-risk escalation, community voting, severe actions, and audit retention for Telegram groups.

## Activation

Anti-spam runs only in Telegram groups where conversation mode is active through `/startconv`.

Telegram admins and bots are excluded from anti-spam checks.

Messages without a normal Telegram user author, such as anonymous admin messages or channel-style `sender_chat` posts, are not eligible for anti-spam actions in v1. They may be recorded as skipped with a non-user-author reason, but they must not start voting or trigger bans.

## Model Configuration

Anti-spam uses `VOIDAI_SPAM_MODEL` for cheap classification.

If `VOIDAI_SPAM_MODEL` is not configured, the runtime may fall back to `VOIDAI_MODEL` and should log a warning.

The classifier result must include a spam probability in the range `0..1`.

## Eligibility

For users with global karma `<= 0`, every text message is sent to the cheap spam classifier.

For users with global karma `> 0`, messages are not checked unless at least one deterministic high-risk signal is present.

Deterministic high-risk signals v1:

- `contains_url`
- `contains_telegram_invite`
- `repeated_same_text_by_author_within_10_min`
- `contains_scam_keyword`

Scam keyword v1:

- `airdrop`
- `giveaway`
- `free money`
- `казино`
- `ставки`
- `заработок`
- `инвестиции`
- `доход`
- `крипта`
- `быстрый заработок`

## Thresholds

For users with global karma `<= 0`:

- `spam_probability < 0.4`: allow, no public warning.
- `0.4 <= spam_probability <= 0.8`: publish warning and start community voting.
- `spam_probability > 0.8`: publish warning, delete the message, and permanently ban the author with Telegram `banChatMember`.

For users with global karma `> 0` and a deterministic high-risk signal:

- `spam_probability < 0.4`: allow, no public warning.
- `spam_probability >= 0.4`: publish warning and start community voting.
- Auto-ban is never applied directly from classifier output.

## Public Messages

Public anti-spam messages name the message author and spam probability, but must not quote the reviewed message text.

Display name preference:

1. `@username`
2. `full_name`
3. `telegram_user_id`

Voting warning:

```text
Сообщение пользователя {display_name} похоже на спам. Вероятность: {probability}%.
Подтвердите: это спам?
```

Auto-ban warning:

```text
Сообщение пользователя {display_name} определено как спам. Вероятность: {probability}%.
Пользователь заблокирован, сообщение удалено.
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

All group participants may vote except the author of the reviewed message. One Telegram user has one active vote per vote session and may change that vote.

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

## Telegram Permission Failures

If a spam decision requires deleting a message or banning a user, but the bot lacks permission, the bot publishes a missing-permission warning and records the failed action in audit.

The runtime does not automatically retry and does not replace the action with community voting.

If the original message was already deleted when a spam action runs, deletion is treated as already satisfied and the ban may still proceed. Other Telegram provider failures should be recorded as provider failures and must not be silently treated as success.

## Audit Retention

Reviewed message text is stored for audit.

Audit records are retained for 90 days. Public bot messages must not quote the reviewed message text.
