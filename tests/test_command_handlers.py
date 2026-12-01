import re
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage

from src.handlers.common import cmd_start
from src.handlers.conversation import commands
from src.handlers.conversation.commands import ABOUT_TEXT
from src.infrastructure.telegram.actors import GROUP_ANONYMOUS_BOT_USER_ID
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
        username=None,
        full_name=None,
        first_name=None,
        last_name=None,
        is_bot=False,
        message_id=1,
        reply_to_message=None,
    ):
        self.message_id = message_id
        self.text = text
        self.chat = SimpleNamespace(id=chat_id, type=chat_type)
        self.from_user = (
            SimpleNamespace(
                id=from_user_id,
                username=username,
                full_name=full_name,
                first_name=first_name,
                last_name=last_name,
                is_bot=is_bot,
            )
            if from_user_id is not None
            else None
        )
        self.sender_chat = (
            SimpleNamespace(id=sender_chat_id) if sender_chat_id is not None else None
        )
        self.reply_to_message = reply_to_message
        self.answers = []
        self.answer_options = []

    async def answer(self, text, **kwargs):
        self.answers.append(text)
        self.answer_options.append(kwargs)


def member_bot(status="member"):
    return SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(status=status)))


class AllowedClientGroupTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.allowed_group_patcher = patch.object(
            commands,
            "is_client_group_allowed",
            AsyncMock(return_value=True),
        )
        self.is_client_group_allowed = self.allowed_group_patcher.start()
        self.addCleanup(self.allowed_group_patcher.stop)


class PublicCommandHandlerTests(AllowedClientGroupTestCase):
    async def test_about_group_reply_targets_the_caller(self):
        message = FakeMessage("/about")
        await commands.cmd_about(message, member_bot())
        (options,) = message.answer_options
        self.assertEqual(options["ephemeral_message_parameters"].receiver_user_id, USER_ID)

    async def test_start_only_replies_to_group_admins(self):
        for status in ("member", "administrator", "creator"):
            with self.subTest(status=status):
                message = FakeMessage("/start")
                bot = SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(status=status)))
                await cmd_start(message, bot)
                bot.get_chat_member.assert_awaited_once_with(GROUP_CHAT_ID, USER_ID)
                if status == "member":
                    self.assertEqual(message.answers, [])
                else:
                    self.assertEqual(message.answer_options, [{}])

    async def test_start_ignores_private_chat_and_other_chat_sender(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock())
        for message in (
            FakeMessage("/start", chat_type="private"),
            FakeMessage("/start", sender_chat_id=-123),
        ):
            with self.subTest(chat=message.chat.type):
                await cmd_start(message, bot)
                self.assertEqual(message.answers, [])
        bot.get_chat_member.assert_not_awaited()

    async def test_group_reply_has_no_public_fallback(self):
        message = FakeMessage("/about")
        message.answer = AsyncMock(
            side_effect=TelegramBadRequest(
                method=SendMessage(chat_id=GROUP_CHAT_ID, text=ABOUT_TEXT),
                message="Ephemeral reply rejected",
            )
        )
        with self.assertRaises(TelegramBadRequest):
            await commands.cmd_about(message, member_bot())
        message.answer.assert_awaited_once()
        self.assertIn("ephemeral_message_parameters", message.answer.await_args.kwargs)

    async def test_anonymous_admin_commands_reply_to_the_group(self):
        bot = member_bot()
        for name, handler in (("about", commands.cmd_about), ("start", cmd_start), ("help", commands.cmd_help)):
            with self.subTest(command=name):
                message = FakeMessage(f"/{name}", sender_chat_id=GROUP_CHAT_ID, is_bot=True)
                await handler(message, bot)
                self.assertEqual(message.answer_options, [{}])
        bot.get_chat_member.assert_not_awaited()

    async def test_karma_denial_targets_the_caller(self):
        self.is_client_group_allowed.return_value = False
        message = FakeMessage("/karma")
        await commands.cmd_karma(message, member_bot())
        self.assertEqual(message.answers, [commands.CLIENT_GROUP_NOT_ALLOWED_MESSAGE])
        (options,) = message.answer_options
        self.assertEqual(options["ephemeral_message_parameters"].receiver_user_id, USER_ID)

    async def test_help_ignores_members_who_type_the_command(self):
        message = FakeMessage("/help")
        bot = SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member")))
        await commands.cmd_help(message, bot)
        bot.get_chat_member.assert_awaited_once_with(GROUP_CHAT_ID, USER_ID)
        self.assertEqual(message.answers, [])

    async def test_help_ignores_private_chat_and_other_chat_sender(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock())
        for message in (
            FakeMessage("/help", chat_type="private"),
            FakeMessage("/help", sender_chat_id=-123),
        ):
            with self.subTest(chat=message.chat.type):
                await commands.cmd_help(message, bot)
                self.assertEqual(message.answers, [])
        bot.get_chat_member.assert_not_awaited()

    async def test_help_sends_command_reference_publicly_for_group_admin(self):
        message = FakeMessage("/help")
        bot = SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(status="administrator")))
        await commands.cmd_help(message, bot)

        bot.get_chat_member.assert_awaited_once_with(GROUP_CHAT_ID, USER_ID)
        self.assertEqual(len(message.answers), 1)
        self.assertEqual(message.answer_options, [{}])
        command_names = set(re.findall(r"/[a-z0-9_]+", message.answers[0]))
        self.assertEqual(
            command_names,
            {
                "/help",
                "/multiagent",
                "/debate_summary",
                "/about",
                "/addclientgroup",
                "/statusconv",
                "/raiting",
                "/karma",
                "/report",
                "/carma",
                "/mute",
                "/ask",
                "/victorina",
                "/victorinathematic",
                "/victorinavotetime",
                "/victorinapin",
                "/startconv",
                "/stopconv",
                "/role",
                "/goal",
                "/periodmsg",
                "/stillsec",
                "/repliescap",
                "/redirgroup",
                "/redirectgroup",
                "/banreport",
                "/censure",
                "/rulesurl",
                "/banlevel",
                "/voteforbanlevel",
            },
        )
        self.assertIn("/help - показать эту справку.", message.answers[0])
        self.assertIn(
            "/statusconv - показать текущие настройки группы.",
            message.answers[0],
        )
        for command_name in (
            "/startconv",
            "/stopconv",
            "/role",
            "/goal",
            "/periodmsg",
            "/stillsec",
            "/repliescap",
            "/redirgroup",
            "/redirectgroup",
            "/banreport",
            "/censure",
            "/rulesurl",
            "/banlevel",
            "/voteforbanlevel",
            "/raiting",
            "/report",
            "/carma",
            "/mute",
            "/ask",
            "/victorina",
            "/victorinathematic",
            "/victorinavotetime",
            "/victorinapin",
            "/statusconv",
            "/help",
            "/about",
            "/addclientgroup",
        ):
            self.assertIn(command_name, message.answers[0])
        self.assertIn(
            "/about - ссылка на исходники и лицензию проекта.",
            message.answers[0],
        )
        self.assertIn(
            "/addclientgroup <group_id> - разрешить боту работать в группе.",
            message.answers[0],
        )
        self.assertIn("/redirectgroup", message.answers[0])
        self.assertIn("/banreport on|off", message.answers[0])
        self.assertIn("/censure on|off", message.answers[0])
        self.assertIn("/rulesurl <url>", message.answers[0])
        self.assertIn("/banlevel <0..100>", message.answers[0])
        self.assertIn("/voteforbanlevel <0..100>", message.answers[0])
        self.assertIn(
            "/raiting - показать топ-30 по карме и вашу карму, доступно админам и участникам с кармой выше 3.",
            message.answers[0],
        )
        self.assertIn(
            "/report - пожаловаться на сообщение ответом на него.",
            message.answers[0],
        )
        self.assertIn(
            "/carma +N, /carma -N или /carma +N @username - изменить карму пользователя.",
            message.answers[0],
        )
        self.assertIn(
            "/mute, /mute 3h или /mute 2d - временно запретить писать пользователю ответом на его сообщение.",
            message.answers[0],
        )
        self.assertIn("/ask - сразу запустить один вопрос викторины.", message.answers[0])
        self.assertIn("/victorina on", message.answers[0])
        self.assertIn("/victorinathematic [текст]", message.answers[0])
        self.assertIn("/victorinavotetime [минуты]", message.answers[0])
        self.assertIn("/victorinapin [on|off]", message.answers[0])

    async def test_about_is_public(self):
        message = FakeMessage("/about", chat_type="private")

        await commands.cmd_about(message, member_bot())

        self.assertEqual(message.answers, [ABOUT_TEXT])

    async def test_add_client_group_allows_owner_and_reads_group_title(self):
        message = FakeMessage(
            "/addclientgroup -100999888777",
            chat_type="private",
            chat_id=USER_ID,
            from_user_id=5281851429,
        )
        bot = SimpleNamespace(
            get_chat=AsyncMock(
                return_value=SimpleNamespace(
                    id=-100999888777,
                    title="Client Group",
                    username="ClientGroup",
                )
            )
        )

        with patch.object(commands, "add_allowed_client_group", AsyncMock()) as add_group:
            await commands.cmd_add_client_group(message, bot)

        bot.get_chat.assert_awaited_once_with(-100999888777)
        add_group.assert_awaited_once_with(
            -100999888777,
            title="Client Group",
            username="ClientGroup",
            added_by_user_id=5281851429,
        )
        self.assertEqual(
            message.answers,
            ["хорошо теперь вы можете добавить меня в группу Client Group"],
        )

    async def test_add_client_group_uses_id_when_chat_metadata_unavailable(self):
        message = FakeMessage(
            "/addclientgroup -100999888777",
            chat_type="private",
            chat_id=USER_ID,
            from_user_id=5281851429,
        )
        bot = SimpleNamespace(get_chat=AsyncMock(side_effect=RuntimeError("not found")))

        with patch.object(commands, "add_allowed_client_group", AsyncMock()) as add_group:
            await commands.cmd_add_client_group(message, bot)

        add_group.assert_awaited_once_with(
            -100999888777,
            title=None,
            username=None,
            added_by_user_id=5281851429,
        )
        self.assertEqual(
            message.answers,
            ["хорошо теперь вы можете добавить меня в группу -100999888777"],
        )

    async def test_add_client_group_allows_second_owner(self):
        message = FakeMessage(
            "/addclientgroup -100999888777",
            chat_type="private",
            chat_id=USER_ID,
            from_user_id=242849534,
        )
        bot = SimpleNamespace(get_chat=AsyncMock(side_effect=RuntimeError("not found")))

        with patch.object(commands, "add_allowed_client_group", AsyncMock()) as add_group:
            await commands.cmd_add_client_group(message, bot)

        add_group.assert_awaited_once_with(
            -100999888777,
            title=None,
            username=None,
            added_by_user_id=242849534,
        )
        self.assertEqual(
            message.answers,
            ["хорошо теперь вы можете добавить меня в группу -100999888777"],
        )

    async def test_add_client_group_rejects_non_owner_and_bad_payload(self):
        non_owner = FakeMessage(
            "/addclientgroup -100999888777",
            chat_type="private",
            chat_id=USER_ID,
            from_user_id=123,
        )
        bad_payload = FakeMessage(
            "/addclientgroup nope",
            chat_type="private",
            chat_id=USER_ID,
            from_user_id=5281851429,
        )
        bot = SimpleNamespace(get_chat=AsyncMock())

        with patch.object(commands, "add_allowed_client_group", AsyncMock()) as add_group:
            await commands.cmd_add_client_group(non_owner, bot)
            await commands.cmd_add_client_group(bad_payload, bot)

        add_group.assert_not_called()
        bot.get_chat.assert_not_called()
        self.assertEqual(non_owner.answers, ["Эта команда доступна только владельцу бота."])
        self.assertEqual(bad_payload.answers, ["Используйте `/addclientgroup group_id`."])

    async def test_statusconv_is_public_in_group_chats(self):
        message = FakeMessage("/statusconv")
        settings = {
            "is_active": True,
            "message_period": 5,
            "inactivity_timeout": 60,
            "replies_cap": 3,
            "redirection_group": "@target_group",
            "auto_ban_report_enabled": False,
            "moderation_censure_enabled": False,
            "moderation_rules_message_url": "https://t.me/group/123",
            "spam_vote_threshold": 0.2,
            "spam_auto_ban_threshold": 0.8,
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
            patch.object(
                commands,
                "DailyQuizRepository",
                return_value=SimpleNamespace(
                    get_group_quiz_settings=AsyncMock(
                        return_value=(False, "power supplies", 12)
                    ),
                    get_group_quiz_pin_enabled=AsyncMock(return_value=False),
                ),
            ),
        ):
            bot = member_bot()
            await commands.cmd_status_conversation(message, bot)

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        get_settings.assert_awaited_once_with(GROUP_ID)
        get_role_goal.assert_awaited_once_with(GROUP_ID)
        bot.get_chat_member.assert_awaited_once_with(GROUP_CHAT_ID, USER_ID)
        self.assertEqual(message.answer_options[0]["ephemeral_message_parameters"].receiver_user_id, USER_ID)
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
                    "Censure: off\n"
                    "Multi-agent: off\n"
                    "Victorina: off\n"
                    "Victorina thematic: power supplies\n"
                    "Victorina vote time: 12 minutes\n"
                    "Victorina pin: off\n"
                    "Rules URL: https://t.me/group/123\n"
                    "Vote for ban level: 20%.\n"
                    "Auto-ban level: 80%.\n"
                    "Current role: Moderator\n"
                    "Current goal: Keep chat useful"
                )
            ],
        )


