"""LLM-backed quiz question generation."""

from __future__ import annotations

import json
import logging

from src.config import QUIZ_MODEL
from src.infrastructure.openai_api import OpenAIProviderError, get_chat_completion
from src.slices.daily_quiz.domain import DailyQuizQuestion

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Ты составляешь ежедневную викторину для Telegram-чата.
Нужен один непростой вопрос.
Вопрос должен быть таким, чтобы его было сложно просто нагуглить дословно.
Не делай вопрос на знание редкого факта; проверяй понимание и практическое мышление.
Верни строго JSON без markdown.
"""

USER_PROMPT = """Сформируй один вопрос с 5 вариантами ответа.
Формат:
{
  "question": "текст вопроса",
  "options": ["A", "B", "C", "D", "E"],
  "correct_option_index": 0,
  "knowledge_text": "краткая крупица знаний после ответа"
}
Ограничения: question до 700 символов, каждый option до 160 символов,
knowledge_text до 500 символов. correct_option_index от 0 до 4.
"""


async def generate_daily_quiz_question(
    *,
    group_name: str | None = None,
    thematic: str | None = None,
) -> DailyQuizQuestion:
    content = USER_PROMPT
    if thematic:
        content += f"\nТематика сегодняшнего вопроса: {thematic.strip()}\n"
    else:
        content += "\nТематика не задана: вопрос может быть на любую тему.\n"
    raw_text = await get_chat_completion(
        system_prompt=SYSTEM_PROMPT,
        content=content,
        model=QUIZ_MODEL,
        group_name=group_name,
    )
    try:
        payload = json.loads(_strip_json_fence(raw_text))
        question = DailyQuizQuestion(
            question=_bounded_text(payload["question"], 700),
            options=tuple(_bounded_text(option, 160) for option in payload["options"]),
            correct_option_index=int(payload["correct_option_index"]),
            knowledge_text=_bounded_text(payload["knowledge_text"], 500),
        )
        if len(question.options) != 5:
            raise ValueError("daily quiz question must have exactly 5 options")
    except Exception as exc:
        logger.exception("Daily quiz provider returned invalid payload")
        raise OpenAIProviderError("Daily quiz provider returned invalid payload") from exc
    return question


def _strip_json_fence(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _bounded_text(value: object, max_length: int) -> str:
    text = " ".join(str(value).split())
    if not text:
        raise ValueError("text value is required")
    return text[:max_length]


__all__ = ["generate_daily_quiz_question"]
