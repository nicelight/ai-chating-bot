"""Native DeepSeek chat completions for the optional second-answer provider."""

from __future__ import annotations

import logging

import aiohttp

from src.utils.group_display import resolve_group_display_name
from src.utils.logging_helpers import notify_console

logger = logging.getLogger(__name__)
API_URL = "https://api.deepseek.com/chat/completions"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=120, connect=15, sock_read=120)
_billing_suspended = False


class DeepSeekProviderError(RuntimeError):
    """Raised when DeepSeek is unavailable or returns no usable answer."""


def is_configured() -> bool:
    from src.config import DEEPSEEK_API_KEY

    return bool(DEEPSEEK_API_KEY.strip())


async def get_chat_completion(
    *,
    system_prompt: str,
    content: str,
    model: str,
    group_name: str | None = None,
) -> str:
    """Request one answer using only the separately configured DeepSeek key."""
    global _billing_suspended

    if _billing_suspended:
        raise DeepSeekProviderError("DeepSeek requests suspended until process restart")

    from src.config import DEEPSEEK_API_KEY

    if not DEEPSEEK_API_KEY.strip():
        raise DeepSeekProviderError("DeepSeek API key is not configured")

    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ],
    }

    try:
        group_label = await resolve_group_display_name(group_name) or "unknown"
        logger.info('Sending prompt to DeepSeek API group="%s" model="%s"', group_label, model)
        async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
            # A concurrent call can exhaust funds while this request awaits
            # group lookup or session setup.
            if _billing_suspended:
                raise DeepSeekProviderError("DeepSeek requests suspended until process restart")
            async with session.post(API_URL, headers=headers, json=payload) as response:
                if response.status != 200:
                    if response.status == 402:
                        _billing_suspended = True
                        logger.error("DeepSeek requests suspended until process restart status=402")
                    logger.error("DeepSeek API returned an error status=%s", response.status)
                    notify_console("DeepSeek API returned an error; check logs.", prefix="DeepSeek")
                    raise DeepSeekProviderError("DeepSeek API returned an error")

                data = await response.json()
                answer = data["choices"][0]["message"]["content"]
                if not isinstance(answer, str) or not answer.strip():
                    raise DeepSeekProviderError("DeepSeek API returned empty content")
                return answer
    except DeepSeekProviderError:
        raise
    except Exception as exc:
        # Exceptions can include request credentials or raw response content.
        logger.error("DeepSeek API provider failure type=%s", type(exc).__name__)
        notify_console("DeepSeek API request failed; check logs.", prefix="DeepSeek")
        raise DeepSeekProviderError("DeepSeek API provider failure") from None


__all__ = ["DeepSeekProviderError", "get_chat_completion", "is_configured"]
