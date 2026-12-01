import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.slices.anti_spam.application.spam_vote_sessions import (
    StartSpamVoteSessionCommand,
    start_spam_vote_session,
)


CALLBACKS_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "handlers" / "anti_spam" / "callbacks.py"
)
CALLBACKS_SPEC = importlib.util.spec_from_file_location(
    "spam_vote_callbacks_under_test",
    CALLBACKS_PATH,
)
if CALLBACKS_SPEC is None or CALLBACKS_SPEC.loader is None:
    raise RuntimeError("failed to load spam vote callback handler")
callbacks_module = importlib.util.module_from_spec(CALLBACKS_SPEC)
CALLBACKS_SPEC.loader.exec_module(callbacks_module)
process_spam_vote_callback = callbacks_module.process_spam_vote_callback


CHAT_ID = -1001234567890
MESSAGE_ID = 55
SESSION_KEY = f"telegram-group:{CHAT_ID}:message:{MESSAGE_ID}:spam-vote"
NOW = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)


class FakeTelegramError(Exception):
    pass


class MemoryVoteRepository:
    def __init__(self, session=None):
        self.session = session
        self.saved = []
        self.preclaimed_keys = set()
        self.claimed = []
        self.inflight_claims = set()

    async def get_session(self, vote_session_key):
        if self.session and self.session.vote_session_key == vote_session_key:
            return self.session
        return None

    async def save_session(self, session):
        self.session = session
        self.saved.append(session)
        if session.resolution_action_status != "not_attempted":
            self.inflight_claims.discard(session.vote_session_key)
        return session

    async def claim_pending_resolution_action(self, vote_session_key, *, claimed_at=None):
        if (
            self.session is None
            or self.session.vote_session_key != vote_session_key
            or vote_session_key in self.preclaimed_keys
            or vote_session_key in self.inflight_claims
            or self.session.status not in {"resolved_spam", "resolved_not_spam", "expired"}
            or self.session.resolution_action_status != "not_attempted"
            or self.session.failure_error_code is not None
        ):
            return None
        claimed = self.session
        self.inflight_claims.add(vote_session_key)
        self.claimed.append(vote_session_key)
        return claimed


class MemorySessionStore:
    def __init__(self):
        self.session = None

    def get_vote_session(self, vote_session_key):
        return self.session

    def save_vote_session(self, session):
        self.session = session
        return session


class MemoryReviewRepository:
    def __init__(self, review=None):
        self.review = review

    async def get_review(self, review_key):
        del review_key
        return self.review


class FakeCallbackQuery:
    def __init__(
        self,
        *,
        user_id=7,
        data=f"spam_vote:spam:{CHAT_ID}:{MESSAGE_ID}",
        chat_id=CHAT_ID,
        callback_message_id=777,
    ):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id)
        self.message = SimpleNamespace(
            chat=SimpleNamespace(id=chat_id),
            message_id=callback_message_id,
        )
        self.answers = []

    async def answer(self, **kwargs):
        self.answers.append(kwargs)


class FakeBot:
    def __init__(
        self,
        *,
        delete_errors=None,
        ban_error=None,
        send_error=None,
        admin_user_ids=None,
    ):
        self.delete_errors = delete_errors or {}
        self.ban_error = ban_error
        self.send_error = send_error
        self.admin_user_ids = set(admin_user_ids or ())
        self.deleted_messages = []
        self.banned_members = []
        self.sent_messages = []

    async def delete_message(self, **kwargs):
        self.deleted_messages.append(kwargs)
        error = self.delete_errors.get(kwargs["message_id"])
        if error is not None:
            raise error

    async def ban_chat_member(self, **kwargs):
        self.banned_members.append(kwargs)
        if self.ban_error is not None:
            raise self.ban_error

    async def send_message(self, *args, **kwargs):
        self.sent_messages.append((args, kwargs))
        if self.send_error is not None:
            raise self.send_error

    async def get_chat_member(self, chat_id, user_id):
        del chat_id
        status = "administrator" if user_id in self.admin_user_ids else "member"
        return SimpleNamespace(status=status)


def make_session():
    store = MemorySessionStore()
    return start_spam_vote_session(
        StartSpamVoteSessionCommand(
            vote_session_key=SESSION_KEY,
            telegram_chat_id=CHAT_ID,
            telegram_message_id=MESSAGE_ID,
            author_telegram_user_id=42,
            author_display_name="Author",
            voting_message_id=777,
            group_title="Group",
        ),
        store,
        now=NOW,
    )


class SpamVoteCallbackHandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        delay = patch("src.infrastructure.telegram.message_sender.SEND_DELAY_SECONDS", 0)
        delay.start()
        self.addCleanup(delay.stop)
        patcher = patch(
            "src.slices.participant_reputation.infrastructure.group_member_state_repository.GroupMemberStateRepository",
            autospec=True,
        )
        self.member_repository = patcher.start().return_value
        self.addCleanup(patcher.stop)

    async def test_malformed_callback_data_is_rejected_with_alert(self):
        callback = FakeCallbackQuery(data="bad")

        events = await process_spam_vote_callback(
            callback,
            FakeBot(),
            repository=MemoryVoteRepository(make_session()),
            now=NOW,
        )

        self.assertEqual(events, ())
        self.assertEqual(
            callback.answers,
            [{"text": "Некорректные данные голосования", "show_alert": True}],
        )

    async def test_reviewed_message_author_cannot_vote(self):
        callback = FakeCallbackQuery(user_id=42)
        repo = MemoryVoteRepository(make_session())

        events = await process_spam_vote_callback(
            callback,
            FakeBot(),
            repository=repo,
            now=NOW,
        )

        self.assertEqual(repo.saved, [])
        self.assertEqual(events[0]["outcome"], "rejected_author_vote")
        self.assertEqual(
            callback.answers,
            [{"text": "Нельзя голосовать за свое сообщение", "show_alert": True}],
        )

    async def test_vote_is_recorded_and_callback_answered(self):
        callback = FakeCallbackQuery(user_id=7)
        repo = MemoryVoteRepository(make_session())

        events = await process_spam_vote_callback(
            callback,
            FakeBot(),
            repository=repo,
            now=NOW,
        )

        self.assertEqual(repo.session.votes.spam_count, 1)
        self.assertEqual(events[0]["outcome"], "vote_accepted")
        self.assertEqual(callback.answers, [{"text": "Голос принят", "show_alert": False}])

    async def test_callback_chat_must_match_vote_session(self):
        callback = FakeCallbackQuery(user_id=7, chat_id=CHAT_ID - 1)
        repo = MemoryVoteRepository(make_session())

        events = await process_spam_vote_callback(
            callback,
            FakeBot(),
            repository=repo,
            now=NOW,
        )

        self.assertEqual(events, ())
        self.assertEqual(repo.saved, [])
        self.assertEqual(
            callback.answers,
            [{"text": "Некорректные данные голосования", "show_alert": True}],
        )

    async def test_callback_voting_message_must_match_session(self):
        callback = FakeCallbackQuery(user_id=7, callback_message_id=778)
        repo = MemoryVoteRepository(make_session())

        events = await process_spam_vote_callback(
            callback,
            FakeBot(),
            repository=repo,
            now=NOW,
        )

        self.assertEqual(events, ())
        self.assertEqual(repo.saved, [])
        self.assertEqual(
            callback.answers,
            [{"text": "Некорректные данные голосования", "show_alert": True}],
        )

    async def test_vote_change_updates_existing_vote(self):
        repo = MemoryVoteRepository(make_session())
        bot = FakeBot()
        first = FakeCallbackQuery(user_id=7, data=f"spam_vote:spam:{CHAT_ID}:{MESSAGE_ID}")
        second = FakeCallbackQuery(
            user_id=7,
            data=f"spam_vote:not_spam:{CHAT_ID}:{MESSAGE_ID}",
        )

        await process_spam_vote_callback(first, bot, repository=repo, now=NOW)
        events = await process_spam_vote_callback(second, bot, repository=repo, now=NOW)

        self.assertEqual(repo.session.votes.spam_count, 0)
        self.assertEqual(repo.session.votes.not_spam_count, 1)
        self.assertEqual(events[0]["outcome"], "vote_changed")
        self.assertEqual(second.answers, [{"text": "Голос обновлен", "show_alert": False}])

    async def test_closed_session_is_rejected(self):
        repo = MemoryVoteRepository(make_session())
        repo.session = repo.session.__class__(
            **{
                **repo.session.__dict__,
                "status": "resolved_not_spam",
                "closed_at": NOW,
                "resolution_reason": "vote_threshold",
                "resolution_action": "delete_vote_only",
                "resolution_action_status": "succeeded",
            }
        )
        callback = FakeCallbackQuery(user_id=7)

        events = await process_spam_vote_callback(
            callback,
            FakeBot(),
            repository=repo,
            now=NOW,
        )

        self.assertEqual(events[0]["outcome"], "rejected_closed_session")
        self.assertEqual(
            callback.answers,
            [{"text": "Голосование уже закрыто", "show_alert": True}],
        )

    async def test_spam_threshold_resolves_through_moderation_adapters(self):
        repo = MemoryVoteRepository(make_session())
        bot = FakeBot()

        for user_id in (7, 8, 9):
            await process_spam_vote_callback(
                FakeCallbackQuery(user_id=user_id),
                bot,
                repository=repo,
                now=NOW,
            )

        self.assertEqual(repo.session.status, "resolved_spam")
        self.assertEqual(repo.session.resolution_action_status, "succeeded")
        self.assertIn({"chat_id": CHAT_ID, "message_id": MESSAGE_ID}, bot.deleted_messages)
        self.assertEqual(
            bot.banned_members,
            [{"chat_id": CHAT_ID, "user_id": 42, "until_date": None}],
        )
        self.assertEqual(repo.claimed, [SESSION_KEY])

    async def test_admin_vote_resolves_through_moderation_adapters(self):
        repo = MemoryVoteRepository(make_session())
        bot = FakeBot(admin_user_ids={7})

        events = await process_spam_vote_callback(
            FakeCallbackQuery(user_id=7),
            bot,
            repository=repo,
            now=NOW,
        )

        self.assertEqual(repo.session.status, "resolved_spam")
        self.assertEqual(repo.session.votes.spam_count, 1)
        self.assertEqual(repo.session.resolution_reason, "privileged_vote")
        self.assertEqual(repo.session.resolution_action_status, "succeeded")
        self.member_repository.mark_seen_in_spam.assert_awaited_once_with(
            telegram_chat_id=CHAT_ID,
            telegram_user_id=42,
            observed_at=NOW,
        )
        self.assertEqual(
            bot.banned_members,
            [{"chat_id": CHAT_ID, "user_id": 42, "until_date": None}],
        )
        self.assertTrue(
            any(
                event["event_type"] == "spam_vote_resolved"
                and event["outcome"] == "resolved_spam"
                and event["resolution_reason"] == "privileged_vote"
                and event["is_privileged_vote"] is True
                for event in events
            )
        )

    async def test_resolved_callback_does_not_apply_actions_when_claim_is_taken(self):
        repo = MemoryVoteRepository(make_session())
        bot = FakeBot()

        for user_id in (7, 8):
            await process_spam_vote_callback(
                FakeCallbackQuery(user_id=user_id),
                bot,
                repository=repo,
                now=NOW,
            )
        repo.preclaimed_keys.add(SESSION_KEY)
        events = await process_spam_vote_callback(
            FakeCallbackQuery(user_id=9),
            bot,
            repository=repo,
            now=NOW,
        )

        self.assertEqual(repo.session.status, "resolved_spam")
        self.assertEqual(repo.session.resolution_action_status, "not_attempted")
        self.assertEqual(repo.claimed, [])
        self.assertEqual(bot.deleted_messages, [])
        self.assertEqual(bot.banned_members, [])
        self.assertFalse(
            any(event["event_type"] == "spam_action_attempted" for event in events)
        )

    async def test_spam_resolution_missing_permission_sends_visible_warning(self):
        repo = MemoryVoteRepository(make_session())
        review_repo = MemoryReviewRepository(
            SimpleNamespace(
                spam_probability=0.73,
                author=SimpleNamespace(username="author", full_name="Author"),
            )
        )
        bot = FakeBot(
            delete_errors={
                MESSAGE_ID: FakeTelegramError("not enough rights to delete"),
            }
        )

        events = ()
        for user_id in (7, 8, 9):
            events = await process_spam_vote_callback(
                FakeCallbackQuery(user_id=user_id),
                bot,
                repository=repo,
                review_repository=review_repo,
                now=NOW,
            )

        self.assertEqual(repo.session.resolution_action_status, "failed_missing_permissions")
        self.member_repository.mark_seen_in_spam.assert_awaited_once()
        self.assertEqual(len(bot.sent_messages), 1)
        self.assertIn("недостаточно прав", bot.sent_messages[0][0][1])
        self.assertIn("73%", bot.sent_messages[0][0][1])
        self.assertTrue(
            any(
                event["action"] == "send_missing_permission_warning"
                and event["status"] == "succeeded"
                for event in events
                if event["event_type"] == "spam_action_attempted"
            )
        )

    async def test_not_spam_apology_send_failure_is_saved_as_provider_error(self):
        repo = MemoryVoteRepository(make_session())
        bot = FakeBot(send_error=FakeTelegramError("telegram unavailable"))

        events = ()
        for user_id in (7, 8, 9, 10):
            events = await process_spam_vote_callback(
                FakeCallbackQuery(
                    user_id=user_id,
                    data=f"spam_vote:not_spam:{CHAT_ID}:{MESSAGE_ID}",
                ),
                bot,
                repository=repo,
                now=NOW,
            )

        self.assertEqual(repo.session.status, "resolved_not_spam")
        self.assertEqual(repo.session.resolution_action_status, "failed_provider_error")
        self.member_repository.mark_seen_in_spam.assert_not_awaited()
        self.assertEqual(repo.session.failure_error_code, "E503_TELEGRAM_PROVIDER_ERROR")
        self.assertTrue(
            any(
                event["action"] == "send_apology"
                and event["status"] == "failed_provider_error"
                for event in events
                if event["event_type"] == "spam_action_attempted"
            )
        )


if __name__ == "__main__":
    unittest.main()
