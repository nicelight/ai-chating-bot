"""Shared transitional VoidAI client boundary."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from src.utils.logging_helpers import notify_console
from src.utils.group_display import resolve_group_display_name

logger = logging.getLogger(__name__)
API_URL = "https://api.voidai.app/v1/chat/completions"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=120, connect=15, sock_read=120)


class VoidAIProviderError(RuntimeError):
    """Raised when the VoidAI-compatible provider does not return usable text."""


async def get_chat_completion(
    *,
    system_prompt: str,
    content: str,
    model: str,
    group_name: str | None = None,
) -> str:
    """Request a chat completion from VoidAI with an explicit model."""
    from src.config import VOIDAI_API_KEY

    headers = {
        "Authorization": f"Bearer {VOIDAI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ],
    }

    group_label = await resolve_group_display_name(group_name) or "unknown"
    logger.info(
        'Sending prompt to VoidAI API group="%s" model="%s"',
        group_label,
        model,
    )

    async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
        try:
            async with session.post(API_URL, headers=headers, json=payload) as response:
                if response.status != 200:
                    logger.error(
                        (
                            "Error from VoidAI API status=%s reason=%s "
                            "content_type=%s content_length=%s model=%s group=%s"
                        ),
                        response.status,
                        _bounded_metadata(getattr(response, "reason", None), 80),
                        _bounded_metadata(response.headers.get("Content-Type"), 80),
                        _bounded_metadata(response.headers.get("Content-Length"), 32),
                        model,
                        group_label,
                    )
                    notify_console(
                        "VoidAI API returned an error; check logs.",
                        prefix="VoidAI",
                    )
                    raise VoidAIProviderError("VoidAI API returned an error")

                data = await response.json()
                content_text = data["choices"][0]["message"]["content"]
                if not isinstance(content_text, str) or not content_text.strip():
                    raise VoidAIProviderError("VoidAI API returned empty content")
                return content_text
        except VoidAIProviderError:
            raise
        except Exception as exc:
            logger.exception("An exception occurred while contacting VoidAI API")
            notify_console(
                "Exception while contacting VoidAI API; check logs.",
                prefix="VoidAI",
            )
            raise VoidAIProviderError("VoidAI API provider failure") from exc


async def get_llm_response(
    system_prompt: str,
    content: str,
    *,
    group_name: str | None = None,
) -> str | None:
    from src.services.voidai_api import get_llm_response as legacy_get_llm_response

    return await legacy_get_llm_response(
        system_prompt,
        content,
        group_name=group_name,
    )


def _bounded_metadata(value: object, max_length: int) -> str:
    text = "unknown" if value is None else str(value)
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    text = " ".join(text.split())
    if len(text) > max_length:
        return text[: max_length - 3] + "..."
    return text


__all__ = ["VoidAIProviderError", "get_chat_completion", "get_llm_response"]
