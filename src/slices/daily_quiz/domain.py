"""Domain contracts for daily quizzes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class DailyQuizQuestion:
    question: str
    options: tuple[str, ...]
    correct_option_index: int
    knowledge_text: str

    def __post_init__(self) -> None:
        if not 2 <= len(self.options) <= 5:
            raise ValueError("quiz question must have between 2 and 5 options")
        if type(self.correct_option_index) is not int or not 0 <= self.correct_option_index < len(self.options):
            raise ValueError("correct_option_index must point to an option")
        if not self.question.strip():
            raise ValueError("question is required")
        if any(not option.strip() for option in self.options):
            raise ValueError("all options are required")
        if not self.knowledge_text.strip():
            raise ValueError("knowledge_text is required")


@dataclass(frozen=True)
class DailyQuizSchedule:
    id: int
    telegram_chat_id: int
    quiz_date: str
    scheduled_at: datetime
    status: str
    quiz_message_id: int | None
    created_at: datetime


@dataclass(frozen=True)
class DailyQuizSession:
    session_key: str
    telegram_chat_id: int
    quiz_message_id: int
    created_at: datetime
    closes_at: datetime
    status: str
    question: DailyQuizQuestion
    closed_at: datetime | None = None
    poll_id: str | None = None


@dataclass(frozen=True)
class KnowledgeAwardResult:
    awarded_user_ids: tuple[int, ...]
    karma_bonus_user_ids: tuple[int, ...]
    crumbs_by_user_id: dict[int, int]


__all__ = [
    "DailyQuizQuestion",
    "DailyQuizSchedule",
    "DailyQuizSession",
    "KnowledgeAwardResult",
]
