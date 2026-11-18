import logging
from datetime import datetime
from pathlib import Path
from src.config import OPENAI_MODEL
from src.infrastructure.openai_api import OpenAIProviderError, get_chat_completion
from src.utils.logging_helpers import notify_console

PROMPT_LOG_PATH = Path(__file__).resolve().parents[2] / "logs" / "final_prompt.md"
logger = logging.getLogger(__name__)

async def get_llm_response(system_prompt: str, content: str, *, group_name: str | None = None) -> str | None:
    """
    Sends a request to the OpenAI API and returns the language model's response.

    :param system_prompt: The system prompt for the language model.
    :param content: The composed prompt content sent as a single user message.
    :return: The text of the model's response, or None if an error occurs.
    """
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
        notify_console("Failed to write final prompt log; see logs for details.", prefix="OpenAI")

    try:
        return await get_chat_completion(
            system_prompt=system_prompt,
            content=content,
            model=OPENAI_MODEL,
            group_name=group_name,
        )
    except OpenAIProviderError:
        return None
