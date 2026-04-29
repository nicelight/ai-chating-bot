# Migration Decisions

This file records decisions that agents must not re-open during the current refactor.

## L1.0 Scope

L1.0 runtime refactor targets these slices:

- `conversation_assistant`;
- `admin_control`;
- `anti_spam`.

Out of scope for this phase:

- `moderation`;
- `participant_game`;
- RAG or external knowledge-base contracts;
- separate anti-spam policy artifact.

## Current-Compatible Decisions

| Decision | Value | Reason |
| --- | --- | --- |
| `replies_cap` range | `2..20` | Matches current command contract and runtime validation. |
| `redirection_group` form | public `@groupname` | Matches current storage and command behaviour. |
| Name trigger | word trigger for `бригадир` | Matches current bot logic and canonical Telegram API contract. |
| `/help` permission | public | Current command surface. |
| `/statusconv` permission | public in group/supergroup | Current command surface. |
| Mutating commands | admin-only | Current command surface and admin-control contract. |
| Anti-spam policy | none in L1.0 | Anti-spam is represented by `SpamAssessment` and Telegram interaction contract only. |
| Database source | `AiConversationSettings` compatibility source | Avoid DB migration before DTO mapper tests exist. |

## Do Not Change Yet

- Do not change command names.
- Do not change user-facing command response text during mechanical refactor.
- Do not change `COUNT_NEW_MSG` and `INACTIVE_TIME_SEC` fallback semantics.
- Do not change snapshot path `logs/chats_history/for_startup/*.jsonl`.
- Do not introduce Redis, queues, microservices, or background worker infrastructure.