class RaitingCommandTests(AllowedClientGroupTestCase):
    async def test_admin_karma_is_public_by_username_and_by_reply(self):
        target_message = FakeMessage("Привет", from_user_id=24, username="Anna_24")
        for sender_chat_id in (None, GROUP_CHAT_ID):
            for text, reply in (("/karma @anna_24", None), ("/karma", target_message)):
                with self.subTest(sender_chat_id=sender_chat_id, text=text):
                    message = FakeMessage(text, sender_chat_id=sender_chat_id, reply_to_message=reply)

                    async def get_chat_member(_chat_id, user_id):
                        if user_id == USER_ID:
                            return SimpleNamespace(status="administrator")
                        return SimpleNamespace(status="member", user=target_message.from_user)

                    bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=get_chat_member))
                    with (
                        patch.object(commands, "resolve_telegram_user_id_by_username", AsyncMock(return_value=24)),
                        patch.object(commands, "GroupMemberStateRepository") as repository,
                    ):
                        lookup = repository.return_value.get_group_member_state = AsyncMock(
                            return_value=SimpleNamespace(karma=8),
                        )
                        await commands.cmd_karma(message, bot)
                    lookup.assert_awaited_once_with(GROUP_CHAT_ID, 24)
                    self.assertEqual(message.answers, ["Карма @Anna_24 в этой группе: 8."])
                    self.assertEqual(message.answer_options, [{}])

    async def test_anonymous_admin_raiting_omits_personal_state(self):
        message = FakeMessage("/raiting", sender_chat_id=GROUP_CHAT_ID, is_bot=True)
        bot = member_bot()
        repo = SimpleNamespace(
            list_top_group_member_states=AsyncMock(return_value=[]),
            get_group_member_state=AsyncMock(),
            get_knowledge_crumbs=AsyncMock(return_value={}),
        )
        with patch.object(commands, "GroupMemberStateRepository", return_value=repo):
            await commands.cmd_raiting(message, bot)
        repo.get_group_member_state.assert_not_awaited()
        bot.get_chat_member.assert_not_awaited()
        self.assertEqual(message.answers, ["Топ кармы:\nПока пусто."])
        self.assertEqual(message.answer_options, [{}])

    async def test_karma_reply_reads_group_local_score(self):
        reply = FakeMessage("Привет", from_user_id=24, full_name="Анна")
        message = FakeMessage("/karma", reply_to_message=reply)
        with patch.object(commands, "GroupMemberStateRepository") as repository:
            lookup = repository.return_value.get_group_member_state = AsyncMock(
                side_effect=[SimpleNamespace(karma=4), SimpleNamespace(karma=-3)],
            )
            await commands.cmd_karma(message, member_bot())

        self.assertEqual(lookup.await_args_list, [call(GROUP_CHAT_ID, USER_ID), call(GROUP_CHAT_ID, 24)])
        self.assertEqual(message.answers, ["Карма Анна в этой группе: -3."])

    async def test_karma_by_username_verifies_member_and_defaults_to_zero(self):
        message = FakeMessage("/karma@brigadir_bot @Anna_24")
        user = FakeMessage("Привет", from_user_id=24, username="Anna_24").from_user
        bot = SimpleNamespace(get_chat_member=AsyncMock(
            return_value=SimpleNamespace(status="member", user=user),
        ))
        with (
            patch.object(commands, "resolve_telegram_user_id_by_username", AsyncMock(return_value=24)) as resolve,
            patch.object(commands, "GroupMemberStateRepository") as repository,
        ):
            lookup = repository.return_value.get_group_member_state = AsyncMock(
                side_effect=[SimpleNamespace(karma=4), None],
            )
            await commands.cmd_karma(message, bot)

        resolve.assert_awaited_once_with("@anna_24")
        self.assertEqual(bot.get_chat_member.await_args_list, [call(GROUP_CHAT_ID, USER_ID), call(GROUP_CHAT_ID, 24)])
        self.assertEqual(lookup.await_args_list, [call(GROUP_CHAT_ID, USER_ID), call(GROUP_CHAT_ID, 24)])
        self.assertEqual(message.answers, ["Карма @Anna_24 в этой группе: 0."])

    async def test_karma_denies_other_score_at_threshold_or_without_record(self):
        for state in (None, SimpleNamespace(karma=3)):
            with self.subTest(state=state):
                reply = FakeMessage("Привет", from_user_id=24, full_name="Анна")
                message = FakeMessage("/karma", reply_to_message=reply)
                with patch.object(commands, "GroupMemberStateRepository") as repository:
                    lookup = repository.return_value.get_group_member_state = AsyncMock(return_value=state)
                    await commands.cmd_karma(message, member_bot())

                lookup.assert_awaited_once_with(GROUP_CHAT_ID, USER_ID)
                self.assertIn("должна быть выше 3", message.answers[0])
                (options,) = message.answer_options
                self.assertEqual(options["ephemeral_message_parameters"].receiver_user_id, USER_ID)

    async def test_own_karma_allows_low_or_missing_score(self):
        own_message = FakeMessage("Привет", username="Own_24")
        requests = (
            FakeMessage("/karma @own_24", username="Own_24"),
            FakeMessage("/karma", reply_to_message=own_message),
        )
        for message, state, expected_score in zip(requests, (SimpleNamespace(karma=3), None), (3, 0)):
            with self.subTest(text=message.text):
                bot = member_bot()
                with patch.object(commands, "GroupMemberStateRepository") as repository:
                    lookup = repository.return_value.get_group_member_state = AsyncMock(return_value=state)
                    await commands.cmd_karma(message, bot)

                lookup.assert_awaited_once_with(GROUP_CHAT_ID, USER_ID)
                bot.get_chat_member.assert_awaited_once_with(GROUP_CHAT_ID, USER_ID)
                self.assertEqual(message.answers, [f"Карма @Own_24 в этой группе: {expected_score}."])

    async def test_karma_rejects_stale_username_and_former_member(self):
        for status, username in (("member", "NewName"), ("left", "Anna_24")):
            with self.subTest(status=status, username=username):
                message = FakeMessage("/karma @Anna_24")
                user = FakeMessage("Привет", from_user_id=24, username=username).from_user
                bot = SimpleNamespace(get_chat_member=AsyncMock(
                    return_value=SimpleNamespace(status=status, user=user),
                ))
                with (
                    patch.object(commands, "resolve_telegram_user_id_by_username", AsyncMock(return_value=24)),
                    patch.object(commands, "GroupMemberStateRepository") as repository,
                ):
                    await commands.cmd_karma(message, bot)

                repository.assert_not_called()
                self.assertIn("Ответьте командой /karma", message.answers[0])

    async def test_karma_rejects_channel_reply(self):
        reply = FakeMessage("Привет", sender_chat_id=-123)
        message = FakeMessage("/karma", reply_to_message=reply)
        with patch.object(commands, "GroupMemberStateRepository") as repository:
            await commands.cmd_karma(message, member_bot())

        repository.assert_not_called()
        self.assertIn("отправленное пользователем", message.answers[0])

    async def test_raiting_shows_top_users_and_own_karma(self):
        message = FakeMessage("/raiting", from_user_id=200, full_name="Current User")
        async def get_chat_member(_chat_id, user_id):
            users = {
                101: SimpleNamespace(
                    id=101,
                    username="alice",
                    full_name="Alice Smith",
                    first_name="Alice",
                    last_name="Smith",
                ),
                200: SimpleNamespace(
                    id=200,
                    username=None,
                    full_name="Current User",
                    first_name="Current",
                    last_name="User",
                ),
            }
            return SimpleNamespace(status="member", user=users[user_id])

        repo = SimpleNamespace(
            list_top_group_member_states=AsyncMock(
                return_value=[
                    SimpleNamespace(
                        telegram_user_id=101,
                        karma=19,
                        actor=SimpleNamespace(display_name="Alice"),
                    ),
                    SimpleNamespace(
                        telegram_user_id=200,
                        karma=4,
                        actor=SimpleNamespace(display_name=None),
                    ),
                ]
            ),
            get_group_member_state=AsyncMock(
                return_value=SimpleNamespace(
                    telegram_user_id=200,
                    karma=4,
                    actor=SimpleNamespace(display_name=None),
                )
            ),
            get_knowledge_crumbs=AsyncMock(return_value={101: 7, 200: 2}),
        )
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(side_effect=get_chat_member)
        )

        with (
            patch.object(commands, "GroupMemberStateRepository", return_value=repo),
        ):
            await commands.cmd_raiting(message, bot)

        repo.list_top_group_member_states.assert_awaited_once_with(GROUP_CHAT_ID, limit=30)
        repo.get_group_member_state.assert_awaited_once_with(GROUP_CHAT_ID, 200)
        repo.get_knowledge_crumbs.assert_awaited_once_with(GROUP_CHAT_ID, {101, 200})
        self.assertEqual(bot.get_chat_member.await_count, 3)
        self.assertEqual(
            message.answers,
            [
                (
                    "Топ кармы:\n"
                    "1. Alice Smith (@alice) — 19 кармы, 7 крупиц знаний\n"
                    "2. Current User — 4 кармы, 2 крупиц знаний\n"
                    "\n"
                    "Ваша карма: 4. Крупицы знаний: 2."
                )
            ],
        )

    async def test_raiting_is_silent_at_or_below_threshold(self):
        for karma in (None, 0, 2, 3):
            with self.subTest(karma=karma):
                message = FakeMessage("/raiting")
                state = None if karma is None else SimpleNamespace(karma=karma)
                repo = SimpleNamespace(
                    get_group_member_state=AsyncMock(return_value=state),
                    list_top_group_member_states=AsyncMock(),
                    get_knowledge_crumbs=AsyncMock(),
                )
                bot = member_bot()
                with patch.object(commands, "GroupMemberStateRepository", return_value=repo):
                    await commands.cmd_raiting(message, bot)

                repo.get_group_member_state.assert_awaited_once_with(GROUP_CHAT_ID, USER_ID)
                repo.list_top_group_member_states.assert_not_awaited()
                repo.get_knowledge_crumbs.assert_not_awaited()
                bot.get_chat_member.assert_awaited_once_with(GROUP_CHAT_ID, USER_ID)
                self.assertEqual(message.answers, [])

    async def test_raiting_ignores_unrecognized_sender(self):
        for sender in (
            {"from_user_id": None},
            {"sender_chat_id": -123},
            {"is_bot": True},
        ):
            with self.subTest(sender=sender):
                message = FakeMessage("/raiting", **sender)
                bot = member_bot()

                with patch.object(commands, "GroupMemberStateRepository") as repository:
                    await commands.cmd_raiting(message, bot)

                repository.assert_not_called()
                bot.get_chat_member.assert_not_called()
                self.assertEqual(message.answers, [])

    async def test_raiting_rejects_non_allowed_client_group(self):
        message = FakeMessage("/raiting")
        bot = member_bot()
        self.is_client_group_allowed.return_value = False

        with patch.object(commands, "GroupMemberStateRepository") as repository:
            await commands.cmd_raiting(message, bot)

        repository.assert_not_called()
        bot.get_chat_member.assert_not_called()
        self.assertEqual(message.answers, [])

    async def test_report_starts_manual_spam_vote_for_replied_normal_user_message(self):
        replied = SimpleNamespace(
            message_id=55,
            sender_chat=None,
            from_user=SimpleNamespace(id=101, is_bot=False),
        )
        message = FakeMessage("/report", reply_to_message=replied)
        bot = SimpleNamespace()

        with (
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"is_active": True}),
            ),
            patch.object(commands, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(
                commands,
                "start_manual_report_vote_session",
                AsyncMock(),
            ) as start_vote,
        ):
            await commands.cmd_report(message, bot)

        start_vote.assert_awaited_once_with(message, bot)
        self.assertEqual(message.answers, [])

    async def test_report_requires_reply(self):
        message = FakeMessage("/report")

        await commands.cmd_report(message, SimpleNamespace())

        self.assertEqual(
            message.answers,
            ["Ответьте командой /report на сообщение, которое нужно проверить."],
        )

    async def test_report_rejects_sender_chat_targets(self):
        cases = (
            SimpleNamespace(
                message_id=55,
                sender_chat=SimpleNamespace(id=GROUP_CHAT_ID),
                from_user=None,
            ),
        )
        for replied in cases:
            with self.subTest(replied=replied):
                message = FakeMessage("/report", reply_to_message=replied)
                with (
                    patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
                    patch.object(
                        commands,
                        "get_conversation_settings",
                        AsyncMock(return_value={"is_active": True}),
                    ),
                    patch.object(
                        commands,
                        "start_manual_report_vote_session",
                        AsyncMock(),
                    ) as start_vote,
                ):
                    await commands.cmd_report(message, SimpleNamespace())

                start_vote.assert_not_called()
                self.assertEqual(message.answers, ["На это сообщение нельзя пожаловаться."])

    async def test_report_allows_bot_target(self):
        replied = SimpleNamespace(
            message_id=55,
            sender_chat=None,
            from_user=SimpleNamespace(id=101, is_bot=True),
        )
        message = FakeMessage("/report", reply_to_message=replied)
        bot = SimpleNamespace()

        with (
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"is_active": True}),
            ),
            patch.object(commands, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(commands, "start_manual_report_vote_session", AsyncMock()) as start_vote,
        ):
            await commands.cmd_report(message, bot)

        start_vote.assert_awaited_once_with(message, bot)
        self.assertEqual(message.answers, [])

    async def test_report_rejects_admin_target(self):
        replied = SimpleNamespace(
            message_id=55,
            sender_chat=None,
            from_user=SimpleNamespace(id=101, is_bot=False),
        )
        message = FakeMessage("/report", reply_to_message=replied)

        with (
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"is_active": True}),
            ),
            patch.object(commands, "try_is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "start_manual_report_vote_session", AsyncMock()) as start_vote,
        ):
            await commands.cmd_report(message, SimpleNamespace())

        start_vote.assert_not_called()
        self.assertEqual(message.answers, ["На это сообщение нельзя пожаловаться."])

    async def test_raiting_falls_back_to_id_only_when_telegram_lookup_fails(self):
        message = FakeMessage("/raiting")
        repo = SimpleNamespace(
            list_top_group_member_states=AsyncMock(
                return_value=[
                    SimpleNamespace(
                        telegram_user_id=101,
                        karma=9,
                        actor=SimpleNamespace(display_name=None),
                    ),
                ]
            ),
            get_group_member_state=AsyncMock(
                return_value=SimpleNamespace(telegram_user_id=USER_ID, karma=11),
            ),
            get_knowledge_crumbs=AsyncMock(return_value={101: 0, USER_ID: 0}),
        )
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=RuntimeError("not found")))

        with patch.object(commands, "GroupMemberStateRepository", return_value=repo):
            await commands.cmd_raiting(message, bot)

        self.assertIn("1. Пользователь 101 — 9", message.answers[0])


