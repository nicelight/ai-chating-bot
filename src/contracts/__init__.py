"""Stable dataclass contracts shared by vertical slices."""

from src.contracts.admin_control import AdminPolicy, GroupControlProfile
from src.contracts.anti_spam import (
    ParticipantReputation,
    SpamActor,
    SpamAssessment,
    SpamClassifierReview,
    SpamReview,
    SpamReviewAuthor,
    SpamReviewEligibility,
    SpamTarget,
    SpamVote,
    SpamVoteSessionAuthor,
    SpamVoteSession,
    SpamVoteTally,
    SpamVoteThresholds,
    TelegramMessageRef,
    TelegramUserActor,
)
from src.contracts.conversation import Cadence, ConversationSession
from src.contracts.events import (
    ReputationEvent,
    SpamActionEvent,
    SpamReviewEvent,
    SpamVoteEvent,
)
from src.contracts.telegram import TelegramGroupOwner

__all__ = [
    "AdminPolicy",
    "Cadence",
    "ConversationSession",
    "GroupControlProfile",
    "ParticipantReputation",
    "ReputationEvent",
    "SpamActionEvent",
    "SpamActor",
    "SpamAssessment",
    "SpamClassifierReview",
    "SpamReviewEvent",
    "SpamReview",
    "SpamReviewAuthor",
    "SpamReviewEligibility",
    "SpamTarget",
    "SpamVote",
    "SpamVoteEvent",
    "SpamVoteSessionAuthor",
    "SpamVoteSession",
    "SpamVoteTally",
    "SpamVoteThresholds",
    "TelegramGroupOwner",
    "TelegramMessageRef",
    "TelegramUserActor",
]
