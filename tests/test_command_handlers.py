import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.handlers.conversation import commands
from src.handlers.conversation.constants import (
    ADMIN_ONLY_MESSAGE,
    MAX_INACTIVITY_TIMEOUT,
    MAX_MESSAGE_PERIOD,
    MAX_REPLIES_CAP,
    MIN_INACTIVITY_TIMEOUT,
    MIN_MESSAGE_PERIOD,
    MIN_REPLIES_CAP,
)


GROUP_CHAT_ID = -1001234567890
GROUP_ID = 42
USER_ID = 7


class FakeMessage:
    def __init__(
        self,
        text,
        *,
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        from_user_id=USER_ID,
        sender_chat_id=None,
    ):
        self.text = text
        self.chat = SimpleNamespace(id=chat_id, type=chat_type)
        self.from_user = (
            SimpleNamespace(id=from_user_id) if from_user_id is not None else None
        )
        self.sender_chat = (
            SimpleNamespace(id=sender_chat_id) if sender_chat_id is not None else None
        )
        self.answers = []

    async def answer(self, text):
        self.answers.append(text)


class PublicCommandHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_help_is_public(self):
        message = FakeMessage("/help", chat_type="private")

        await commands.cmd_help(message)

        self.assertEqual(len(message.answers), 1)
        self.assertIn("/help - show this help.", message.answers[0])
        self.assertIn(
            "/statusconv - show current conversation settings.",
            message.answers[0],
        )
        self.assertIn("/redirectgroup", message.answers[0])
        self.assertIn("/banreport on|off", message.answers[0])

    async def test_statusconv_is_public_in_group_chats(self):
        message = FakeMessage("/statusconv")
        settings = {
            "is_active": True,
            "message_period": 5,
            "inactivity_timeout": 60,
            "replies_cap": 3,
            "redirection_group": "@target_group",
            "auto_ban_report_enabled": False,
        }

        with (
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ) as get_group,
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value=settings),
            ) as get_settings,
            patch.object(
                commands,
                "get_role_and_goal",
                AsyncMock(return_value=("Moderator", "Keep chat useful")),
            ) as get_role_goal,
            patch.object(commands, "is_user_admin", AsyncMock()) as is_user_admin,
        ):
            await commands.cmd_status_conversation(message)

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        get_settings.assert_awaited_once_with(GROUP_ID)
        get_role_goal.assert_awaited_once_with(GROUP_ID)
        is_user_admin.assert_not_called()
        self.assertEqual(
            message.answers,
            [
                (
                    "Bot is active.\n"
                    "Responds after: 5 messages.\n"
                    "Inactivity timeout: 60 seconds.\n"
                    "Replies cap: 3 assistant calls per user.\n"
                    "Redirection group: @target_group\n"
                    "Ban report: off\n"
                    "Current role: Moderator\n"
                    "Current goal: Keep chat useful"
                )
            ],
        )


class AdminCommandPermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_mutation_command_rejects_non_admin(self):
        message = FakeMessage("/periodmsg 5")
        bot = object()

        with (
            patch.object(
                commands,
                "is_user_admin",
                AsyncMock(return_value=False),
            ) as is_user_admin,
            patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
            patch.object(commands, "set_message_period", AsyncMock()) as set_period,
            patch.object(commands, "reset_message_counter", AsyncMock()) as reset_counter,
        ):
            await commands.cmd_set_message_period(message, bot)

        is_user_admin.assert_awaited_once_with(bot, GROUP_CHAT_ID, USER_ID)
        get_group.assert_not_called()
        set_period.assert_not_called()
        reset_counter.assert_not_called()
        self.assertEqual(message.answers, [ADMIN_ONLY_MESSAGE])


class NumericMutationCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_periodmsg_accepts_valid_value(self):
        message = FakeMessage(f"/periodmsg {MIN_MESSAGE_PERIOD}")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ) as get_group,
            patch.object(commands, "set_message_period", AsyncMock()) as set_period,
            patch.object(commands, "reset_message_counter", AsyncMock()) as reset_counter,
        ):
            await commands.cmd_set_message_period(message, object())

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        set_period.assert_awaited_once_with(GROUP_ID, MIN_MESSAGE_PERIOD)
        reset_counter.assert_awaited_once_with(GROUP_ID)
        self.assertEqual(
            message.answers,
            [f"The bot will respond after {MIN_MESSAGE_PERIOD} messages."],
        )

    async def test_periodmsg_rejects_invalid_values(self):
        cases = [
            ("/periodmsg", "Provide the number of messages. Example: `/periodmsg 5`."),
            (
                "/periodmsg never",
                "A whole number is required. Example: `/periodmsg 5`.",
            ),
            (
                f"/periodmsg {MAX_MESSAGE_PERIOD + 1}",
                (
                    "Allowed values range from "
                    f"{MIN_MESSAGE_PERIOD} to {MAX_MESSAGE_PERIOD} messages."
                ),
            ),
        ]

        for text, expected_answer in cases:
            with self.subTest(text=text):
                message = FakeMessage(text)
                with (
                    patch.object(
                        commands,
                        "is_user_admin",
                        AsyncMock(return_value=True),
                    ),
                    patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
                    patch.object(commands, "set_message_period", AsyncMock()) as set_period,
                    patch.object(
                        commands,
                        "reset_message_counter",
                        AsyncMock(),
                    ) as reset_counter,
                ):
                    await commands.cmd_set_message_period(message, object())

                get_group.assert_not_called()
                set_period.assert_not_called()
                reset_counter.assert_not_called()
                self.assertEqual(message.answers, [expected_answer])

    async def test_stillsec_accepts_valid_value(self):
        message = FakeMessage(f"/stillsec {MIN_INACTIVITY_TIMEOUT}")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ) as get_group,
            patch.object(commands, "set_inactivity_timeout", AsyncMock()) as set_timeout,
        ):
            await commands.cmd_set_inactivity_timeout(message, object())

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        set_timeout.assert_awaited_once_with(GROUP_ID, MIN_INACTIVITY_TIMEOUT)
        self.assertEqual(
            message.answers,
            [f"Inactivity timeout updated: {MIN_INACTIVITY_TIMEOUT} seconds."],
        )

    async def test_stillsec_rejects_invalid_values(self):
        cases = [
            ("/stillsec", "Provide the timeout in seconds. Example: `/stillsec 60`."),
            ("/stillsec soon", "A whole number is required. Example: `/stillsec 60`."),
            (
                f"/stillsec {MAX_INACTIVITY_TIMEOUT + 1}",
                (
                    "Allowed values range from "
                    f"{MIN_INACTIVITY_TIMEOUT} to {MAX_INACTIVITY_TIMEOUT} seconds."
                ),
            ),
        ]

        for text, expected_answer in cases:
            with self.subTest(text=text):
                message = FakeMessage(text)
                with (
                    patch.object(
                        commands,
                        "is_user_admin",
                        AsyncMock(return_value=True),
                    ),
                    patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
                    patch.object(
                        commands,
                        "set_inactivity_timeout",
                        AsyncMock(),
                    ) as set_timeout,
                ):
                    await commands.cmd_set_inactivity_timeout(message, object())

                get_group.assert_not_called()
                set_timeout.assert_not_called()
                self.assertEqual(message.answers, [expected_answer])

    async def test_repliescap_accepts_valid_value(self):
        message = FakeMessage(f"/repliescap {MIN_REPLIES_CAP}")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ) as get_group,
            patch.object(
                commands,
                "set_replies_cap",
                AsyncMock(),
            ) as set_replies_cap,
        ):
            await commands.cmd_set_replies_cap(message, object())

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        set_replies_cap.assert_awaited_once_with(GROUP_ID, MIN_REPLIES_CAP)
        self.assertEqual(
            message.answers,
            [f"Replies cap updated: {MIN_REPLIES_CAP}."],
        )

    async def test_repliescap_rejects_invalid_values(self):
        cases = [
            (
                "/repliescap none",
                f"A whole number is required. Example: `/repliescap {MIN_REPLIES_CAP}`.",
            ),
            (
                f"/repliescap {MAX_REPLIES_CAP + 1}",
                f"Allowed values range from {MIN_REPLIES_CAP} to {MAX_REPLIES_CAP}.",
            ),
        ]

        for text, expected_answer in cases:
            with self.subTest(text=text):
                message = FakeMessage(text)
                with (
                    patch.object(
                        commands,
                        "is_user_admin",
                        AsyncMock(return_value=True),
                    ),
                    patch.object(
                        commands,
                        "get_or_create_group",
                        AsyncMock(return_value=GROUP_ID),
                    ) as get_group,
                    patch.object(
                        commands,
                        "set_replies_cap",
                        AsyncMock(),
                    ) as set_replies_cap,
                ):
                    await commands.cmd_set_replies_cap(message, object())

                get_group.assert_awaited_once_with(GROUP_CHAT_ID)
                set_replies_cap.assert_not_called()
                self.assertEqual(message.answers, [expected_answer])

    async def test_repliescap_without_value_reports_current_cap(self):
        message = FakeMessage("/repliescap")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ) as get_group,
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"replies_cap": 9}),
            ) as get_settings,
            patch.object(
                commands,
                "set_replies_cap",
                AsyncMock(),
            ) as set_replies_cap,
        ):
            await commands.cmd_set_replies_cap(message, object())

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        get_settings.assert_awaited_once_with(GROUP_ID)
        set_replies_cap.assert_not_called()
        self.assertEqual(
            message.answers,
            ["Current replies cap is 9. Use `/repliescap <2-20>`."],
        )


class RedirectionGroupAdapterTests(unittest.TestCase):
    def test_parse_redirection_group_uses_public_group_parser(self):
        self.assertEqual(
            commands._parse_redirection_group("@My_Group123"),
            "@my_group123",
        )
        self.assertEqual(
            commands._parse_redirection_group("https://t.me/MyGroup123/"),
            "@mygroup123",
        )
        self.assertEqual(
            commands._parse_redirection_group(
                "https://web.telegram.org/k/#@My_Group123"
            ),
            "@my_group123",
        )
        self.assertIsNone(commands._parse_redirection_group("@abcd"))
        self.assertIsNone(commands._parse_redirection_group("https://example.com/MyGroup123"))


class BanReportCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_banreport_accepts_off(self):
        message = FakeMessage("/banreport off")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ) as get_group,
            patch.object(
                commands,
                "set_auto_ban_report_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_ban_report(message, object())

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        set_enabled.assert_awaited_once_with(GROUP_ID, False)
        self.assertEqual(message.answers, ["Ban report off."])

    async def test_banreport_rejects_invalid_value(self):
        message = FakeMessage("/banreport maybe")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ),
            patch.object(
                commands,
                "set_auto_ban_report_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_ban_report(message, object())

        set_enabled.assert_not_called()
        self.assertEqual(message.answers, ["Use `/banreport on` or `/banreport off`."])


if __name__ == "__main__":
    unittest.main()