class ReportCommandTests(AllowedClientGroupTestCase):
    def make_reply(self, *, is_bot=False, sender_chat=None, author_id=42):
        return SimpleNamespace(
            message_id=55,
            text="reported",
            caption=None,
            chat=SimpleNamespace(id=GROUP_CHAT_ID, title="Group", type="supergroup"),
            from_user=SimpleNamespace(
                id=author_id,
                username="target",
                full_name="Target User",
                is_bot=is_bot,
            ),
            sender_chat=sender_chat,
        )

    async def test_report_starts_manual_vote_for_normal_replied_message(self):
        message = FakeMessage(
            "/report",
            reply_to_message=self.make_reply(),
            full_name="Reporter",
        )
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member"))
        )

        with (
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ) as get_group,
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"is_active": True}),
            ) as get_settings,
            patch.object(
                commands,
                "start_manual_report_vote_session",
                AsyncMock(),
            ) as start_vote,
        ):
            await commands.cmd_report(message, bot)

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        get_settings.assert_awaited_once_with(GROUP_ID)
        bot.get_chat_member.assert_awaited_once_with(GROUP_CHAT_ID, 42)
        start_vote.assert_awaited_once_with(message, bot)
        self.assertEqual(message.answers, [])

    async def test_report_allows_group_anonymous_bot_initiator(self):
        message = FakeMessage(
            "/report",
            from_user_id=GROUP_ANONYMOUS_BOT_USER_ID,
            sender_chat_id=GROUP_CHAT_ID,
            full_name="GroupAnonymousBot",
            is_bot=True,
            reply_to_message=self.make_reply(),
        )
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member"))
        )

        with (
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"is_active": True}),
            ),
            patch.object(
                commands,
                "start_manual_report_vote_session",
                AsyncMock(),
            ) as start_vote,
        ):
            await commands.cmd_report(message, bot)

        bot.get_chat_member.assert_awaited_once_with(GROUP_CHAT_ID, 42)
        start_vote.assert_awaited_once_with(message, bot)
        self.assertEqual(message.answers, [])

    async def test_report_rejects_other_bot_initiator(self):
        message = FakeMessage(
            "/report",
            from_user_id=999,
            is_bot=True,
            reply_to_message=self.make_reply(),
        )
        bot = SimpleNamespace(get_chat_member=AsyncMock())

        with patch.object(
            commands,
            "start_manual_report_vote_session",
            AsyncMock(),
        ) as start_vote:
            await commands.cmd_report(message, bot)

        bot.get_chat_member.assert_not_called()
        start_vote.assert_not_called()
        self.assertEqual(message.answers, ["Не могу определить пользователя для жалобы."])

    async def test_report_requires_reply_and_active_conversation_mode(self):
        no_reply = FakeMessage("/report")
        await commands.cmd_report(no_reply, object())
        self.assertEqual(
            no_reply.answers,
            ["Ответьте командой /report на сообщение, которое нужно проверить."],
        )

        inactive = FakeMessage("/report", reply_to_message=self.make_reply())
        with (
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"is_active": False}),
            ),
            patch.object(commands, "start_manual_report_vote_session", AsyncMock()) as start_vote,
        ):
            await commands.cmd_report(inactive, object())

        start_vote.assert_not_called()
        self.assertEqual(
            inactive.answers,
            ["Жалобы доступны только при включенном разговорном режиме."],
        )

    async def test_report_rejects_ineligible_report_targets(self):
        cases = [
            self.make_reply(sender_chat=SimpleNamespace(id=GROUP_CHAT_ID, title="Group")),
            SimpleNamespace(
                message_id=55,
                text="anonymous",
                caption=None,
                chat=SimpleNamespace(id=GROUP_CHAT_ID, title="Group", type="supergroup"),
                from_user=None,
                sender_chat=None,
            ),
        ]

        for reply in cases:
            with self.subTest(reply=reply):
                message = FakeMessage("/report", reply_to_message=reply)
                with (
                    patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
                    patch.object(
                        commands,
                        "get_conversation_settings",
                        AsyncMock(return_value={"is_active": True}),
                    ),
                    patch.object(
                        commands,
                        "start_manual_report_vote_session",
                        AsyncMock(),
                    ) as start_vote,
                ):
                    await commands.cmd_report(message, object())

                start_vote.assert_not_called()
                self.assertEqual(message.answers, ["На это сообщение нельзя пожаловаться."])

    async def test_report_allows_bot_report_targets(self):
        message = FakeMessage("/report", reply_to_message=self.make_reply(is_bot=True))
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member"))
        )

        with (
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"is_active": True}),
            ),
            patch.object(
                commands,
                "start_manual_report_vote_session",
                AsyncMock(),
            ) as start_vote,
        ):
            await commands.cmd_report(message, bot)

        start_vote.assert_awaited_once_with(message, bot)
        self.assertEqual(message.answers, [])

    async def test_report_rejects_admin_targets(self):
        message = FakeMessage("/report", reply_to_message=self.make_reply())
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="administrator"))
        )

        with (
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"is_active": True}),
            ),
            patch.object(commands, "start_manual_report_vote_session", AsyncMock()) as start_vote,
        ):
            await commands.cmd_report(message, bot)

        start_vote.assert_not_called()
        self.assertEqual(message.answers, ["На это сообщение нельзя пожаловаться."])


