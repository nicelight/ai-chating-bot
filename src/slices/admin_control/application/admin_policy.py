"""Pure admin-policy decisions for Telegram group control."""

from __future__ import annotations

from enum import Enum
from typing import Any, Iterable


DEFAULT_ACCEPTED_ADMIN_ROLES = frozenset({"creator", "administrator"})


def sender_chat_has_admin_rights(
    *,
    chat_id: int,
    sender_chat_id: int | None,
) -> bool:
    """Return True when a command is sent on behalf of the same group."""
    return sender_chat_id == chat_id


def status_has_admin_rights(
    status: Any,
    *,
    accepted_admin_roles: Iterable[str] = DEFAULT_ACCEPTED_ADMIN_ROLES,
) -> bool:
    """Return True when a Telegram member status is accepted by policy."""
    return _status_value(status) in set(accepted_admin_roles)


def can_mutate_group_configuration(
    *,
    chat_id: int,
    sender_chat_id: int | None,
    user_id: int | None,
    user_member_status: Any,
    accepted_admin_roles: Iterable[str] = DEFAULT_ACCEPTED_ADMIN_ROLES,
) -> bool:
    """Decide if a command actor may mutate group configuration."""
    if sender_chat_has_admin_rights(
        chat_id=chat_id,
        sender_chat_id=sender_chat_id,
    ):
        return True
    if user_id is None:
        return False
    return status_has_admin_rights(
        user_member_status,
        accepted_admin_roles=accepted_admin_roles,
    )


def _status_value(status: Any) -> str | None:
    if isinstance(status, Enum):
        return str(status.value)
    if isinstance(status, str):
        return status
    value = getattr(status, "value", None)
    if value is not None:
        return str(value)
    if status is None:
        return None
    return str(status)
