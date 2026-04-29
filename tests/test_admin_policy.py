import unittest
from enum import Enum
from types import SimpleNamespace

from src.slices.admin_control.application.admin_policy import (
    can_mutate_group_configuration,
    sender_chat_has_admin_rights,
    status_has_admin_rights,
)


GROUP_CHAT_ID = -1001234567890
USER_ID = 7


class FakeStatus(Enum):
    CREATOR = "creator"
    MEMBER = "member"


class AdminPolicyTests(unittest.TestCase):
    def test_sender_chat_for_same_group_has_admin_rights(self):
        self.assertTrue(
            sender_chat_has_admin_rights(
                chat_id=GROUP_CHAT_ID,
                sender_chat_id=GROUP_CHAT_ID,
            )
        )
        self.assertFalse(
            sender_chat_has_admin_rights(
                chat_id=GROUP_CHAT_ID,
                sender_chat_id=-1009999999999,
            )
        )

    def test_status_accepts_admin_roles_without_aiogram_dependency(self):
        self.assertTrue(status_has_admin_rights("creator"))
        self.assertTrue(status_has_admin_rights(SimpleNamespace(value="administrator")))
        self.assertTrue(status_has_admin_rights(FakeStatus.CREATOR))
        self.assertFalse(status_has_admin_rights("member"))
        self.assertFalse(status_has_admin_rights(None))

    def test_mutation_permission_keeps_sender_chat_admin_shortcut(self):
        self.assertTrue(
            can_mutate_group_configuration(
                chat_id=GROUP_CHAT_ID,
                sender_chat_id=GROUP_CHAT_ID,
                user_id=None,
                user_member_status=None,
            )
        )

    def test_mutation_permission_requires_admin_status_for_user_actor(self):
        self.assertTrue(
            can_mutate_group_configuration(
                chat_id=GROUP_CHAT_ID,
                sender_chat_id=None,
                user_id=USER_ID,
                user_member_status="administrator",
            )
        )
        self.assertFalse(
            can_mutate_group_configuration(
                chat_id=GROUP_CHAT_ID,
                sender_chat_id=None,
                user_id=USER_ID,
                user_member_status="member",
            )
        )
        self.assertFalse(
            can_mutate_group_configuration(
                chat_id=GROUP_CHAT_ID,
                sender_chat_id=None,
                user_id=None,
                user_member_status="administrator",
            )
        )


if __name__ == "__main__":
    unittest.main()