class CarmaCommandTests(AllowedClientGroupTestCase):
    def make_reply(self, *, is_bot=False, sender_chat=None, author_id=42):
        return SimpleNamespace(
            message_id=55,
            text="target",
            caption=None,
            chat=SimpleNamespace(id=GROUP_CHAT_ID, title="Group", type="supergroup"),
            from_user=SimpleNamespace(
                id=author_id,
                username="target",
                full_name="Target User",
                is_bot=is_bot,
            ),
            sender_chat=sender_chat,
        )

    async def test_carma_adjusts_replied_user_karma_for_admin(self):
        message = FakeMessage(
            "/carma -15",
            message_id=90,
            reply_to_message=self.make_reply(),
        )
        bot = object()
        result = SimpleNamespace(
            processed=True,
            event=SimpleNamespace(karma_delta=-15),
            reputation=SimpleNamespace(karma=-10),
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "process_manual_karma_adjustment_signal",
                AsyncMock(return_value=result),
            ) as process_adjustment,
        ):
            await commands.cmd_adjust_carma(message, bot)

        process_adjustment.assert_awaited_once_with(
            telegram_chat_id=GROUP_CHAT_ID,
            command_message_id=90,
            actor_user_id=USER_ID,
            target_user_id=42,
            replied_message_id=55,
            karma_delta=-15,
        )
        self.assertEqual(message.answers, ["Карма @target изменена на -15. Текущая карма: -10."])

    async def test_carma_rejects_non_admin(self):
        message = FakeMessage("/carma +5", reply_to_message=self.make_reply())

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=False)),
            patch.object(
                commands,
                "process_manual_karma_adjustment_signal",
                AsyncMock(),
            ) as process_adjustment,
        ):
            await commands.cmd_adjust_carma(message, object())

        process_adjustment.assert_not_called()
        self.assertEqual(message.answers, [ADMIN_ONLY_MESSAGE])

    async def test_carma_adjusts_known_username_for_admin_without_reply(self):
        message = FakeMessage("/carma +25 @TargetUser", message_id=91)
        result = SimpleNamespace(
            processed=True,
            event=SimpleNamespace(karma_delta=25),
            reputation=SimpleNamespace(karma=40),
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "resolve_telegram_user_id_by_username",
                AsyncMock(return_value=42),
            ) as resolve_username,
            patch.object(
                commands,
                "process_manual_karma_adjustment_signal",
                AsyncMock(return_value=result),
            ) as process_adjustment,
        ):
            await commands.cmd_adjust_carma(message, object())

        resolve_username.assert_awaited_once_with("@targetuser")
        process_adjustment.assert_awaited_once_with(
            telegram_chat_id=GROUP_CHAT_ID,
            command_message_id=91,
            actor_user_id=USER_ID,
            target_user_id=42,
            replied_message_id=None,
            karma_delta=25,
        )
        self.assertEqual(message.answers, ["Карма @targetuser изменена на +25. Текущая карма: 40."])

    async def test_carma_rejects_unknown_username(self):
        message = FakeMessage("/carma -5 @missing_user")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "resolve_telegram_user_id_by_username",
                AsyncMock(return_value=None),
            ),
            patch.object(
                commands,
                "process_manual_karma_adjustment_signal",
                AsyncMock(),
            ) as process_adjustment,
        ):
            await commands.cmd_adjust_carma(message, object())

        process_adjustment.assert_not_called()
        self.assertEqual(
            message.answers,
            ["Не знаю пользователя @missing_user. Используйте /carma reply на его сообщение."],
        )

    async def test_carma_rejects_malformed_and_zero_delta(self):
        for text in ("/carma", "/carma 5", "/carma +0", "/carma +abc", "/carma +5 target"):
            with self.subTest(text=text):
                message = FakeMessage(text, reply_to_message=self.make_reply())
                with (
                    patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
                    patch.object(
                        commands,
                        "process_manual_karma_adjustment_signal",
                        AsyncMock(),
                    ) as process_adjustment,
                ):
                    await commands.cmd_adjust_carma(message, object())

                process_adjustment.assert_not_called()
                self.assertEqual(
                    message.answers,
                    ["Используйте `/carma +N`, `/carma -N` или `/carma +N @username`."],
                )

    async def test_carma_requires_reply_to_normal_user_message(self):
        cases = (
            (None, "Ответьте командой /carma на сообщение пользователя."),
            (
                self.make_reply(sender_chat=SimpleNamespace(id=GROUP_CHAT_ID)),
                "Карму можно менять только пользователям.",
            ),
            (self.make_reply(is_bot=True), "Карму можно менять только пользователям."),
        )

        for reply, expected_answer in cases:
            with self.subTest(reply=reply):
                message = FakeMessage("/carma +5", reply_to_message=reply)
                with (
                    patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
                    patch.object(
                        commands,
                        "process_manual_karma_adjustment_signal",
                        AsyncMock(),
                    ) as process_adjustment,
                ):
                    await commands.cmd_adjust_carma(message, object())

                process_adjustment.assert_not_called()
                self.assertEqual(message.answers, [expected_answer])


