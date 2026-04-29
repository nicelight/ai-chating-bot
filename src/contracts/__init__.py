"""Stable dataclass contracts shared by vertical slices."""

from src.contracts.admin_control import AdminPolicy, GroupControlProfile
from src.contracts.anti_spam import SpamActor, SpamAssessment, SpamTarget
from src.contracts.conversation import Cadence, ConversationSession
from src.contracts.telegram import TelegramGroupOwner

__all__ = [
    "AdminPolicy",
    "Cadence",
    "ConversationSession",
    "GroupControlProfile",
    "SpamActor",
    "SpamAssessment",
    "SpamTarget",
    "TelegramGroupOwner",
]
