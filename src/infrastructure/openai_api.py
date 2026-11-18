"""Shared native OpenAI chat completions adapter."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from src.utils.logging_helpers import notify_console
from src.utils.group_display import resolve_group_display_name

logger = logging.getLogger(__name__)
API_URL = "https://api.openai.com/v1/chat/completions"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=120, connect=15, sock_read=120)
_BILLING_ERROR_CODES = frozenset({
    "credit_balance_exhausted",
    "organization_spend_limit_exceeded",
    "project_spend_limit_exceeded",
    "organization_usage_limit_exceeded",
    "insufficient_quota",
})
_billing_failure_code: str | None = None


class OpenAIProviderError(RuntimeError):
    """Raised when the OpenAI provider does not return usable text."""


def is_billing_suspended() -> bool:
    """Report the existing process-local suspension without changing it."""
    return _billing_failure_code is not None


async def get_chat_completion(
    *,
    system_prompt: str,
    content: str,
    model: str,
    group_name: str | None = None,
) -> str:
    """Request a chat completion from OpenAI with an explicit model."""
    global _billing_failure_code

    if _billing_failure_code is not None:
        raise OpenAIProviderError("OpenAI requests suspended until process restart")

    from src.config import OPENAI_API_KEY

    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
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
        'Sending prompt to OpenAI API group="%s" model="%s"',
        group_label,
        model,
    )

    try:
        async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
            # Another request may suspend AI while this call awaits group
            # resolution or session setup. Recheck before dispatching HTTP.
            if _billing_failure_code is not None:
                raise OpenAIProviderError("OpenAI requests suspended until process restart")
            async with session.post(API_URL, headers=headers, json=payload) as response:
                if response.status != 200:
                    if response.status == 429:
                        billing_code = await _billing_error_code(response)
                        if billing_code is not None:
                            _billing_failure_code = billing_code
                            logger.error(
                                "OpenAI requests suspended until process restart code=%s",
                                billing_code,
                            )
                    logger.error(
                        (
                            "Error from OpenAI API status=%s reason=%s "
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
                        "OpenAI API returned an error; check logs.",
                        prefix="OpenAI",
                    )
                    raise OpenAIProviderError("OpenAI API returned an error")

                data = await response.json()
                content_text = data["choices"][0]["message"]["content"]
                if not isinstance(content_text, str) or not content_text.strip():
                    raise OpenAIProviderError("OpenAI API returned empty content")
                return content_text
    except OpenAIProviderError:
        raise
    except Exception as exc:
        logger.error(
            "An exception occurred while contacting OpenAI API type=%s",
            type(exc).__name__,
        )
        notify_console(
            "Exception while contacting OpenAI API; check logs.",
            prefix="OpenAI",
        )
        # Transport exceptions may embed request headers; keep them out of
        # caller tracebacks as well as this adapter's logs.
        raise OpenAIProviderError("OpenAI API provider failure") from None


async def get_llm_response(
    system_prompt: str,
    content: str,
    *,
    group_name: str | None = None,
) -> str | None:
    from src.services.openai_api import get_llm_response as legacy_get_llm_response

    return await legacy_get_llm_response(
        system_prompt,
        content,
        group_name=group_name,
    )


async def _billing_error_code(response: aiohttp.ClientResponse) -> str | None:
    """Extract only recognized billing identifiers, never provider text."""
    try:
        payload = await response.json()
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    if isinstance(code, str) and code in _BILLING_ERROR_CODES:
        return code
    if code is None and error.get("type") == "insufficient_quota":
        return "insufficient_quota"
    return None


def _bounded_metadata(value: object, max_length: int) -> str:
    text = "unknown" if value is None else str(value)
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    text = " ".join(text.split())
    if len(text) > max_length:
        return text[: max_length - 3] + "..."
    return text


__all__ = ["OpenAIProviderError", "get_chat_completion", "get_llm_response", "is_billing_suspended"]
