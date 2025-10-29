"""Shared constants for conversation handlers."""

from aiogram.enums import ChatMemberStatus

from src.config import COUNT_NEW_MSG, INACTIVE_TIME_SEC

CONSOLE_PREFIX = "Conversation"
ADMIN_STATUSES = {ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR}
ADMIN_ONLY_MESSAGE = "Эта команда доступна только администраторам."
DEFAULT_MESSAGE_PERIOD = COUNT_NEW_MSG
DEFAULT_INACTIVITY_TIMEOUT = INACTIVE_TIME_SEC
MIN_MESSAGE_PERIOD = 1
MAX_MESSAGE_PERIOD = 500
MIN_INACTIVITY_TIMEOUT = 5
MAX_INACTIVITY_TIMEOUT = 86_400
MAX_HISTORY_MESSAGES = 100
