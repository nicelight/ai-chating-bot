# Bot Command Interface Contract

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
| `/statusconv` | None | Any | View current settings. | "Bot is {status}..." | "This command is only available in group chats." |

## Constraints
*   **Message Period**: 1 to 500 messages.
*   **Inactivity Timeout**: 5 to 86,400 seconds (24 hours).