class MuteCommandTests(AllowedClientGroupTestCase):
    def make_reply(self, *, is_bot=False, sender_chat=None, author_id=42):
        return SimpleNamespace(
            message_id=55,
            text="target",
            caption=None,
            chat=SimpleNamespace(id=GROUP_CHAT_ID, title="Group", type="supergroup"),
            from_user=SimpleNamespace(
                id=author_id,
                username="target",
                full_name="Target User",
                is_bot=is_bot,
            ),
            sender_chat=sender_chat,
        )

    async def test_mute_defaults_to_one_day_without_karma_penalty(self):
        message = FakeMessage(
            "/mute",
            message_id=90,
            reply_to_message=self.make_reply(),
        )
        bot = object()
        mute_result = SimpleNamespace(succeeded=True, status="ok")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(
                commands,
                "mute_chat_member_until",
                AsyncMock(return_value=mute_result),
            ) as mute_until,
            patch.object(
                commands,
                "process_manual_karma_adjustment_signal",
                AsyncMock(),
            ) as process_adjustment,
        ):
            await commands.cmd_mute(message, bot)

        self.assertEqual(mute_until.await_count, 1)
        args = mute_until.await_args.args
        self.assertEqual(args[:3], (bot, GROUP_CHAT_ID, 42))
        self.assertIsNotNone(args[3].tzinfo)
        process_adjustment.assert_not_called()
        self.assertEqual(
            message.answers,
            ["пользователь сможет писать в чат через 1 день."],
        )

    async def test_mute_longer_than_one_day_applies_karma_penalty_after_success(self):
        message = FakeMessage(
            "/mute 2d",
            message_id=90,
            reply_to_message=self.make_reply(),
        )
        bot = object()
        mute_result = SimpleNamespace(succeeded=True, status="ok")
        karma_result = SimpleNamespace(
            processed=True,
            event=SimpleNamespace(karma_delta=-2),
            reputation=SimpleNamespace(karma=-8),
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(
                commands,
                "mute_chat_member_until",
                AsyncMock(return_value=mute_result),
            ) as mute_until,
            patch.object(
                commands,
                "process_manual_karma_adjustment_signal",
                AsyncMock(return_value=karma_result),
            ) as process_adjustment,
        ):
            await commands.cmd_mute(message, bot)

        self.assertEqual(mute_until.await_args.args[:3], (bot, GROUP_CHAT_ID, 42))
        process_adjustment.assert_awaited_once_with(
            telegram_chat_id=GROUP_CHAT_ID,
            command_message_id=90,
            actor_user_id=USER_ID,
            target_user_id=42,
            replied_message_id=55,
            karma_delta=-2,
        )
        self.assertEqual(
            message.answers,
            [
                "пользователь сможет писать в чат через 2 дня. Теперь его рейтинг -8"
            ],
        )

    async def test_mute_25_hours_penalizes_two_days(self):
        message = FakeMessage(
            "/mute 25h",
            message_id=91,
            reply_to_message=self.make_reply(),
        )
        karma_result = SimpleNamespace(
            processed=True,
            event=SimpleNamespace(karma_delta=-2),
            reputation=SimpleNamespace(karma=3),
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(
                commands,
                "mute_chat_member_until",
                AsyncMock(return_value=SimpleNamespace(succeeded=True, status="ok")),
            ),
            patch.object(
                commands,
                "process_manual_karma_adjustment_signal",
                AsyncMock(return_value=karma_result),
            ) as process_adjustment,
        ):
            await commands.cmd_mute(message, object())

        self.assertEqual(process_adjustment.await_args.kwargs["karma_delta"], -2)
        self.assertEqual(
            message.answers,
            [
                "пользователь сможет писать в чат через 2 дня. Теперь его рейтинг 3"
            ],
        )

    async def test_mute_applies_no_karma_penalty_when_telegram_mute_fails(self):
        message = FakeMessage(
            "/mute 2d",
            reply_to_message=self.make_reply(),
        )
        mute_result = SimpleNamespace(
            succeeded=False,
            status="failed_missing_permissions",
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(
                commands,
                "mute_chat_member_until",
                AsyncMock(return_value=mute_result),
            ),
            patch.object(
                commands,
                "process_manual_karma_adjustment_signal",
                AsyncMock(),
            ) as process_adjustment,
        ):
            await commands.cmd_mute(message, object())

        process_adjustment.assert_not_called()
        self.assertEqual(
            message.answers,
            ["Не удалось замутить пользователя: у бота нет прав."],
        )

    async def test_mute_rejects_non_admin(self):
        message = FakeMessage("/mute", reply_to_message=self.make_reply())

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=False)),
            patch.object(commands, "mute_chat_member_until", AsyncMock()) as mute_until,
        ):
            await commands.cmd_mute(message, object())

        mute_until.assert_not_called()
        self.assertEqual(message.answers, [ADMIN_ONLY_MESSAGE])

    async def test_mute_rejects_invalid_duration(self):
        for text in ("/mute 0h", "/mute -1d", "/mute 1w", "/mute 1.5h", "/mute 1h extra"):
            with self.subTest(text=text):
                message = FakeMessage(text, reply_to_message=self.make_reply())
                with (
                    patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
                    patch.object(commands, "mute_chat_member_until", AsyncMock()) as mute_until,
                ):
                    await commands.cmd_mute(message, object())

                mute_until.assert_not_called()
                self.assertEqual(
                    message.answers,
                    ["Используйте `/mute`, `/mute 3h` или `/mute 2d`."],
                )

    async def test_mute_requires_reply_to_normal_user_message(self):
        cases = (
            (None, "Ответьте командой /mute на сообщение пользователя."),
            (
                self.make_reply(sender_chat=SimpleNamespace(id=GROUP_CHAT_ID)),
                "Мутить можно только пользователей.",
            ),
            (self.make_reply(is_bot=True), "Мутить можно только пользователей."),
        )

        for reply, expected_answer in cases:
            with self.subTest(reply=reply):
                message = FakeMessage("/mute", reply_to_message=reply)
                with (
                    patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
                    patch.object(commands, "mute_chat_member_until", AsyncMock()) as mute_until,
                ):
                    await commands.cmd_mute(message, object())

                mute_until.assert_not_called()
                self.assertEqual(message.answers, [expected_answer])

    async def test_mute_rejects_admin_target(self):
        message = FakeMessage("/mute", reply_to_message=self.make_reply())

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "try_is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "mute_chat_member_until", AsyncMock()) as mute_until,
        ):
            await commands.cmd_mute(message, object())

        mute_until.assert_not_called()
        self.assertEqual(message.answers, ["Администраторов мутить нельзя."])


