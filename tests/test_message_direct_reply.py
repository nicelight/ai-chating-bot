import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.handlers.conversation import messages
from src.infrastructure.telegram.actors import GROUP_ANONYMOUS_BOT_USER_ID


CHAT_ID = -1001234567890
GROUP_ID = 42
BOT_ID = 1000
AUTHOR_ID = 2000


class FakeBot:
    def __init__(self, bot_id=BOT_ID):
        self.id = bot_id


class FakeStorage:
    def __init__(self):
        self.data = {}

    @staticmethod
    def _storage_key(key):
        return (key.bot_id, key.chat_id, key.user_id)

    async def get_data(self, key):
        return dict(self.data.get(self._storage_key(key), {}))

    async def set_data(self, key, data):
        self.data[self._storage_key(key)] = dict(data)

    def set_chat_data(self, bot, chat_id, data):
        self.data[(bot.id, chat_id, chat_id)] = dict(data)

    def get_chat_data(self, bot, chat_id):
        return self.data.get((bot.id, chat_id, chat_id), {})


class FakeState:
    def __init__(self):
        self.storage = FakeStorage()


def make_direct_reply_message(
    *,
    text="question for bot",
    message_id=55,
    author_id=AUTHOR_ID,
    chat_id=CHAT_ID,
    chat_username="source_group",
    is_bot=False,
    photo=None,
    video=None,
    animation=None,
    sticker=None,
    video_note=None,
    document=None,
):
    return SimpleNamespace(
        message_id=message_id,
        text=text,
        caption=None,
        chat=SimpleNamespace(
            id=chat_id,
            title="Source group",
            username=chat_username,
        ),
        from_user=SimpleNamespace(id=author_id, full_name="Test User", is_bot=is_bot),
        sender_chat=None,
        reply_to_message=SimpleNamespace(
            from_user=SimpleNamespace(id=BOT_ID, full_name="Test Bot"),
        ),
        photo=photo,
        video=video,
        animation=animation,
        sticker=sticker,
        video_note=video_note,
        document=document,
    )


def make_group_text_message(
    *,
    text="бригадир, подскажи",
    message_id=70,
    author_id=AUTHOR_ID,
    chat_id=CHAT_ID,
    chat_username="source_group",
    is_bot=False,
    photo=None,
    video=None,
    animation=None,
    sticker=None,
    video_note=None,
    document=None,
):
    message = make_direct_reply_message(
        text=text,
        message_id=message_id,
        author_id=author_id,
        chat_id=chat_id,
        chat_username=chat_username,
        is_bot=is_bot,
        photo=photo,
        video=video,
        animation=animation,
        sticker=sticker,
        video_note=video_note,
        document=document,
    )
    message.reply_to_message = None
    return message


def make_reaction_update(
    *,
    message_id=55,
    actor_id=3000,
    chat_id=CHAT_ID,
    old_reaction=(),
    new_reaction=(),
    user=None,
    actor_chat=None,
):
    actor = (
        user
        if user is not None
        else SimpleNamespace(id=actor_id, full_name="Reactor", is_bot=False)
    )
    return SimpleNamespace(
        message_id=message_id,
        chat=SimpleNamespace(
            id=chat_id,
            type="supergroup",
            title="Source group",
            username="source_group",
        ),
        user=actor,
        actor_chat=actor_chat,
        old_reaction=list(old_reaction),
        new_reaction=list(new_reaction),
    )


def emoji_reaction(emoji):
    return SimpleNamespace(type="emoji", emoji=emoji)


def active_settings(**overrides):
    values = {
        "is_active": True,
        "message_count": 0,
        "message_period": 10,
        "inactivity_timeout": 60,
        "last_message_time": None,
        "replies_cap": 2,
        "redirection_group": "@target_group",
        "auto_ban_report_enabled": True,
        "moderation_censure_enabled": True,
        "moderation_rules_message_url": None,
    }
    values.update(overrides)
    return values


def spam_result(*, stopped=False):
    return SimpleNamespace(stopped_message_flow=stopped)


