"""LLM-backed quiz question generation."""

from __future__ import annotations

import json
import logging
import re

from src.config import QUIZ_MODEL
from src.infrastructure.openai_api import OpenAIProviderError, get_chat_completion
from src.slices.daily_quiz.domain import DailyQuizQuestion

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Ты составляешь интеллектуальную викторину для Telegram-чата.
Один компактный вопрос на понимание и логическое мышление. Сложность в сути,
а не в длине. Без воды, банальностей и проверки редких фактов.
Дай 2–3 лаконичных, одинаково правдоподобных варианта, строго один правильный.
Неверные варианты отражают разумные ошибки рассуждения, а не очевидную нелепость.
Проверь однозначность ответа при данных условиях. Объясни причину правильного
ответа максимум двумя содержательными предложениями. Верни строго JSON.
"""

USER_PROMPT = """Сформируй один вопрос с 2–3 вариантами ответа.
Формат: {"question": "вопрос", "options": ["вариант A", "вариант B"],
"correct_option_index": 0, "knowledge_text": "объяснение"}.
Можно добавить третий вариант. question до 300 символов, option до 80,
knowledge_text до 300 символов и не более двух предложений.
correct_option_index — целое число от 0 до числа вариантов минус один.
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
        if not isinstance(payload, dict) or not isinstance(payload.get("options"), list):
            raise ValueError("options must be an array")
        if type(payload.get("correct_option_index")) is not int:
            raise ValueError("correct index must be an integer")
        question = DailyQuizQuestion(
            question=_bounded_text(payload["question"], 300),
            options=tuple(_bounded_text(option, 80) for option in payload["options"]),
            correct_option_index=payload["correct_option_index"],
            knowledge_text=_bounded_text(payload["knowledge_text"], 300),
        )
        if len(question.options) not in (2, 3):
            raise ValueError("daily quiz question must have 2 or 3 options")
        if len({o.casefold() for o in question.options}) != len(question.options):
            raise ValueError("duplicate options")
        if len(re.findall(r'[.!?…]+(?:\s|$)', question.knowledge_text)) > 2:
            raise ValueError("explanation must have at most two sentences")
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
    if not isinstance(value, str):
        raise ValueError("text must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError("text value is required")
    if len(text) > max_length:
        raise ValueError("text is too long")
    return text


__all__ = ["generate_daily_quiz_question"]
