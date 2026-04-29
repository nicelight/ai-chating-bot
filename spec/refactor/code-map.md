# Code Map

This map links current implementation files to the target vertical slices.

## Conversation Assistant

| Current code | Target | Status | Notes |
| --- | --- | --- | --- |
| `src/handlers/conversation/messages.py::handle_group_messages` | `conversation_assistant/presentation` + `application` | not migrated | Needs handler-level tests before orchestration extraction. |
| `messages.py::handle_reply_to_bot` | `conversation_assistant/application` | not migrated | Must preserve direct reply, cap check, reply threading. |
| `messages.py::_handle_brigadier_trigger` | `conversation_assistant/application` | not migrated | Preserve word trigger and prompt mode. |
| `messages.py::conversation_processing_task` | `conversation_assistant/application` | not migrated | Preserve pending-history cleanup and no-reply handling. |
| `src/services/prompt_builder.py` | `conversation_assistant/infrastructure` or application prompt service | wrapper exists | Current source still lives in `src/services`. |
| `src/services/history_snapshot.py` | `conversation_assistant/infrastructure` | not migrated | Snapshot path is compatibility behaviour. |
| `src/slices/conversation_assistant/application/history.py` | `conversation_assistant/application` | migrated partial | Pure helpers only. |

## Admin Control

| Current code | Target | Status | Notes |
| --- | --- | --- | --- |
| `src/handlers/conversation/commands.py::cmd_start_conversation` | `admin_control/application` | not migrated | Mutating admin command. |
| `cmd_stop_conversation` | `admin_control/application` | not migrated | Mutating admin command. |
| `cmd_set_role` | `admin_control/application` + `conversation_assistant` config | not migrated | Mutates assistant persona. |
| `cmd_set_goal` | `admin_control/application` + `conversation_assistant` config | not migrated | Mutates assistant goal. |
| `cmd_set_message_period` | `admin_control/application` | not migrated | Mutates cadence. |
| `cmd_set_inactivity_timeout` | `admin_control/application` | not migrated | Mutates cadence. |
| `cmd_status_conversation` | `admin_control/application` | not migrated | Public read command. |
| `src/handlers/conversation/utils.py::is_user_admin` | `admin_control/infrastructure/telegram` | not migrated | Domain should not call aiogram. |
| `src/contracts/admin_control.py` | `admin_control/domain contract` | added | Validates `GroupControlProfile`. |

## Anti-Spam

| Current code | Target | Status | Notes |
| --- | --- | --- | --- |
| `messages.py` direct reply cap branch | `anti_spam/application` | not migrated | Should become `SpamAssessment` mapper/decision. |
| `commands.py::cmd_set_replies_cap` | `admin_control` + `anti_spam` config | not migrated | Mutating admin command. |
| `commands.py::cmd_set_redirection_group` | `admin_control` + `anti_spam` config | not migrated | Mutating admin command. |
| `src/contracts/anti_spam.py` | `anti_spam/domain contract` | added | Validates `SpamAssessment`. |

## Shared Infrastructure

| Current code | Target | Status | Notes |
| --- | --- | --- | --- |
| `src/services/voidai_api.py` | `infrastructure/llm` | wrapper exists | Runtime still imports old module. |
| `src/infrastructure/telegram/message_sender.py` | `infrastructure/telegram` | migrated | Used by `messages.py`. |
| `src/contracts/telegram.py` | shared contract helper | added | Username and owner DTO utilities. |
| `src/database/database.py` | `infrastructure/sqlite` | not migrated | Do not split DB yet. |

