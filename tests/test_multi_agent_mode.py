import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from src.handlers import multi_agent as multi
from src.handlers.conversation import commands
from src.slices.conversation_assistant.application.message_flow import DIRECT_NO_REPLY_FALLBACK


def response(*answers):
    return multi.MultiAgentResponse(tuple(
        multi.MultiAgentAnswer(label, model, text) for label, model, text in answers
    ))


def callback(*, chat_id=-1001, message_id=71, user_id=42, choice="a", data=None):
    return SimpleNamespace(
        data=data or f"multiagent_vote:{choice}",
        from_user=SimpleNamespace(id=user_id, is_bot=False),
        message=SimpleNamespace(
            message_id=message_id,
            chat=SimpleNamespace(id=chat_id, type="supergroup"),
            edit_reply_markup=AsyncMock(),
        ),
        answer=AsyncMock(),
    )


class MultiAgentGenerationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        multi._sessions.clear()
        self.enterContext(patch.object(multi, "SEND_DELAY_SECONDS", 0))
        self.enterContext(patch.object(multi.openai_api, "is_billing_suspended", return_value=False))

    async def generate(self, first=None, second=None, **kwargs):
        return await multi.build_multi_agent_response(
            system_prompt="Stable rules", content="Conversation context", current_message="Current question",
            mode="direct", allows_no_reply=False,
            openai_client=first or AsyncMock(return_value="first answer"),
            deepseek_client=second or AsyncMock(return_value="second answer"),
            **kwargs,
        )

    async def test_requests_are_concurrent_isolated_and_use_selected_models(self):
        started = []
        both_started = asyncio.Event()
        received = []

        async def client(**kwargs):
            received.append(kwargs)
            started.append(kwargs["model"])
            if len(started) == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=1)
            return "isolated answer " + kwargs["model"]

        with (
            patch.object(multi.config, "OPENAI_MODEL", "openai-test"),
            patch.object(multi.config, "DEEPSEEK_MODEL", "deepseek-test"),
        ):
            result = await self.generate(client, client)
        self.assertEqual(started, ["openai-test", "deepseek-test"])
        self.assertEqual([answer.label for answer in result.answers], ["A", "B"])
        self.assertEqual(received[0]["content"], received[1]["content"])
        self.assertIn("Current question", received[0]["content"])
        self.assertIn("ответ A", received[0]["system_prompt"])
        self.assertIn("ответ B", received[1]["system_prompt"])
        self.assertNotIn("isolated answer", received[1]["content"])

    async def test_partial_and_total_failures_do_not_create_placeholder_candidates(self):
        result = await self.generate(AsyncMock(side_effect=multi.openai_api.OpenAIProviderError("failure")))
        self.assertEqual([answer.label for answer in result.answers], ["B"])
        failed = await self.generate(
            AsyncMock(side_effect=multi.openai_api.OpenAIProviderError("failure")),
            AsyncMock(side_effect=multi.deepseek_api.DeepSeekProviderError("failure")),
        )
        self.assertEqual(failed.answers, ())
        self.assertEqual(failed.text, "")

    async def test_billing_suspension_skips_both_clients(self):
        first, second = AsyncMock(), AsyncMock()
        with patch.object(multi.openai_api, "is_billing_suspended", return_value=True):
            result = await self.generate(first, second)
        self.assertFalse(result.answers)
        first.assert_not_awaited()
        second.assert_not_awaited()

    async def test_no_reply_marker_uses_existing_direct_fallback(self):
        result = await self.generate(AsyncMock(return_value="__NO_REPLY__"))
        self.assertEqual(result.answers[0].text, DIRECT_NO_REPLY_FALLBACK)

    async def test_typing_covers_generation(self):
        events = []
        class Typing:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
            async def __aenter__(self):
                events.append("typing")
            async def __aexit__(self, *args):
                events.append("done")
        async def generate(**kwargs):
            events.append("generation")
            return response(("A", "model", "answer"))
        with patch.object(multi, "ChatActionSender", Typing), patch.object(multi, "build_multi_agent_response", generate):
            await multi.build_multi_agent_response_with_typing(bot=object(), chat_id=-1)
        self.assertEqual(events, ["typing", "generation", "done"])

    def test_mode_requires_enabled_setting_and_deepseek_configuration(self):
        for enabled, configured, expected in ((False, True, False), (True, False, False), (True, True, True)):
            with self.subTest(enabled=enabled, configured=configured), patch.object(multi.deepseek_api, "is_configured", return_value=configured):
                self.assertIs(multi.is_multi_agent_enabled({"multi_agent_enabled": enabled}), expected)

    async def test_long_answers_split_safely_and_only_final_message_has_keyboard(self):
        sent = []
        async def send(chat_id, text, **kwargs):
            sent.append((chat_id, text, kwargs))
            return SimpleNamespace(message_id=len(sent))
        bot = SimpleNamespace(send_message=AsyncMock(side_effect=send))
        result = response(("A", "one", "<div>" + "😀" * 3000), ("B", "two", "a < b" + "x" * 5000))
        await multi.send_multi_agent_response(bot, -1001, result, reply_to_message_id=9)
        self.assertGreater(len(sent), 2)
        for _, text, kwargs in sent:
            self.assertLessEqual(len(text.encode("utf-16-le")) // 2, 4000)
            self.assertIsNone(kwargs["parse_mode"])
        self.assertTrue(all("reply_markup" not in call[2] for call in sent[:-1]))
        self.assertIn("reply_markup", sent[-1][2])
        self.assertEqual(sent[0][2]["reply_to_message_id"], 9)
        self.assertEqual(set(multi._sessions[-1001]), {len(sent)})
        self.assertTrue("".join(item[1] for item in sent).startswith(result.text))

    async def test_comparison_chunks_keep_existing_telegram_pacing(self):
        bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=1)))
        result = response(("A", "one", "x" * 5000))
        with patch.object(multi, "SEND_DELAY_SECONDS", 2), patch.object(multi.asyncio, "sleep", AsyncMock()) as sleep:
            await multi.send_multi_agent_response(bot, -1001, result)
        self.assertEqual(sleep.await_count, bot.send_message.await_count)
        self.assertTrue(all(call.args == (2,) for call in sleep.await_args_list))

    async def test_partial_answer_has_no_keyboard_and_total_failure_sends_nothing(self):
        bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=1)))
        await multi.send_multi_agent_response(bot, -1001, response(("B", "two", "usable")))
        self.assertNotIn("reply_markup", bot.send_message.call_args.kwargs)
        self.assertFalse(multi._sessions)
        bot.send_message.reset_mock()
        await multi.send_multi_agent_response(bot, -1001, response())
        bot.send_message.assert_not_awaited()


class MultiAgentVotingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        multi._sessions.clear()
        self.active = self.enterContext(patch.object(multi, "_active_allowed_group", AsyncMock(return_value=True)))

    async def test_votes_are_chat_local_changeable_and_idempotent(self):
        multi.register_vote_message(-1001, 71)
        multi.register_vote_message(-1002, 71)
        vote = callback()
        await multi.handle_multi_agent_vote(vote)
        await multi.handle_multi_agent_vote(vote)
        vote.message.edit_reply_markup.assert_awaited_once()
        vote.data = "multiagent_vote:b"
        await multi.handle_multi_agent_vote(vote)
        self.assertEqual(multi._sessions[-1001][71].votes, {42: "b"})
        self.assertEqual(multi._sessions[-1002][71].votes, {})
        keyboard = vote.message.edit_reply_markup.call_args.kwargs["reply_markup"]
        self.assertEqual(keyboard.inline_keyboard[0][0].text, "👍 Ответ A — 0")
        self.assertEqual(keyboard.inline_keyboard[0][1].text, "👍 Ответ B — 1")

    async def test_callback_ids_must_match_actual_registered_message(self):
        multi.register_vote_message(-1001, 71)
        for data, message_id in (("multiagent_vote:72:a", 71), ("multiagent_vote:a", 72), ("multiagent_vote:c", 71)):
            with self.subTest(data=data, message_id=message_id):
                vote = callback(data=data, message_id=message_id)
                await multi.handle_multi_agent_vote(vote)
                vote.message.edit_reply_markup.assert_not_awaited()
                self.assertTrue(vote.answer.call_args.kwargs["show_alert"])
                self.assertEqual(set(multi._sessions[-1001]), {71})
        valid = callback(data="multiagent_vote:71:a")
        await multi.handle_multi_agent_vote(valid)
        self.assertEqual(multi._sessions[-1001][71].votes, {42: "a"})

    async def test_unknown_expired_and_restart_sessions_never_recreated(self):
        multi.register_vote_message(-1001, 71)
        multi._sessions[-1001][71].created_at -= multi.VOTE_TTL_SECONDS
        for _ in range(2):
            vote = callback()
            await multi.handle_multi_agent_vote(vote)
            self.assertFalse(multi._sessions)
            vote.message.edit_reply_markup.assert_not_awaited()

    async def test_actor_message_and_group_gates(self):
        multi.register_vote_message(-1001, 71)
        invalid = [callback(user_id=0), callback(user_id=True), callback()]
        invalid[-1].from_user.is_bot = True
        private = callback()
        private.message.chat.type = "private"
        missing = callback()
        missing.message = None
        invalid.extend((private, missing))
        for vote in invalid:
            await multi.handle_multi_agent_vote(vote)
            self.assertEqual(multi._sessions[-1001][71].votes, {})
            self.assertTrue(vote.answer.call_args.kwargs["show_alert"])
        self.active.return_value = False
        vote = callback()
        await multi.handle_multi_agent_vote(vote)
        vote.message.edit_reply_markup.assert_not_awaited()
        self.assertEqual(multi._sessions[-1001][71].votes, {})

    async def test_concurrent_votes_serialize_keyboard_updates(self):
        multi.register_vote_message(-1001, 71)
        first, second = callback(user_id=1), callback(user_id=2)
        first_started, finish_first = asyncio.Event(), asyncio.Event()
        counts = []
        async def edit_first(*, reply_markup):
            first_started.set()
            await finish_first.wait()
            counts.append(reply_markup.inline_keyboard[0][0].text)
        async def edit_second(*, reply_markup):
            counts.append(reply_markup.inline_keyboard[0][0].text)
        first.message.edit_reply_markup.side_effect = edit_first
        second.message.edit_reply_markup.side_effect = edit_second
        task1 = asyncio.create_task(multi.handle_multi_agent_vote(first))
        await asyncio.wait_for(first_started.wait(), timeout=1)
        task2 = asyncio.create_task(multi.handle_multi_agent_vote(second))
        await asyncio.sleep(0)
        second.message.edit_reply_markup.assert_not_awaited()
        finish_first.set()
        await asyncio.gather(task1, task2)
        self.assertEqual(counts, ["👍 Ответ A — 1", "👍 Ответ A — 2"])

    async def test_failed_keyboard_edit_does_not_commit_vote(self):
        multi.register_vote_message(-1001, 71)
        vote = callback()
        vote.message.edit_reply_markup.side_effect = RuntimeError("Telegram unavailable")
        await multi.handle_multi_agent_vote(vote)
        self.assertEqual(multi._sessions[-1001][71].votes, {})

    def test_retains_latest_hundred_sessions_per_chat(self):
        for message_id in range(1, 106):
            multi.register_vote_message(-1001, message_id)
        multi.register_vote_message(-1002, 1)
        self.assertEqual(list(multi._sessions[-1001]), list(range(6, 106)))
        self.assertEqual(list(multi._sessions[-1002]), [1])


class MultiAgentCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.allowed = self.enterContext(patch.object(commands, "is_client_group_allowed", AsyncMock(return_value=True)))
        self.admin = self.enterContext(patch.object(commands, "is_user_admin", AsyncMock(return_value=True)))
        self.group = self.enterContext(patch.object(commands, "get_or_create_group", AsyncMock(return_value=7)))
        self.settings = self.enterContext(patch.object(commands, "get_conversation_settings", AsyncMock(return_value={"multi_agent_enabled": False})))
        self.configured = self.enterContext(patch.object(commands, "is_deepseek_configured", return_value=True))
        self.persist = self.enterContext(patch.object(commands, "set_multi_agent_enabled", AsyncMock()))

    def message(self, text="/multiagent"):
        return SimpleNamespace(text=text, chat=SimpleNamespace(id=-1001, type="supergroup"), sender_chat=None, from_user=SimpleNamespace(id=42), answer=AsyncMock())

    async def test_toggle_on_off_and_unchanged_missing_key(self):
        for command, current, configured, expected in (
            ("/multiagent", False, True, True), ("/multiagent", True, True, False),
            ("/multiagent on", False, True, True), ("/multiagent off", True, False, False),
            ("/multiagent on", False, False, None), ("/multiagent on extra", False, True, None),
            ("/multiagent invalid", False, True, None),
        ):
            with self.subTest(command=command, current=current, configured=configured):
                self.persist.reset_mock()
                self.settings.return_value = {"multi_agent_enabled": current}
                self.configured.return_value = configured
                await commands.cmd_multiagent(self.message(command), object())
                if expected is None:
                    self.persist.assert_not_awaited()
                else:
                    self.persist.assert_awaited_once_with(7, expected)

    async def test_rejects_private_unallowed_and_nonadmin(self):
        private = self.message()
        private.chat.type = "private"
        await commands.cmd_multiagent(private, object())
        self.group.assert_not_awaited()
        self.allowed.return_value = False
        await commands.cmd_multiagent(self.message(), object())
        self.group.assert_not_awaited()
        self.allowed.return_value = True
        self.admin.return_value = False
        await commands.cmd_multiagent(self.message(), object())
        self.group.assert_not_awaited()
        self.persist.assert_not_awaited()

    async def test_same_group_anonymous_admin_uses_existing_admin_policy(self):
        message = self.message()
        message.sender_chat = SimpleNamespace(id=message.chat.id)
        self.admin.return_value = False
        await commands.cmd_multiagent(message, object())
        self.admin.assert_not_awaited()
        self.persist.assert_awaited_once_with(7, True)