class QuizAdminCommandTests(AllowedClientGroupTestCase):
    async def test_victorina_toggles_current_state_without_argument(self):
        message = FakeMessage("/victorina")
        quiz_repo = SimpleNamespace(
            get_group_quiz_settings=AsyncMock(return_value=(True, None, 10)),
            set_group_quiz_enabled=AsyncMock(),
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina(message, object())

        quiz_repo.set_group_quiz_enabled.assert_awaited_once_with(
            group_id=GROUP_ID,
            enabled=False,
        )
        self.assertEqual(message.answers, ["Викторина выключена."])

    async def test_victorina_accepts_on_off_arguments(self):
        cases = (
            ("/victorina on", True, "Викторина включена."),
            ("/victorina off", False, "Викторина выключена."),
        )
        for text, enabled, expected_answer in cases:
            with self.subTest(text=text):
                message = FakeMessage(text)
                quiz_repo = SimpleNamespace(
                    get_group_quiz_settings=AsyncMock(
                        return_value=(not enabled, None, 10)
                    ),
                    set_group_quiz_enabled=AsyncMock(),
                )
                with (
                    patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
                    patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
                    patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
                ):
                    await commands.cmd_set_victorina(message, object())

                quiz_repo.set_group_quiz_enabled.assert_awaited_once_with(
                    group_id=GROUP_ID,
                    enabled=enabled,
                )
                self.assertEqual(message.answers, [expected_answer])

    async def test_victorina_rejects_invalid_argument_and_non_admin(self):
        invalid = FakeMessage("/victorina maybe")
        non_admin = FakeMessage("/victorina off")
        quiz_repo = SimpleNamespace(
            get_group_quiz_settings=AsyncMock(),
            set_group_quiz_enabled=AsyncMock(),
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina(invalid, object())

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=False)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina(non_admin, object())

        quiz_repo.set_group_quiz_enabled.assert_not_called()
        self.assertEqual(
            invalid.answers,
            ["Используйте `/victorina`, `/victorina on` или `/victorina off`."],
        )
        self.assertEqual(non_admin.answers, [ADMIN_ONLY_MESSAGE])

    async def test_ask_starts_one_quiz_immediately(self):
        message = FakeMessage("/ask")
        bot = object()

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "send_daily_quiz_now", AsyncMock()) as send_quiz,
        ):
            await commands.cmd_ask_quiz(message, bot)

        send_quiz.assert_awaited_once_with(bot, telegram_chat_id=GROUP_CHAT_ID)
        self.assertEqual(message.answers, [])

    async def test_ask_reports_start_failure(self):
        message = FakeMessage("/ask")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "send_daily_quiz_now",
                AsyncMock(side_effect=RuntimeError("provider failed")),
            ),
        ):
            await commands.cmd_ask_quiz(message, object())

        self.assertEqual(message.answers, ["Не удалось запустить викторину."])

    async def test_victorinathematic_sets_and_shows_current_value(self):
        show_message = FakeMessage("/victorinathematic")
        set_message = FakeMessage("/victorinathematic импульсные блоки питания")
        quiz_repo = SimpleNamespace(
            get_group_quiz_settings=AsyncMock(return_value=(True, "АЦП и шум", 10)),
            set_group_quiz_thematic=AsyncMock(),
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina_thematic(show_message, object())
            await commands.cmd_set_victorina_thematic(set_message, object())

        quiz_repo.set_group_quiz_thematic.assert_awaited_once_with(
            group_id=GROUP_ID,
            thematic="импульсные блоки питания",
        )
        self.assertEqual(
            show_message.answers,
            ["Текущая тематика викторины: АЦП и шум."],
        )
        self.assertEqual(
            set_message.answers,
            ["Тематика викторины обновлена: импульсные блоки питания"],
        )

    async def test_victorinathematic_rejects_too_long_text(self):
        message = FakeMessage("/victorinathematic " + "x" * 513)
        quiz_repo = SimpleNamespace(set_group_quiz_thematic=AsyncMock())

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina_thematic(message, object())

        quiz_repo.set_group_quiz_thematic.assert_not_called()
        self.assertEqual(
            message.answers,
            ["Тематика викторины должна быть не длиннее 512 символов."],
        )

    async def test_victorinavotetime_sets_and_shows_current_value(self):
        show_message = FakeMessage("/victorinavotetime")
        set_message = FakeMessage("/victorinavotetime 300")
        quiz_repo = SimpleNamespace(
            get_group_quiz_settings=AsyncMock(return_value=(True, None, 8)),
            set_group_quiz_vote_time_minutes=AsyncMock(),
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina_vote_time(show_message, object())
            await commands.cmd_set_victorina_vote_time(set_message, object())

        quiz_repo.set_group_quiz_vote_time_minutes.assert_awaited_once_with(
            group_id=GROUP_ID,
            vote_time_minutes=300,
        )
        self.assertEqual(
            show_message.answers,
            ["Текущее время голосования викторины: 8 минут."],
        )
        self.assertEqual(
            set_message.answers,
            ["Время голосования викторины обновлено: 300 минут."],
        )

    async def test_victorinavotetime_rejects_invalid_value_and_non_admin(self):
        invalid = FakeMessage("/victorinavotetime 0")
        non_admin = FakeMessage("/victorinavotetime 15")
        quiz_repo = SimpleNamespace(set_group_quiz_vote_time_minutes=AsyncMock())

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina_vote_time(invalid, object())

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=False)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina_vote_time(non_admin, object())

        quiz_repo.set_group_quiz_vote_time_minutes.assert_not_called()
        self.assertEqual(
            invalid.answers,
            ["Используйте `/victorinavotetime 10`, число минут от 1 до 300."],
        )
        self.assertEqual(non_admin.answers, [ADMIN_ONLY_MESSAGE])

    async def test_victorinapin_sets_and_shows_current_value(self):
        show_message = FakeMessage("/victorinapin")
        set_message = FakeMessage("/victorinapin off")
        quiz_repo = SimpleNamespace(
            get_group_quiz_pin_enabled=AsyncMock(return_value=True),
            set_group_quiz_pin_enabled=AsyncMock(),
        )

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina_pin(show_message, object())
            await commands.cmd_set_victorina_pin(set_message, object())

        quiz_repo.set_group_quiz_pin_enabled.assert_awaited_once_with(
            group_id=GROUP_ID,
            enabled=False,
        )
        self.assertEqual(show_message.answers, ["Закрепление викторины: on."])
        self.assertEqual(set_message.answers, ["Закрепление викторины выключено."])

    async def test_victorinapin_rejects_invalid_value_and_non_admin(self):
        invalid = FakeMessage("/victorinapin maybe")
        non_admin = FakeMessage("/victorinapin on")
        quiz_repo = SimpleNamespace(set_group_quiz_pin_enabled=AsyncMock())

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina_pin(invalid, object())

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=False)),
            patch.object(commands, "DailyQuizRepository", return_value=quiz_repo),
        ):
            await commands.cmd_set_victorina_pin(non_admin, object())

        quiz_repo.set_group_quiz_pin_enabled.assert_not_called()
        self.assertEqual(
            invalid.answers,
            ["Используйте `/victorinapin on` или `/victorinapin off`."],
        )
        self.assertEqual(non_admin.answers, [ADMIN_ONLY_MESSAGE])