def allowed_cap_result(*, count=1):
    return {
        "allowed": True,
        "did_record": True,
        "is_locked_out": False,
        "assistant_call_count": count,
        "lockout_until": None,
    }


def blocked_cap_result(*, count=10):
    return {
        "allowed": False,
        "did_record": False,
        "is_locked_out": True,
        "assistant_call_count": count,
        "lockout_until": "2026-05-10T00:00:00+00:00",
    }


class DirectReplyHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.allowed_group_patcher = patch.object(
            messages,
            "is_client_group_allowed",
            AsyncMock(return_value=True),
        )
        self.is_client_group_allowed = self.allowed_group_patcher.start()
        self.addCleanup(self.allowed_group_patcher.stop)
        # These are handler unit tests; persistence is covered separately.
        self.enterContext(patch.object(messages, "record_group_member_message", AsyncMock()))
        self.enterContext(patch.object(messages, "remember_telegram_user", AsyncMock()))

    async def test_inactive_chat_ignored(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message()

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings(is_active=False)),
            ),
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        request_llm.assert_not_awaited()
        send_chunks.assert_not_awaited()
        update_counter.assert_not_awaited()
        self.assertEqual(state.storage.get_chat_data(bot, CHAT_ID), {})

    async def test_bot_authored_direct_reply_is_reviewed_for_spam(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message(is_bot=True)

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(messages, "record_group_member_message", AsyncMock()) as record_member,
            patch.object(
                messages,
                "process_reputation_signal",
                AsyncMock(return_value=SimpleNamespace(processed=False)),
            ) as reputation_signal,
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result(stopped=True)),
            ) as spam_review,
            patch.object(messages, "record_assistant_call", AsyncMock()) as record_call,
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        record_member.assert_awaited_once()
        reputation_signal.assert_awaited_once()
        spam_review.assert_awaited_once()
        record_call.assert_not_awaited()
        request_llm.assert_not_awaited()
        send_chunks.assert_not_awaited()
        update_counter.assert_not_awaited()

    async def test_attached_visual_media_direct_reply_gets_donation_prompt(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message(text="", photo=[object()])

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(messages, "process_reputation_signal", AsyncMock()) as reputation_signal,
            patch.object(messages, "review_message_for_spam", AsyncMock()) as spam_review,
            patch.object(messages, "record_assistant_call", AsyncMock()) as record_call,
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        reputation_signal.assert_not_awaited()
        spam_review.assert_not_awaited()
        record_call.assert_not_awaited()
        request_llm.assert_not_awaited()
        self.assertIn("@ustoelectro", messages.VISUAL_MEDIA_DIRECT_REPLY)
        send_chunks.assert_awaited_once_with(
            bot,
            CHAT_ID,
            messages.VISUAL_MEDIA_DIRECT_REPLY,
            reply_to_message_id=55,
        )

    async def test_direct_reply_calls_llm_once(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message()

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(
                messages,
                "record_assistant_call",
                AsyncMock(return_value=allowed_cap_result()),
            ),
            patch.object(messages, "update_message_counter_and_time", AsyncMock()),
            patch.object(messages, "get_role_and_goal", AsyncMock(return_value=("role", "goal"))),
            patch.object(messages, "get_bot_display_name", AsyncMock(return_value="Test Bot")),
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(messages, "process_reputation_signal", AsyncMock()),
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result()),
            ),
            patch.object(
                messages,
                "_request_llm_response",
                AsyncMock(return_value="direct answer"),
            ) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()),
            patch.object(messages, "reset_message_counter", AsyncMock()),
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        request_llm.assert_awaited_once()

    async def test_direct_reply_response_is_sent_in_reply_thread(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message(message_id=77)

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(
                messages,
                "record_assistant_call",
                AsyncMock(return_value=allowed_cap_result()),
            ),
            patch.object(messages, "update_message_counter_and_time", AsyncMock()),
            patch.object(messages, "get_role_and_goal", AsyncMock(return_value=("role", "goal"))),
            patch.object(messages, "get_bot_display_name", AsyncMock(return_value="Test Bot")),
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(messages, "process_reputation_signal", AsyncMock()),
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result()),
            ),
            patch.object(
                messages,
                "_request_llm_response",
                AsyncMock(return_value="threaded answer"),
            ),
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "reset_message_counter", AsyncMock()),
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        send_chunks.assert_awaited_once_with(
            bot,
            CHAT_ID,
            "threaded answer",
            reply_to_message_id=77,
        )

    async def test_over_cap_direct_reply_redirects_and_skips_llm(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message(message_id=88)

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings(replies_cap=2)),
            ),
            patch.object(
                messages,
                "record_assistant_call",
                AsyncMock(return_value=blocked_cap_result(count=10)),
            ) as record_call,
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(messages, "process_reputation_signal", AsyncMock()),
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result()),
            ),
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        request_llm.assert_not_awaited()
        record_call.assert_awaited_once()
        update_counter.assert_not_awaited()
        send_chunks.assert_awaited_once()
        _, sent_chat_id, sent_text = send_chunks.await_args.args
        self.assertEqual(sent_chat_id, CHAT_ID)
        self.assertIn("@target_group", sent_text)
        self.assertEqual(send_chunks.await_args.kwargs, {"reply_to_message_id": 88})

    async def test_over_cap_direct_reply_without_redirect_uses_tomorrow_fallback(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message(message_id=89)

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings(replies_cap=10, redirection_group=None)),
            ),
            patch.object(
                messages,
                "record_assistant_call",
                AsyncMock(return_value=blocked_cap_result(count=10)),
            ),
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(messages, "process_reputation_signal", AsyncMock()),
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result()),
            ),
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        request_llm.assert_not_awaited()
        update_counter.assert_not_awaited()
        send_chunks.assert_awaited_once_with(
            bot,
            CHAT_ID,
            "об этом можем поговорить завтра",
            reply_to_message_id=89,
        )

    async def test_direct_reply_runs_anti_spam_before_llm(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message()
        settings = active_settings(
            spam_vote_threshold=0.3,
            spam_auto_ban_threshold=0.8,
            moderation_censure_enabled=False,
        )

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=settings),
            ),
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(messages, "process_reputation_signal", AsyncMock()) as reputation_signal,
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result(stopped=True)),
            ) as spam_review,
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        reputation_signal.assert_awaited_once()
        spam_review.assert_awaited_once()
        thresholds = spam_review.await_args.kwargs["spam_review_thresholds"]
        self.assertEqual(thresholds.vote_threshold, 0.3)
        self.assertEqual(thresholds.auto_ban_threshold, 0.8)
        self.assertIs(spam_review.await_args.kwargs["moderation_censure_enabled"], False)
        request_llm.assert_not_awaited()
        send_chunks.assert_not_awaited()
        update_counter.assert_not_awaited()

    async def test_name_trigger_over_cap_skips_llm_and_uses_fallback_without_redirect(self):
        bot = FakeBot()
        state = FakeState()
        message = make_group_text_message(message_id=90)
        reputation_result = SimpleNamespace(processed=False)

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings(replies_cap=10, redirection_group=None)),
            ),
            patch.object(messages, "process_reputation_signal", AsyncMock(return_value=reputation_result)),
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result()),
            ),
            patch.object(
                messages,
                "record_assistant_call",
                AsyncMock(return_value=blocked_cap_result(count=10)),
            ) as record_call,
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_group_messages(message, state, bot)

        record_call.assert_awaited_once()
        request_llm.assert_not_awaited()
        update_counter.assert_not_awaited()
        send_chunks.assert_awaited_once_with(
            bot,
            CHAT_ID,
            "об этом можем поговорить завтра",
            reply_to_message_id=90,
        )
        self.assertEqual(state.storage.get_chat_data(bot, CHAT_ID), {})

    async def test_name_trigger_records_cap_call_before_llm(self):
        bot = FakeBot()
        state = FakeState()
        message = make_group_text_message(message_id=91)
        reputation_result = SimpleNamespace(processed=False)

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings(replies_cap=10)),
            ),
            patch.object(messages, "process_reputation_signal", AsyncMock(return_value=reputation_result)),
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result()),
            ),
            patch.object(
                messages,
                "record_assistant_call",
                AsyncMock(return_value=allowed_cap_result()),
            ) as record_call,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()),
            patch.object(messages, "get_role_and_goal", AsyncMock(return_value=("role", "goal"))),
            patch.object(messages, "get_bot_display_name", AsyncMock(return_value="Test Bot")),
            patch.object(messages, "_request_llm_response", AsyncMock(return_value="trigger answer")) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()),
            patch.object(messages, "reset_message_counter", AsyncMock()),
        ):
            await messages.handle_group_messages(message, state, bot)

        record_call.assert_awaited_once()
        request_llm.assert_awaited_once()

    async def test_bot_authored_name_trigger_is_reviewed_for_spam(self):
        bot = FakeBot()
        state = FakeState()
        message = make_group_text_message(message_id=92, is_bot=True)

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(messages, "remember_telegram_user", AsyncMock()),
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=False)),
            patch.object(messages, "record_group_member_message", AsyncMock()) as record_member,
            patch.object(
                messages,
                "process_reputation_signal",
                AsyncMock(return_value=SimpleNamespace(processed=False)),
            ) as reputation_signal,
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result(stopped=True)),
            ) as spam_review,
            patch.object(messages, "record_assistant_call", AsyncMock()) as record_call,
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_group_messages(message, state, bot)

        record_member.assert_awaited_once()
        reputation_signal.assert_awaited_once()
        spam_review.assert_awaited_once()
        record_call.assert_not_awaited()
        request_llm.assert_not_awaited()
        send_chunks.assert_not_awaited()
        update_counter.assert_not_awaited()

    async def test_attached_visual_media_group_message_is_ignored(self):
        bot = FakeBot()
        state = FakeState()
        message = make_group_text_message(message_id=93, photo=[object()])

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(messages, "remember_telegram_user", AsyncMock()),
            patch.object(messages, "process_reputation_signal", AsyncMock()) as reputation_signal,
            patch.object(messages, "review_message_for_spam", AsyncMock()) as spam_review,
            patch.object(messages, "record_assistant_call", AsyncMock()) as record_call,
            patch.object(messages, "_request_llm_response", AsyncMock()) as request_llm,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
        ):
            await messages.handle_group_messages(message, state, bot)

        reputation_signal.assert_not_awaited()
        spam_review.assert_not_awaited()
        record_call.assert_not_awaited()
        request_llm.assert_not_awaited()
        send_chunks.assert_not_awaited()

    async def test_group_reply_thumbs_up_confirms_reputation_and_stops_flow(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message(text="\U0001f44d", message_id=88)
        message.reply_to_message = SimpleNamespace(
            message_id=54,
            from_user=SimpleNamespace(id=AUTHOR_ID + 1, full_name="Target User"),
        )
        reputation_result = SimpleNamespace(
            processed=True,
            event=SimpleNamespace(outcome="karma_incremented"),
            reputation=SimpleNamespace(karma=4),
        )

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings(message_period=1)),
            ),
            patch.object(
                messages,
                "process_reputation_signal",
                AsyncMock(return_value=reputation_result),
            ) as reputation_signal,
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(),
            ) as spam_review,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
            patch.object(messages, "update_message_counter_and_time", AsyncMock()) as update_counter,
        ):
            await messages.handle_group_messages(message, state, bot)

        reputation_signal.assert_awaited_once()
        spam_review.assert_not_awaited()
        update_counter.assert_not_awaited()
        send_chunks.assert_awaited_once_with(
            bot,
            CHAT_ID,
            "Карма Target User изменена на +1. Текущая карма: 4.",
            reply_to_message_id=88,
        )

    async def test_direct_reply_admin_lookup_failure_is_fail_safe_for_anti_spam(self):
        bot = FakeBot()
        state = FakeState()
        message = make_direct_reply_message()

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(messages, "try_is_user_admin", AsyncMock(return_value=None)),
            patch.object(messages, "process_reputation_signal", AsyncMock()),
            patch.object(
                messages,
                "review_message_for_spam",
                AsyncMock(return_value=spam_result()),
            ) as spam_review,
            patch.object(
                messages,
                "record_assistant_call",
                AsyncMock(return_value=allowed_cap_result()),
            ),
            patch.object(messages, "update_message_counter_and_time", AsyncMock()),
            patch.object(messages, "get_role_and_goal", AsyncMock(return_value=("role", "goal"))),
            patch.object(messages, "get_bot_display_name", AsyncMock(return_value="Test Bot")),
            patch.object(messages, "_request_llm_response", AsyncMock(return_value="direct answer")),
            patch.object(messages, "send_text_in_chunks", AsyncMock()),
            patch.object(messages, "reset_message_counter", AsyncMock()),
        ):
            await messages.handle_reply_to_bot(message, state, bot)

        self.assertTrue(spam_review.await_args.kwargs["is_admin"])

    async def test_thumbs_up_reaction_uses_history_author_for_reputation(self):
        bot = FakeBot()
        state = FakeState()
        state.storage.set_chat_data(
            bot,
            CHAT_ID,
            {
                "history": [
                    {
                        "role": "user",
                        "content": "Test User: useful answer",
                        "author_id": AUTHOR_ID,
                        "message_id": 55,
                    }
                ]
            },
        )
        reaction_update = make_reaction_update(
            new_reaction=(emoji_reaction("\U0001f44d"),)
        )

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(
                messages,
                "process_reaction_reputation_signal",
                AsyncMock(
                    return_value=SimpleNamespace(
                        processed=True,
                        event=SimpleNamespace(outcome="karma_incremented"),
                        reputation=SimpleNamespace(karma=3),
                    )
                ),
            ) as process_reaction,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
        ):
            await messages.handle_group_message_reaction(reaction_update, bot, state)

        process_reaction.assert_awaited_once_with(
            reaction_update,
            target_author_user_id=AUTHOR_ID,
            conversation_mode_active=True,
            actor_is_admin=False,
            actor_is_group_actor=False,
        )
        send_chunks.assert_awaited_once_with(
            bot,
            CHAT_ID,
            "Карма неизвестный пользователь изменена на +1. Текущая карма: 3.",
            reply_to_message_id=55,
        )

    async def test_thumbs_down_reaction_uses_history_author_for_reputation(self):
        bot = FakeBot()
        state = FakeState()
        state.storage.set_chat_data(
            bot,
            CHAT_ID,
            {
                "history": [
                    {
                        "role": "user",
                        "content": "Test User: useful answer",
                        "author_id": AUTHOR_ID,
                        "message_id": 55,
                    }
                ]
            },
        )
        reaction_update = make_reaction_update(
            new_reaction=(emoji_reaction("\U0001f44e"),)
        )

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(
                messages,
                "process_reaction_reputation_signal",
                AsyncMock(
                    return_value=SimpleNamespace(
                        processed=True,
                        event=SimpleNamespace(outcome="karma_decremented"),
                        reputation=SimpleNamespace(karma=2),
                    )
                ),
            ) as process_reaction,
            patch.object(messages, "send_text_in_chunks", AsyncMock()) as send_chunks,
        ):
            await messages.handle_group_message_reaction(reaction_update, bot, state)

        process_reaction.assert_awaited_once_with(
            reaction_update,
            target_author_user_id=AUTHOR_ID,
            conversation_mode_active=True,
            actor_is_admin=False,
            actor_is_group_actor=False,
        )
        send_chunks.assert_awaited_once_with(
            bot,
            CHAT_ID,
            "Карма неизвестный пользователь изменена на -1. Текущая карма: 2.",
            reply_to_message_id=55,
        )

    async def test_thumbs_up_reaction_without_injected_state_is_skipped(self):
        bot = FakeBot()
        reaction_update = make_reaction_update(
            new_reaction=(emoji_reaction("\U0001f44d"),)
        )

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(
                messages,
                "process_reaction_reputation_signal",
                AsyncMock(),
            ) as process_reaction,
        ):
            await messages.handle_group_message_reaction(reaction_update, bot)

        process_reaction.assert_not_awaited()

    async def test_reaction_from_group_actor_without_user_counts_for_reputation(self):
        bot = FakeBot()
        state = FakeState()
        state.storage.set_chat_data(
            bot,
            CHAT_ID,
            {
                "history": [
                    {
                        "role": "user",
                        "content": "Test User: useful answer",
                        "author_id": AUTHOR_ID,
                        "message_id": 55,
                    }
                ]
            },
        )
        reaction_update = make_reaction_update(
            user=None,
            actor_chat=SimpleNamespace(id=CHAT_ID),
            new_reaction=(emoji_reaction("\U0001f44d"),),
        )
        reaction_update.user = None

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(
                messages,
                "process_reaction_reputation_signal",
                AsyncMock(
                    return_value=SimpleNamespace(
                        processed=True,
                        event=SimpleNamespace(outcome="karma_incremented"),
                        reputation=SimpleNamespace(karma=3),
                    )
                ),
            ) as process_reaction,
            patch.object(messages, "send_text_in_chunks", AsyncMock()),
        ):
            await messages.handle_group_message_reaction(reaction_update, bot, state)

        process_reaction.assert_awaited_once_with(
            reaction_update,
            target_author_user_id=AUTHOR_ID,
            conversation_mode_active=True,
            actor_is_admin=True,
            actor_is_group_actor=True,
        )
        self.assertEqual(
            messages.reputation_reaction_actor_user_id(reaction_update),
            GROUP_ANONYMOUS_BOT_USER_ID,
        )

    async def test_thumbs_up_reaction_without_history_author_is_skipped(self):
        bot = FakeBot()
        state = FakeState()
        reaction_update = make_reaction_update(
            new_reaction=(emoji_reaction("\U0001f44d"),)
        )

        with (
            patch.object(messages, "get_or_create_group", AsyncMock(return_value=GROUP_ID)),
            patch.object(
                messages,
                "get_conversation_settings",
                AsyncMock(return_value=active_settings()),
            ),
            patch.object(
                messages,
                "process_reaction_reputation_signal",
                AsyncMock(),
            ) as process_reaction,
        ):
            await messages.handle_group_message_reaction(reaction_update, bot, state)

        process_reaction.assert_not_awaited()

    async def test_unsupported_reaction_is_ignored_before_settings_lookup(self):
        bot = FakeBot()
        state = FakeState()
        reaction_update = make_reaction_update(
            new_reaction=(emoji_reaction("\u2764\ufe0f"),)
        )

        with (
            patch.object(messages, "get_or_create_group", AsyncMock()) as get_group,
            patch.object(
                messages,
                "process_reaction_reputation_signal",
                AsyncMock(),
            ) as process_reaction,
        ):
            await messages.handle_group_message_reaction(reaction_update, bot, state)

        get_group.assert_not_awaited()
        process_reaction.assert_not_awaited()



class MultiAgentMessageFlowTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, mode, *, cap_blocked=False, spam_stopped=False,
                       configured=True, revoke=None, empty=False):
        from contextlib import ExitStack
        from src.handlers import multi_agent

        bot, state = FakeBot(), FakeState()
        message = make_direct_reply_message() if mode == "direct" else make_group_text_message()
        settings = active_settings(multi_agent_enabled=True)
        access = {"allowed": True}
        result = multi_agent.MultiAgentResponse(()) if empty else multi_agent.MultiAgentResponse((
            multi_agent.MultiAgentAnswer("A", "openai", "first answer"),
            multi_agent.MultiAgentAnswer("B", "deepseek", "second answer"),
        ))

        async def generate(**kwargs):
            if revoke == "stop":
                settings["is_active"] = False
            if revoke == "allowlist":
                access["allowed"] = False
            return result

        mocks = {
            "is_client_group_allowed": AsyncMock(side_effect=lambda _: access["allowed"]),
            "get_or_create_group": AsyncMock(return_value=GROUP_ID),
            "get_conversation_settings": AsyncMock(return_value=settings),
            "record_assistant_call": AsyncMock(return_value=blocked_cap_result() if cap_blocked else allowed_cap_result()),
            "record_group_member_message": AsyncMock(),
            "remember_telegram_user": AsyncMock(),
            "update_message_counter_and_time": AsyncMock(),
            "get_role_and_goal": AsyncMock(return_value=("role", "goal")),
            "get_bot_display_name": AsyncMock(return_value="Test Bot"),
            "try_is_user_admin": AsyncMock(return_value=False),
            "process_reputation_signal": AsyncMock(return_value=SimpleNamespace(processed=False)),
            "review_message_for_spam": AsyncMock(return_value=spam_result(stopped=spam_stopped)),
            "_request_llm_response": AsyncMock(return_value="ordinary answer"),
            "send_text_in_chunks": AsyncMock(),
            "reset_message_counter": AsyncMock(),
        }
        with ExitStack() as stack:
            for name, mock in mocks.items():
                stack.enter_context(patch.object(messages, name, mock))
            stack.enter_context(patch.object(multi_agent.deepseek_api, "is_configured", return_value=configured))
            request = stack.enter_context(patch.object(multi_agent, "build_multi_agent_response_with_typing", AsyncMock(side_effect=generate)))
            send = stack.enter_context(patch.object(multi_agent, "send_multi_agent_response", AsyncMock()))
            if mode == "direct":
                await messages.handle_reply_to_bot(message, state, bot)
            else:
                await messages.handle_group_messages(message, state, bot)
        return mocks, request, send, state.storage.get_chat_data(bot, CHAT_ID), result

    async def test_both_trigger_paths_count_once_and_store_delivered_answers_once(self):
        for mode in ("direct", "name_trigger"):
            with self.subTest(mode=mode):
                mocks, request, send, data, result = await self.exercise(mode)
                mocks["record_assistant_call"].assert_awaited_once()
                mocks["_request_llm_response"].assert_not_awaited()
                request.assert_awaited_once()
                self.assertEqual(request.call_args.kwargs["mode"], mode)
                send.assert_awaited_once()
                if mode == "direct":
                    self.assertEqual(send.call_args.kwargs["reply_to_message_id"], 55)
                entries = [entry for entry in data["history"] if entry["role"] == "assistant"]
                self.assertEqual(len(entries), 1)
                self.assertIn(result.text, entries[0]["content"])
                mocks["reset_message_counter"].assert_awaited_once()
                if mode == "name_trigger":
                    self.assertEqual(data["pending_history"], [])

    async def test_cap_and_moderation_suppress_both_providers(self):
        for mode in ("direct", "name_trigger"):
            for gate in ("cap_blocked", "spam_stopped"):
                with self.subTest(mode=mode, gate=gate):
                    mocks, request, send, data, _ = await self.exercise(mode, **{gate: True})
                    request.assert_not_awaited()
                    send.assert_not_awaited()
                    mocks["_request_llm_response"].assert_not_awaited()

    async def test_missing_second_key_uses_ordinary_path(self):
        for mode in ("direct", "name_trigger"):
            with self.subTest(mode=mode):
                mocks, request, send, data, _ = await self.exercise(mode, configured=False)
                request.assert_not_awaited()
                send.assert_not_awaited()
                mocks["_request_llm_response"].assert_awaited_once()
                mocks["send_text_in_chunks"].assert_awaited_once()

    async def test_stop_or_authorization_revocation_prevents_delivery_and_history(self):
        for mode in ("direct", "name_trigger"):
            for revoke in ("stop", "allowlist"):
                with self.subTest(mode=mode, revoke=revoke):
                    mocks, request, send, data, _ = await self.exercise(mode, revoke=revoke)
                    request.assert_awaited_once()
                    send.assert_not_awaited()
                    self.assertFalse(any(entry["role"] == "assistant" for entry in data["history"]))
                    mocks["reset_message_counter"].assert_awaited_once()

    async def test_total_failure_resets_counter_without_history_or_vote(self):
        for mode in ("direct", "name_trigger"):
            with self.subTest(mode=mode):
                mocks, request, send, data, _ = await self.exercise(mode, empty=True)
                request.assert_awaited_once()
                send.assert_not_awaited()
                self.assertFalse(any(entry["role"] == "assistant" for entry in data["history"]))
                mocks["reset_message_counter"].assert_awaited_once()

if __name__ == "__main__":
    unittest.main()
