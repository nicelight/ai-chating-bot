from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from src.handlers import source_work


class SourceWorkDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actor = SimpleNamespace(id=10, is_bot=False)
        self.message = SimpleNamespace(
            chat=SimpleNamespace(id=-100),
            message_thread_id=55,
            is_topic_message=True,
            message_id=56,
            from_user=self.actor,
            sender_chat=None,
            is_automatic_forward=False,
            reply_to_message=None,
            reply=AsyncMock(),
        )
        allowed_group = patch.object(source_work, "is_client_group_allowed", AsyncMock(return_value=True))
        allowed_group.start()
        self.addCleanup(allowed_group.stop)

    async def test_group_local_karma_boundaries(self):
        for karma, read, edit in ((9, False, False), (10, True, False), (11, True, False), (30, True, False), (31, True, True)):
            with self.subTest(karma=karma), patch.object(
                source_work._members, "get_group_member_state", AsyncMock(return_value=SimpleNamespace(karma=karma))
            ) as member, patch.object(source_work, "is_group_command_admin", AsyncMock(return_value=False)), patch.object(
                source_work, "is_group_creator", AsyncMock(return_value=False)
            ):
                self.assertEqual(await source_work._allowed(self.message, None, "read"), read)
                self.assertEqual(await source_work._allowed(self.message, None, "edit"), edit)
                member.assert_awaited_with(-100, 10)

    async def test_same_group_actor_has_full_source_access(self):
        self.message.sender_chat = SimpleNamespace(id=-100)
        for action, expected in (("read", True), ("edit", True), ("deploy", True)):
            self.assertEqual(await source_work._allowed(self.message, None, action), expected)
        self.message.sender_chat.id = -999
        self.assertFalse(await source_work._allowed(self.message, None, "read"))

    async def test_owner_question_about_deploy_does_not_start_deploy(self):
        broker = SimpleNamespace(
            state=AsyncMock(return_value={"thread_id": "thread", "draft": True, "draft_job_id": "draft"}),
            enqueue=AsyncMock(return_value=True),
        )
        with (
            patch.object(source_work, "_jobs", broker),
            patch.object(source_work, "_deploy_socket", "/deploy.sock"),
            patch.object(source_work, "BOT_OWNER_USER_IDS", {10}),
            patch.object(source_work, "_intent", AsyncMock(return_value=("deploy", "", False))),
        ):
            self.assertTrue(await source_work.maybe_handle_source_work(self.message, None, "Как задеплоить?"))
            broker.enqueue.assert_not_awaited()
            self.assertTrue(await source_work.maybe_handle_source_work(
                self.message, None, "Бригадир, задеплой эту правку."
            ))
            broker.enqueue.assert_awaited_once_with(
                None, self.message, "deploy", "", False, expected_draft_job_id="draft"
            )

    async def test_quote_cannot_authorize_links(self):
        self.message.reply_to_message = SimpleNamespace(text="дай ссылки на файлы", caption=None)
        with patch.object(source_work, "get_chat_completion", AsyncMock(
            return_value='{"action":"read","text":"Расскажи про антиспам","links":true}'
        )):
            action, _, links = await source_work._intent(self.message, "Как работает антиспам?", {})
        self.assertEqual(action, "read")
        self.assertFalse(links)

    async def test_ordinary_conversation_does_not_enqueue_or_send_source_metadata(self):
        jobs = SimpleNamespace(
            state=AsyncMock(return_value={"thread_id": "thread", "name": "Антиспам"}),
            enqueue=AsyncMock(),
        )
        with (
            patch.object(source_work, "_jobs", jobs),
            patch.object(source_work, "_intent", AsyncMock(return_value=("conversation", "", False))),
        ):
            self.assertFalse(await source_work.maybe_handle_source_work(self.message, None, "Привет"))
        jobs.enqueue.assert_not_awaited()
        self.message.reply.assert_not_awaited()

    async def test_unaddressed_follow_up_uses_recent_session_and_quota(self):
        jobs = SimpleNamespace(
            state=AsyncMock(return_value={"thread_id": "thread", "discussion_until": 1100}),
            enqueue=AsyncMock(return_value=True),
        )
        admit = AsyncMock(return_value=True)
        with (
            patch.object(source_work, "_jobs", jobs),
            patch.object(source_work, "time", return_value=1000),
            patch.object(source_work, "_allowed", AsyncMock(return_value=True)),
            patch.object(source_work, "_intent", AsyncMock(
                return_value=("read", "Какая карма нужна для доступа?", False)
            )) as intent,
        ):
            self.assertTrue(await source_work.maybe_handle_source_work(
                self.message, None, "Окей, а какая карма нужна?", follow_up=True, admit=admit,
            ))
        self.assertTrue(intent.await_args.kwargs["follow_up"])
        admit.assert_awaited_once()
        jobs.enqueue.assert_awaited_once()

    async def test_expired_discussion_skips_intent_for_unaddressed_message(self):
        jobs = SimpleNamespace(
            state=AsyncMock(return_value={"thread_id": "thread", "discussion_until": 999}),
            enqueue=AsyncMock(),
        )
        with (
            patch.object(source_work, "_jobs", jobs),
            patch.object(source_work, "time", return_value=1000),
            patch.object(source_work, "_intent", AsyncMock()) as intent,
        ):
            self.assertFalse(await source_work.maybe_handle_source_work(
                self.message, None, "Какая карма нужна?", follow_up=True,
            ))
        intent.assert_not_awaited()
        jobs.enqueue.assert_not_awaited()

    async def test_current_group_actor_bypasses_personal_reply_quota(self):
        from datetime import datetime, timezone

        from src.handlers.conversation import messages

        self.message.sender_chat = SimpleNamespace(id=self.message.chat.id)
        with patch.object(messages, "record_assistant_call", AsyncMock()) as record:
            self.assertTrue(await messages._allow_or_reply_to_assistant_call_cap(
                bot=None,
                message=self.message,
                group_id=1,
                author_id=self.message.sender_chat.id,
                replies_cap=1,
                call_type="source_follow_up",
                redirection_group=None,
                observed_at=datetime.now(timezone.utc),
            ))
        record.assert_not_awaited()


    async def test_named_creator_has_full_source_access_without_karma(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(status="creator")))
        with patch.object(source_work._members, "get_group_member_state", AsyncMock(return_value=None)):
            self.assertTrue(await source_work._allowed(self.message, bot, "edit"))
            self.assertTrue(await source_work._allowed(self.message, bot, "deploy"))


    async def test_only_read_level_denial_promises_access_at_ten_karma(self):
        jobs = SimpleNamespace(state=AsyncMock(return_value={}), enqueue=AsyncMock())
        for action, expected in (
            ("read", "Когда Ваша карма достигнет 10, я отвечу на Ваши вопросы"),
            ("edit", "Для этого действия с исходниками не хватает прав."),
        ):
            self.message.reply.reset_mock()
            with (
                patch.object(source_work, "_jobs", jobs),
                patch.object(source_work, "_intent", AsyncMock(return_value=(action, "Задача", False))),
                patch.object(source_work, "_allowed", AsyncMock(return_value=False)),
            ):
                self.assertTrue(await source_work.maybe_handle_source_work(self.message, None, "Задача"))
            self.message.reply.assert_awaited_once_with(expected)
        jobs.enqueue.assert_not_awaited()


    async def test_set_prefix_routes_outside_discussion_without_changing_admission(self):
        jobs = SimpleNamespace(state=AsyncMock(return_value={}), enqueue=AsyncMock(return_value=True))
        admit = AsyncMock(return_value=True)
        with (
            patch.object(source_work, "_jobs", jobs),
            patch.object(source_work, "_allowed", AsyncMock(return_value=True)) as allowed,
            patch.object(source_work, "_intent", AsyncMock(return_value=("read", "Покажи правило", False))) as intent,
        ):
            self.assertFalse(await source_work.maybe_handle_source_work(
                self.message, None, "setup правило", follow_up=True, admit=admit,
            ))
            intent.assert_not_awaited()
            self.assertTrue(await source_work.maybe_handle_source_work(
                self.message, None, "  SET: покажи правило", follow_up=True, admit=admit,
            ))
        intent.assert_awaited_once_with(self.message, "покажи правило", {}, follow_up=False, explicit_source=True)
        allowed.assert_awaited_once_with(self.message, None, "read")
        admit.assert_awaited_once()
        jobs.enqueue.assert_awaited_once()

    async def test_set_prefix_claims_ambiguous_request_without_ordinary_fallback(self):
        jobs = SimpleNamespace(state=AsyncMock(return_value={}), enqueue=AsyncMock())
        with (
            patch.object(source_work, "_jobs", jobs),
            patch.object(source_work, "_intent", AsyncMock(return_value=("conversation", "", False))),
        ):
            self.assertTrue(await source_work.maybe_handle_source_work(
                self.message, None, "set приём", follow_up=True,
            ))
        self.message.reply.assert_awaited_once()
        jobs.enqueue.assert_not_awaited()