class AdminCommandPermissionTests(AllowedClientGroupTestCase):
    async def test_mutating_group_command_rejects_non_allowed_client_group(self):
        message = FakeMessage("/startconv")
        bot = object()
        self.is_client_group_allowed.return_value = False

        with (
            patch.object(commands, "is_user_admin", AsyncMock()) as is_user_admin,
            patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
        ):
            await commands.cmd_start_conversation(message, bot)

        is_user_admin.assert_not_called()
        get_group.assert_not_called()
        self.assertEqual(message.answers, ["Эта группа не разрешена владельцем бота."])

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


class NumericMutationCommandTests(AllowedClientGroupTestCase):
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


class BanReportCommandTests(AllowedClientGroupTestCase):
    async def test_banreport_accepts_on(self):
        message = FakeMessage("/banreport on")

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
        set_enabled.assert_awaited_once_with(GROUP_ID, True)
        self.assertEqual(message.answers, ["Ban report on."])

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

    async def test_banreport_without_value_reports_current_status(self):
        message = FakeMessage("/banreport")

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
                AsyncMock(return_value={"auto_ban_report_enabled": False}),
            ) as get_settings,
            patch.object(
                commands,
                "set_auto_ban_report_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_ban_report(message, object())

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        get_settings.assert_awaited_once_with(GROUP_ID)
        set_enabled.assert_not_called()
        self.assertEqual(
            message.answers,
            ["Current ban report is off. Use `/banreport on` or `/banreport off`."],
        )

    async def test_banreport_is_group_only(self):
        message = FakeMessage("/banreport off", chat_type="private")

        with (
            patch.object(commands, "is_user_admin", AsyncMock()) as is_user_admin,
            patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
            patch.object(
                commands,
                "set_auto_ban_report_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_ban_report(message, object())

        is_user_admin.assert_not_called()
        get_group.assert_not_called()
        set_enabled.assert_not_called()
        self.assertEqual(
            message.answers,
            ["This command is only available in group chats."],
        )

    async def test_banreport_rejects_non_admin(self):
        message = FakeMessage("/banreport off")
        bot = object()

        with (
            patch.object(
                commands,
                "is_user_admin",
                AsyncMock(return_value=False),
            ) as is_user_admin,
            patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
            patch.object(
                commands,
                "set_auto_ban_report_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_ban_report(message, bot)

        is_user_admin.assert_awaited_once_with(bot, GROUP_CHAT_ID, USER_ID)
        get_group.assert_not_called()
        set_enabled.assert_not_called()
        self.assertEqual(message.answers, [ADMIN_ONLY_MESSAGE])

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


class CensureCommandTests(AllowedClientGroupTestCase):
    async def test_censure_accepts_on_and_off(self):
        on_message = FakeMessage("/censure on")
        off_message = FakeMessage("/censure off")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ) as get_group,
            patch.object(
                commands,
                "set_moderation_censure_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_censure(on_message, object())
            await commands.cmd_set_censure(off_message, object())

        self.assertEqual(get_group.await_count, 2)
        set_enabled.assert_any_await(GROUP_ID, True)
        set_enabled.assert_any_await(GROUP_ID, False)
        self.assertEqual(on_message.answers, ["Censure on."])
        self.assertEqual(off_message.answers, ["Censure off."])

    async def test_censure_without_value_reports_current_status(self):
        message = FakeMessage("/censure")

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
                AsyncMock(return_value={"moderation_censure_enabled": False}),
            ) as get_settings,
            patch.object(
                commands,
                "set_moderation_censure_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_censure(message, object())

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        get_settings.assert_awaited_once_with(GROUP_ID)
        set_enabled.assert_not_called()
        self.assertEqual(
            message.answers,
            ["Current censure is off. Use `/censure on` or `/censure off`."],
        )

    async def test_censure_rejects_private_non_admin_and_invalid_value(self):
        private = FakeMessage("/censure off", chat_type="private")
        non_admin = FakeMessage("/censure off")
        invalid = FakeMessage("/censure maybe")

        with (
            patch.object(commands, "is_user_admin", AsyncMock()) as is_user_admin,
            patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
            patch.object(
                commands,
                "set_moderation_censure_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_censure(private, object())

        is_user_admin.assert_not_called()
        get_group.assert_not_called()
        set_enabled.assert_not_called()
        self.assertEqual(private.answers, ["This command is only available in group chats."])

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=False)),
            patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
            patch.object(
                commands,
                "set_moderation_censure_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_censure(non_admin, object())

        get_group.assert_not_called()
        set_enabled.assert_not_called()
        self.assertEqual(non_admin.answers, [ADMIN_ONLY_MESSAGE])

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "set_moderation_censure_enabled",
                AsyncMock(),
            ) as set_enabled,
        ):
            await commands.cmd_set_censure(invalid, object())

        set_enabled.assert_not_called()
        self.assertEqual(invalid.answers, ["Use `/censure on` or `/censure off`."])


class RulesUrlCommandTests(AllowedClientGroupTestCase):
    async def test_rulesurl_accepts_valid_url(self):
        message = FakeMessage("/rulesurl https://t.me/group/123")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ) as get_group,
            patch.object(
                commands,
                "set_moderation_rules_message_url",
                AsyncMock(),
            ) as set_rules_url,
        ):
            await commands.cmd_set_rules_url(message, object())

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        set_rules_url.assert_awaited_once_with(GROUP_ID, "https://t.me/group/123")
        self.assertEqual(message.answers, ["Rules URL updated: https://t.me/group/123."])

    async def test_rulesurl_without_value_reports_current_url(self):
        message = FakeMessage("/rulesurl")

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
                AsyncMock(
                    return_value={
                        "moderation_rules_message_url": "https://t.me/group/123"
                    }
                ),
            ) as get_settings,
            patch.object(
                commands,
                "set_moderation_rules_message_url",
                AsyncMock(),
            ) as set_rules_url,
        ):
            await commands.cmd_set_rules_url(message, object())

        get_group.assert_awaited_once_with(GROUP_CHAT_ID)
        get_settings.assert_awaited_once_with(GROUP_ID)
        set_rules_url.assert_not_called()
        self.assertEqual(
            message.answers,
            ["Current rules URL: https://t.me/group/123. Use `/rulesurl <url>`."],
        )

    async def test_rulesurl_rejects_non_admin_and_invalid_url(self):
        non_admin = FakeMessage("/rulesurl https://t.me/group/123")
        invalid = FakeMessage("/rulesurl ftp://example.com/rules")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=False)),
            patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
            patch.object(
                commands,
                "set_moderation_rules_message_url",
                AsyncMock(),
            ) as set_rules_url,
        ):
            await commands.cmd_set_rules_url(non_admin, object())

        get_group.assert_not_called()
        set_rules_url.assert_not_called()
        self.assertEqual(non_admin.answers, [ADMIN_ONLY_MESSAGE])

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(
                commands,
                "get_or_create_group",
                AsyncMock(return_value=GROUP_ID),
            ),
            patch.object(
                commands,
                "set_moderation_rules_message_url",
                AsyncMock(),
            ) as set_rules_url,
        ):
            await commands.cmd_set_rules_url(invalid, object())

        set_rules_url.assert_not_called()
        self.assertEqual(
            invalid.answers,
            ["Use a valid http or https URL. Example: `/rulesurl https://t.me/group/123`."],
        )


