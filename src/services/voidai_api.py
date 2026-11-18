"""Compatibility import for the former conversation provider module."""

from src.services.openai_api import get_llm_response

__all__ = ["get_llm_response"]
