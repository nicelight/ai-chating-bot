import aiohttp
import logging
from datetime import datetime
from pathlib import Path
from src.config import VOIDAI_API_KEY, VOIDAI_MODEL
from src.utils.group_display import resolve_group_display_name
from src.utils.logging_helpers import notify_console

API_URL = "https://api.voidai.app/v1/chat/completions"
# PROMPT_LOG_PATH = Path(__file__).resolve().parents[2] / "spec" / "prompting" / "final_prompt.md"
PROMPT_LOG_PATH = Path(__file__).resolve().parents[2] / "logs" / "final_prompt.md"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=120, connect=15, sock_read=120)
logger = logging.getLogger(__name__)

async def get_llm_response(system_prompt: str, content: str, *, group_name: str | None = None) -> str | None:
    """
    Sends a request to the VoidAI API and returns the language model's response.

    :param system_prompt: The system prompt for the language model.
    :param content: The composed prompt content sent as a single user message.
    :return: The text of the model's response, or None if an error occurs.
    """
    headers = {
        "Authorization": f"Bearer {VOIDAI_API_KEY}",
        "Content-Type": "application/json",
    }

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": content},
    ]

    payload = {
        "model": VOIDAI_MODEL,
        "messages": messages,
    }

    log_lines = [
        "",
        "",
        "",
        "",
        "",
        f"ПРОМПТ ОТПРАВЛЯЕТСЯ В {datetime.now().isoformat()}",
        f"system: {system_prompt}",
        f"content: {content}",
        "",
        "",
        "",
    ]
    try:
        PROMPT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        PROMPT_LOG_PATH.touch(exist_ok=True)
        with PROMPT_LOG_PATH.open("a", encoding="utf-8") as log_file:
            log_file.write("\n".join(log_lines) + "\n")
    except Exception:
        logger.exception("Failed to write final prompt log")
        notify_console("Failed to write final prompt log; see logs for details.", prefix="VoidAI")

    group_label = await resolve_group_display_name(group_name) or "unknown"
    logger.info('Sending prompt to VoidAI API group="%s"', group_label)

    async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
        try:
            async with session.post(API_URL, headers=headers, json=payload) as response:
                if response.status == 200:
                    data = await response.json()
                    return data["choices"][0]["message"]["content"]
                else:
                    response_text = await response.text()
                    logger.error(
                        "Error from VoidAI API status=%s body=%s",
                        response.status,
                        response_text,
                    )
                    notify_console("VoidAI API returned an error; check logs.", prefix="VoidAI")
                    return None
        except Exception:
            logger.exception("An exception occurred while contacting VoidAI API")
            notify_console("Exception while contacting VoidAI API; check logs.", prefix="VoidAI")
            return None
