# Bot Command Interface Contract

> Legacy/reference notice: this file is retained as a historical command reference from the current implementation. The canonical Telegram commands/messages API is `spec/api/telegram-interface.yaml`, with shared errors in `spec/errors/errors.yaml` and related L1 scope in `spec/l1-scope.md`. If this file conflicts with those canonical artifacts, the canonical artifacts win.

**Version**: 1.0
**Source**: `src/handlers/conversation/commands.py`

## Overview
This document defines the public command interface exposed by the Telegram bot. All commands are strictly typed and permission-gated.

## Permissions
*   **Admin**: User must be a `creator` or `administrator` in the chat.
*   **Group Only**: Commands work only in `group` or `supergroup` chat types.

## Commands

| Command | Arguments | Permission | Description | Response (Success) | Response (Error) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `/startconv` | None | Admin | Enable conversation mode. | "Conversation mode enabled." | "This command is only available in group chats." / "Эта команда доступна только администраторам." |
| `/stopconv` | None | Admin | Disable conversation mode. | "Conversation mode disabled." | (Same as above) |
| `/role` | `<text>` | Admin | Set the system role/persona. | "Role updated: {text}" | "Provide a role after the command..." |
| `/goal` | `<text>` | Admin | Set the conversation goal. | "Goal updated." | "Provide a goal after the command..." |
| `/periodmsg` | `<int>` | Admin | Set reply frequency (msgs). Range: 1-500. | "The bot will respond after {n} messages." | "A whole number is required..." / "Allowed values range..." |
| `/stillsec` | `<int>` | Admin | Set inactivity timeout (sec). Range: 5-86400. | "Inactivity timeout updated: {n} seconds." | "A whole number is required..." / "Allowed values range..." |
| `/repliescap` | `<int>` | Admin | Set assistant-call cap per user for direct replies and `бригадир` name-trigger messages. Range: 2-20. | "Replies cap updated: {n}." | "A whole number is required..." / "Allowed values range..." |
| `/redirgroup` / `/redirectgroup` | `<target>` | Admin | Set redirection group for reply anti-flood. Accepts `@groupname`, `https://t.me/groupname`, `https://web.telegram.org/k/#@groupname`. | "Redirection group updated: {group}." | "Invalid format..." / "Failed to access..." / "The bot must be an admin..." |
| `/banreport` | `on` / `off` | Admin | Enable or disable public automatic ban reports. | "Ban report {on|off}." | "Use `/banreport on` or `/banreport off`." |
| `/banlevel` | `<int>` | Admin | Set the classifier spam percent above which low-karma users are automatically banned. Range: 0-100. Must be greater than `/voteforbanlevel`. | "Ban level updated: {n}%." | "A whole percent from 0 to 100 is required..." / "Ban level must be greater..." |
| `/voteforbanlevel` | `<int>` | Admin | Set the classifier spam percent at which community voting starts. Range: 0-100. Must be lower than `/banlevel`. | "Vote-for-ban level updated: {n}%." | "A whole percent from 0 to 100 is required..." / "Vote-for-ban level must be lower..." |
| `/raiting` | None | Any | Show the top 30 global karma participants, caller karma, and global knowledge crumbs. | "Топ кармы: ..." | "Не могу определить пользователя для рейтинга." |
| `/mute` | `[Nh|Nd]` | Admin | Mute the replied normal user. No argument means 1 day without karma penalty; mutes longer than 1 day decrement karma by muted days. | "пользователь сможет писать в чат через N дней..." | "Ответьте командой /mute на сообщение пользователя." / "Используйте `/mute`, `/mute 3h` или `/mute 2d`." |
| `/victorina` | `[on|off]` | Admin | Enable, disable, or toggle scheduled daily quizzes. | "Викторина включена." / "Викторина выключена." | "Используйте `/victorina`, `/victorina on` или `/victorina off`." |
| `/ask` | None | Admin | Immediately start one quiz poll. | Quiz message is sent. | "Не удалось запустить викторину." |
| `/victorinathematic` | `[text]` | Admin | Set the quiz thematic hint, or show the current hint when text is omitted. | "Тематика викторины обновлена: ..." / "Текущая тематика викторины: ..." | "Тематика викторины должна быть не длиннее 512 символов." |
| `/victorinavotetime` | `[minutes]` | Admin | Set the quiz voting window in minutes, or show the current value when minutes are omitted. Range: 1-300. | "Время голосования викторины обновлено: {n} минут." / "Текущее время голосования викторины: {n} минут." | "Используйте `/victorinavotetime 10`, число минут от 1 до 300." |
| `/victorinapin` | `[on|off]` | Admin | Enable or disable pinning active quiz messages, or show the current value when omitted. Default: on. | "Закрепление викторины включено." / "Закрепление викторины выключено." / "Закрепление викторины: {on|off}." | "Используйте `/victorinapin on` или `/victorinapin off`." |
| `/statusconv` | None | Any | View current settings. | "Bot is {status}..." | "This command is only available in group chats." |
| `/help` | Group admin | Group/supergroup | Show a private command reference. | "Commands: ..." | (N/A) |

## Constraints
*   **Message Period**: 1 to 500 messages.
*   **Inactivity Timeout**: 5 to 86,400 seconds (24 hours).
*   **Replies Cap**: 2 to 20 counted assistant calls per user. Counted calls are direct replies to the bot and `бригадир` name-trigger messages; the cap applies to a 2-hour window, creates a lockout until the next UTC calendar day, and all cap counters reset at the start of new UTC суток.
*   **Spam thresholds**: `/banlevel` and `/voteforbanlevel` accept whole percents from 0 to 100. `/banlevel` must always be greater than `/voteforbanlevel`.
