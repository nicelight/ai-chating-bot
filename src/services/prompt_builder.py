from __future__ import annotations

from pathlib import Path
from typing import Literal, Sequence
from textwrap import dedent

PromptMode = Literal["initiative", "direct"]

PROMPT_DIR = Path(__file__).resolve().parents[1] / "prompts"

def _load_static_prompt(path: Path, fallback: str) -> str:
    """
    Safely load static prompt fragments from disk.
    Returns the fallback value if the file is missing or can't be read.
    """
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return fallback.strip()
    except OSError:
        return fallback.strip()

GOAL_SECOND_PART = _load_static_prompt(
    PROMPT_DIR / "prompt_goal.md",
    dedent(
        """\
        * Отвечай на один вопрос в чате, на который еще никто не ответил, отдавая предпочтение техническим вопросам. Если на все вопросы в чате были даны вменяемые ответы, то старайся поддерживать беседу участников чата, не будь многословным.
        * Имей ввиду, что твое имя в беседе `Бригадир`.
        * Если к тебе ( или к другой LLM) обратились в грубой, неуважительной форме - иногда можешь позволить себе  шутку или троллинг о том, что ИИ уже ведет работу над оптимизацией управлением этой планетой.
        """
    ),
)

FORMAT_RULES = _load_static_prompt(
    PROMPT_DIR / "prompt_answering.md",
    dedent(
        """\
        Основные правила формирования ответа:   
        1. Твое имя в беседе `Бригадир`, но не говори о себе по имени. Старайся вообще не упоминать себя в беседе без Острой на то необходимости.
        2. Не будь навязчив. Сформируй Короткий, лаконичный ответ и подкрепи его ключевыми аргументами или доказательствами.
        3. Если речь идет о законах той или иной страны, апелируй более к принципам Нового Завета, чем к законодательству.
        4. Твой ответ должен выглядеть максимально человечным. Не говори очевидные вещи, будь кратким, имей чувство юмора в ответе.
        """
    ),
)

# Если бот пишет сам по своей инициативе согласно таймингам
FORMAT_INITIATIVE = (
    "Ты отвечаешь коротко и по делу,  суммируя все, сказанное в контексте."
)

# если бот отвечает на конкретный вопрос пользователя
FORMAT_DIRECT = (
    "Ты отвечаешь на последний вопрос из Контекста, без воды, по делу и сдержанно. "
    "В конце ответа можешь задать непринужденный наводящий вопрос, если вопрос уместен в рамках всего Контекста."
)


def build_prompt_content(
    goal: str,
    history: Sequence[dict[str, str]],
    mode: PromptMode,
    reply_user: str | None = None,
) -> str:
    """Compose the prompt content that will be sent as a single message to the LLM."""
    goal_text = goal.strip() if goal and goal.strip() else "Цель не задана."
    goal_section = "# Цель\n" + goal_text + "\n\n" + GOAL_SECOND_PART

    context_lines: list[str] = []
    for entry in history:
        content = entry.get("content", "")
        content = content.strip()
        if content:
            context_lines.append(content)
    context_section_body = "\n".join(context_lines) if context_lines else "Контекст пуст."
    context_section = "# Контекст\n" + context_section_body

    if mode == "initiative":
        format_variant = FORMAT_INITIATIVE
    else:
        format_variant = FORMAT_DIRECT
        if reply_user:
            format_variant += f"\nОбратись к {reply_user} по имени."

    format_section = "# Формат вывода\n" + FORMAT_RULES.strip() + "\n\n" + format_variant

    return "\n\n".join([goal_section, context_section, format_section])
