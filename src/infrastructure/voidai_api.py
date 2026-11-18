"""Compatibility imports for the former VoidAI adapter; all calls use OpenAI."""

from src.infrastructure.openai_api import (
    OpenAIProviderError as VoidAIProviderError,
    get_chat_completion,
    get_llm_response,
)

__all__ = ["VoidAIProviderError", "get_chat_completion", "get_llm_response"]
