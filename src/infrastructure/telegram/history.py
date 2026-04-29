"""Telegram runtime history tracking facade."""

from src.handlers.conversation.history_registry import get_tracked_chat_ids


__all__ = ["get_tracked_chat_ids"]
