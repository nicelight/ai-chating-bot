from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal

from src.contracts._anti_spam_validation import validate_datetime
from src.contracts._validation import (
    validate_enum,
    validate_identifier,
    validate_pattern,
)
from src.contracts.participant_reputation import (
    ParticipantReputation,
    ParticipantReputationSource,
    TelegramUserActor,
)
from src.contracts.spam_review import (
    ProfanityAssessment,
    SpamClassifierReview,
    SpamReview,
    SpamReviewAction,
    SpamReviewAuthor,
    SpamReviewEligibility,
    SpamReviewVerdict,
    TelegramMessageRef,
)
from src.contracts.spam_vote_session import (
    SpamVote,
    SpamVoteChoice,
    SpamVotePrivilegedResolution,
    SpamVoteResolutionAction,
    SpamVoteResolutionActionStatus,
    SpamVoteResolutionReason,
    SpamVoteSession,
    SpamVoteSessionAuthor,
    SpamVoteSessionStatus,
    SpamVoteTally,
    SpamVoteThresholds,
    SpamVoteVoterKind,
)
from src.contracts.telegram import TelegramGroupOwner


SpamActorType = Literal["system", "admin", "assistant"]
SpamTargetType = Literal["message", "participant_action"]
SpamVerdict = Literal["allow", "suspicious", "spam", "needs_review"]
RecommendedSpamAction = Literal[
    "none",
    "warn",
    "hide",
    "delete",
    "restrict",
    "escalate_to_admin",
]

_SPAM_ACTOR_TYPES = {"system", "admin", "assistant"}
_SPAM_TARGET_TYPES = {"message", "participant_action"}
_SPAM_VERDICTS = {"allow", "suspicious", "spam", "needs_review"}
_RECOMMENDED_SPAM_ACTIONS = {
    "none",
    "warn",
    "hide",
    "delete",
    "restrict",
    "escalate_to_admin",
}
_ASSESSMENT_KEY_PATTERN = re.compile(
    r"^telegram-group:-?[0-9]+:(message:[1-9][0-9]*|participant:[1-9][0-9]*):spam-assessment$"
)


@dataclass(frozen=True)
class SpamActor:
    type: SpamActorType
    telegram_user_id: int | None = None

    def __post_init__(self) -> None:
        validate_enum("actor.type", self.type, _SPAM_ACTOR_TYPES)


@dataclass(frozen=True)
class SpamTarget:
    type: SpamTargetType
    telegram_chat_id: int
    telegram_message_id: int | None = None
    telegram_user_id: int | None = None

    def __post_init__(self) -> None:
        validate_enum("target.type", self.type, _SPAM_TARGET_TYPES)


@dataclass(frozen=True)
class SpamAssessment:
    id: str
    assessment_key: str
    created_at: datetime
    owner: TelegramGroupOwner
    actor: SpamActor
    target: SpamTarget
    verdict: SpamVerdict
    confidence: float
    recommended_action: RecommendedSpamAction
    reasons: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        validate_identifier("id", self.id, max_length=160)
        validate_datetime("created_at", self.created_at)
        validate_pattern(
            "assessment_key",
            self.assessment_key,
            _ASSESSMENT_KEY_PATTERN,
            min_length=1,
            max_length=200,
        )
        validate_enum("verdict", self.verdict, _SPAM_VERDICTS)
        validate_enum(
            "recommended_action",
            self.recommended_action,
            _RECOMMENDED_SPAM_ACTIONS,
        )
        if not 0 <= self.confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
        if self.reasons is None:
            return
        if len(self.reasons) > 10:
            raise ValueError("reasons must contain at most 10 items")
        for reason in self.reasons:
            if not 1 <= len(reason) <= 160:
                raise ValueError("each reason must be between 1 and 160 chars")


__all__ = [
    "ParticipantReputation",
    "ParticipantReputationSource",
    "ProfanityAssessment",
    "RecommendedSpamAction",
    "SpamActor",
    "SpamActorType",
    "SpamAssessment",
    "SpamClassifierReview",
    "SpamReview",
    "SpamReviewAction",
    "SpamReviewAuthor",
    "SpamReviewEligibility",
    "SpamReviewVerdict",
    "SpamTarget",
    "SpamTargetType",
    "SpamVerdict",
    "SpamVote",
    "SpamVoteChoice",
    "SpamVotePrivilegedResolution",
    "SpamVoteResolutionAction",
    "SpamVoteResolutionActionStatus",
    "SpamVoteResolutionReason",
    "SpamVoteSession",
    "SpamVoteSessionAuthor",
    "SpamVoteSessionStatus",
    "SpamVoteTally",
    "SpamVoteThresholds",
    "SpamVoteVoterKind",
    "TelegramMessageRef",
    "TelegramUserActor",
]