class SpamThresholdCommandTests(AllowedClientGroupTestCase):
    async def test_banlevel_accepts_value_above_vote_level(self):
        message = FakeMessage("/banlevel 80")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"spam_vote_threshold": 0.3, "spam_auto_ban_threshold": 0.9}),
            ),
            patch.object(commands, "set_spam_auto_ban_threshold", AsyncMock()) as set_threshold,
        ):
            await commands.cmd_set_ban_level(message, object())

        set_threshold.assert_awaited_once_with(GROUP_ID, 0.8)
        self.assertEqual(message.answers, ["Ban level updated: 80%."])

    async def test_banlevel_rejects_value_not_above_vote_level(self):
        message = FakeMessage("/banlevel 30")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"spam_vote_threshold": 0.3, "spam_auto_ban_threshold": 0.8}),
            ),
            patch.object(commands, "set_spam_auto_ban_threshold", AsyncMock()) as set_threshold,
        ):
            await commands.cmd_set_ban_level(message, object())

        set_threshold.assert_not_called()
        self.assertEqual(
            message.answers,
            ["Ban level must be greater than vote-for-ban level (30%)."],
        )

    async def test_voteforbanlevel_accepts_value_below_ban_level(self):
        message = FakeMessage("/voteforbanlevel 30")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"spam_vote_threshold": 0.4, "spam_auto_ban_threshold": 0.8}),
            ),
            patch.object(commands, "set_spam_vote_threshold", AsyncMock()) as set_threshold,
        ):
            await commands.cmd_set_vote_for_ban_level(message, object())

        set_threshold.assert_awaited_once_with(GROUP_ID, 0.3)
        self.assertEqual(message.answers, ["Vote-for-ban level updated: 30%."])

    async def test_voteforbanlevel_rejects_value_not_below_ban_level(self):
        message = FakeMessage("/voteforbanlevel 80")

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=True)),
            patch.object(commands, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                commands,
                "get_conversation_settings",
                AsyncMock(return_value={"spam_vote_threshold": 0.4, "spam_auto_ban_threshold": 0.8}),
            ),
            patch.object(commands, "set_spam_vote_threshold", AsyncMock()) as set_threshold,
        ):
            await commands.cmd_set_vote_for_ban_level(message, object())

        set_threshold.assert_not_called()
        self.assertEqual(
            message.answers,
            ["Vote-for-ban level must be lower than ban level (80%)."],
        )

    async def test_spam_threshold_commands_reject_non_admin(self):
        message = FakeMessage("/banlevel 80")
        bot = object()

        with (
            patch.object(commands, "is_user_admin", AsyncMock(return_value=False)) as is_user_admin,
            patch.object(commands, "get_or_create_group", AsyncMock()) as get_group,
            patch.object(commands, "set_spam_auto_ban_threshold", AsyncMock()) as set_threshold,
        ):
            await commands.cmd_set_ban_level(message, bot)

        is_user_admin.assert_awaited_once_with(bot, GROUP_CHAT_ID, USER_ID)
        get_group.assert_not_called()
        set_threshold.assert_not_called()
        self.assertEqual(message.answers, [ADMIN_ONLY_MESSAGE])


if __name__ == "__main__":
    unittest.main()
