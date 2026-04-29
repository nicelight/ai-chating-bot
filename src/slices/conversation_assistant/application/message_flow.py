"""Pure message-flow use cases for the conversation assistant slice."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from .history import drop_processed_pending, is_no_reply_response

HistoryEntry = dict[str, Any]
PromptMode = Literal["direct", "name_trigger", "inactivity"]
DirectReplyAction = Literal["ignore_empty", "redirect", "respond"]
GroupMessageAction = Literal["ignore_empty", "collect"]
ModelResponseAction = Literal["missing", "skip", "send"]

DIRECT_NO_REPLY_FALLBACK = "Не вижу, что именно нужно разобрать. Уточни вопрос."
DEFAULT_NO_REPLY_FALLBACK = "Я тут. Что нужно разобрать?"


@dataclass(frozen=True)
class DirectReplyPlan:
    action: DirectReplyAction
    history: list[HistoryEntry]
    entry: HistoryEntry | None = None
    previous_direct_replies: int = 0
    prompt_mode: PromptMode = "direct"
    reply_user: str | None = None


@dataclass(frozen=True)
class GroupMessagePlan:
    action: GroupMessageAction
    history: list[HistoryEntry]
    pending_history: list[HistoryEntry]
    entry: HistoryEntry | None = None


@dataclass(frozen=True)
class NameTriggerPlan:
    history: list[HistoryEntry]
    relevant_history: list[HistoryEntry]
    entry: HistoryEntry | None = None
    prompt_mode: PromptMode = "name_trigger"


@dataclass(frozen=True)
class InactivityPlan:
    relevant_history: list[HistoryEntry]
    processed_pending: list[HistoryEntry]
    prompt_mode: PromptMode = "inactivity"


@dataclass(frozen=True)
class ModelResponseDecision:
    action: ModelResponseAction
    text: str | None = None
    used_fallback: bool = False


@dataclass(frozen=True)
class AssistantFinalization:
    history: list[HistoryEntry]
    pending_history: list[HistoryEntry] | None = None
    assistant_entry: HistoryEntry | None = None


def build_user_history_entry(
    *,
    author_name: str,
    message_text: str,
    author_id: int | None,
    is_reply_to_bot: bool,
    message_id: int,
) -> HistoryEntry | None:
    """Build a history entry for a user message, ignoring empty text."""
    if not message_text.strip():
        return None
    return {
        "role": "user",
        "content": f"{author_name}: {message_text}",
        "author_id": author_id,
        "is_reply_to_bot": is_reply_to_bot,
        "message_id": message_id,
    }


def count_user_direct_replies(history: list[HistoryEntry], author_id: int | None) -> int:
    """Count prior direct replies to the bot from the same author."""
    if author_id is None:
        return 0

    count = 0
    for entry in history:
        if entry.get("role") != "user":
            continue
        if entry.get("author_id") != author_id:
            continue
        if entry.get("is_reply_to_bot") is True:
            count += 1
    return count


def plan_direct_reply(
    *,
    history: list[HistoryEntry],
    author_name: str,
    message_text: str,
    author_id: int | None,
    message_id: int,
    replies_cap: int,
    is_redirection_group_chat: bool,
    max_history_messages: int,
) -> DirectReplyPlan:
    """Prepare the direct-reply decision and prompt history."""
    entry = build_user_history_entry(
        author_name=author_name,
        message_text=message_text,
        author_id=author_id,
        is_reply_to_bot=True,
        message_id=message_id,
    )
    if entry is None:
        return DirectReplyPlan(action="ignore_empty", history=list(history))

    previous_direct_replies = count_user_direct_replies(history, author_id)
    if not is_redirection_group_chat and previous_direct_replies >= replies_cap:
        return DirectReplyPlan(
            action="redirect",
            history=list(history),
            entry=entry,
            previous_direct_replies=previous_direct_replies,
            reply_user=author_name,
        )

    updated_history = (history + [entry])[-max_history_messages:]
    return DirectReplyPlan(
        action="respond",
        history=updated_history,
        entry=entry,
        previous_direct_replies=previous_direct_replies,
        reply_user=author_name,
    )


def plan_group_message(
    *,
    history: list[HistoryEntry],
    pending_history: list[HistoryEntry],
    author_name: str,
    message_text: str,
    author_id: int | None,
    message_id: int,
    max_history_messages: int,
) -> GroupMessagePlan:
    """Prepare history changes for a regular group message."""
    entry = build_user_history_entry(
        author_name=author_name,
        message_text=message_text,
        author_id=author_id,
        is_reply_to_bot=False,
        message_id=message_id,
    )
    if entry is None:
        return GroupMessagePlan(
            action="ignore_empty",
            history=list(history),
            pending_history=list(pending_history),
        )

    return GroupMessagePlan(
        action="collect",
        history=(history + [entry])[-max_history_messages:],
        pending_history=(pending_history + [entry])[-max_history_messages:],
        entry=entry,
    )


def plan_name_trigger(
    *,
    history: list[HistoryEntry],
    author_name: str,
    message_text: str,
    author_id: int | None,
    message_id: int,
    max_history_messages: int,
) -> NameTriggerPlan:
    """Prepare prompt history for an explicit assistant name trigger."""
    entry = build_user_history_entry(
        author_name=author_name,
        message_text=message_text,
        author_id=author_id,
        is_reply_to_bot=False,
        message_id=message_id,
    )
    updated_history = (history + [entry])[-max_history_messages:] if entry else list(history)
    return NameTriggerPlan(
        history=updated_history,
        relevant_history=updated_history[-max_history_messages:],
        entry=entry,
    )


def plan_inactivity_response(
    *,
    history: list[HistoryEntry],
    pending_history: list[HistoryEntry],
    max_history_messages: int,
) -> InactivityPlan | None:
    """Prepare prompt history for an inactivity-triggered response."""
    if not pending_history:
        return None
    return InactivityPlan(
        relevant_history=history[-max_history_messages:],
        processed_pending=list(pending_history),
    )


def decide_model_response(
    response: str | None,
    *,
    mode: PromptMode,
    allows_no_reply: bool,
) -> ModelResponseDecision:
    """Decide whether a model response should be sent, skipped, or treated as missing."""
    if not response:
        return ModelResponseDecision(action="missing")

    if not is_no_reply_response(response):
        return ModelResponseDecision(action="send", text=response)

    if allows_no_reply:
        return ModelResponseDecision(action="skip")

    fallback = DIRECT_NO_REPLY_FALLBACK if mode == "direct" else DEFAULT_NO_REPLY_FALLBACK
    return ModelResponseDecision(action="send", text=fallback, used_fallback=True)


def finalize_assistant_response(
    *,
    current_history: list[HistoryEntry],
    bot_display_name: str,
    response_text: str,
    max_history_messages: int,
    current_pending: list[HistoryEntry] | None = None,
    processed_pending: list[HistoryEntry] | None = None,
) -> AssistantFinalization:
    """Append an assistant response and optionally clear processed pending history."""
    assistant_entry = {"role": "assistant", "content": f"{bot_display_name}: {response_text}"}
    final_pending = None
    if current_pending is not None and processed_pending is not None:
        final_pending = drop_processed_pending(
            current_pending,
            processed_pending,
            max_history_messages,
        )
    return AssistantFinalization(
        history=(current_history + [assistant_entry])[-max_history_messages:],
        pending_history=final_pending,
        assistant_entry=assistant_entry,
    )


def clear_processed_pending(
    *,
    current_pending: list[HistoryEntry],
    processed_pending: list[HistoryEntry],
    max_history_messages: int,
) -> list[HistoryEntry]:
    """Clear processed pending entries without appending an assistant message."""
    return drop_processed_pending(current_pending, processed_pending, max_history_messages)
