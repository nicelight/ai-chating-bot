import unittest
import os
import tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite

from src.contracts import (
    GroupMemberState,
    GroupMemberStateOwner,
    ParticipantReputation,
    SpamVoteThresholds,
    TelegramUserActor,
)
from src.database.database import _initialize_l1_1_tables
from src.handlers.anti_spam.integration import (
    process_manual_karma_adjustment_signal,
    process_reaction_reputation_signal,
    process_reputation_signal,
    reaction_update_adds_reputation_reaction,
    reaction_update_adds_thumbs_up,
    recent_observations_from_history,
    review_message_for_spam,
    start_manual_report_vote_session,
)
from src.infrastructure.telegram.actors import GROUP_ANONYMOUS_BOT_USER_ID
from src.infrastructure.telegram.moderation import TelegramModerationResult
from src.slices.anti_spam.application.policy_decisions import SpamReviewThresholds
from src.slices.participant_reputation.infrastructure.reputation_repository import (
    ParticipantReputationRepository,
)


CHAT_ID = -1001234567890
MESSAGE_ID = 55
AUTHOR_ID = 42
NOW = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)


class FakeReputationRepository:
    def __init__(self, *, karma=0, has_event=False):
        self.has_event = has_event
        self.reputations = {}
        self.saved_events = []
        self.atomic_calls = []
        self.seen_in_spam = []
        self.seen_in_profanity = []
        if karma is not None:
            self.reputations[AUTHOR_ID] = ParticipantReputation(
                id=f"reputation:{AUTHOR_ID}",
                reputation_key=f"telegram-user:{AUTHOR_ID}:reputation",
                created_at=NOW,
                actor=TelegramUserActor(
                    type="telegram_user",
                    telegram_user_id=AUTHOR_ID,
                    display_name="Author",
                ),
                telegram_user_id=AUTHOR_ID,
                karma=karma,
                source="reply_thanks",
                updated_at=NOW,
            )

    async def has_reputation_event(self, event_key):
        return self.has_event

    async def get_participant_reputation(self, telegram_user_id):
        return self.reputations.get(telegram_user_id)

    async def save_participant_reputation(self, reputation):
        self.reputations[reputation.telegram_user_id] = reputation
        return reputation

    async def save_reputation_event(self, event):
        self.saved_events.append(event)
        return True

    async def record_reputation_event_and_increment(self, event, reputation, *, actor_is_admin=False):
        self.atomic_calls.append((event, reputation))
        if self.has_event:
            return False, self.reputations.get(event.target_user_id)
        self.saved_events.append(event)
        existing = self.reputations.get(event.target_user_id)
        if existing is None:
            self.reputations[event.target_user_id] = reputation
        else:
            self.reputations[event.target_user_id] = ParticipantReputation(
                id=existing.id,
                reputation_key=existing.reputation_key,
                created_at=existing.created_at,
                actor=existing.actor,
                telegram_user_id=existing.telegram_user_id,
                karma=existing.karma + event.karma_delta,
                source=reputation.source,
                updated_at=reputation.updated_at,
                last_event_id=reputation.last_event_id,
            )
        return True, self.reputations.get(event.target_user_id)

    async def mark_seen_in_spam(self, **kwargs):
        self.seen_in_spam.append(kwargs)

    async def mark_seen_in_profanity(self, **kwargs):
        self.seen_in_profanity.append(kwargs)


class FakeGroupMemberStateRepository:
    def __init__(self, state):
        self.reputations = {state.telegram_user_id: state}
        self.saved_events = []
        self.seen_in_spam = []
        self.seen_in_profanity = []

    async def has_reputation_event(self, event_key):
        return False

    async def get_participant_reputation(self, telegram_user_id):
        return self.reputations.get(telegram_user_id)

    async def save_participant_reputation(self, reputation):
        self.reputations[reputation.telegram_user_id] = reputation
        return reputation

    async def save_reputation_event(self, event):
        self.saved_events.append(event)
        return True

    async def record_reputation_event_and_increment(self, event, reputation, *, actor_is_admin=False):
        self.saved_events.append(event)
        self.reputations[event.target_user_id] = reputation
        return True, reputation

    async def mark_seen_in_spam(self, **kwargs):
        self.seen_in_spam.append(kwargs)

    async def mark_seen_in_profanity(self, **kwargs):
        self.seen_in_profanity.append(kwargs)


class FakeReviewRepository:
    def __init__(self):
        self.reviews = []

    async def save_review(self, review):
        self.reviews.append(review)
        return review


class FakeVoteRepository:
    def __init__(self, *, existing_session=None):
        self.sessions = []
        self.existing_session = existing_session

    async def get_session(self, vote_session_key):
        if (
            self.existing_session is not None
            and self.existing_session.vote_session_key == vote_session_key
        ):
            return self.existing_session
        for session in self.sessions:
            if session.vote_session_key == vote_session_key:
                return session
        return None

    async def save_session(self, session):
        self.sessions.append(session)
        self.existing_session = session
        return session


class FakeBot:
    def __init__(
        self,
        *,
        send_error=None,
        member_status="member",
        get_chat_member_error=None,
    ):
        self.sent_messages = []
        self.send_error = send_error
        self.member_status = member_status
        self.get_chat_member_error = get_chat_member_error
        self.chat_member_requests = []

    async def send_message(self, *args, **kwargs):
        if self.send_error is not None:
            raise self.send_error
        self.sent_messages.append((args, kwargs))
        return SimpleNamespace(message_id=777)

    async def get_chat_member(self, chat_id, user_id):
        if self.get_chat_member_error is not None:
            raise self.get_chat_member_error
        self.chat_member_requests.append((chat_id, user_id))
        return SimpleNamespace(status=self.member_status)


def make_message(
    *,
    text="hello",
    message_id=MESSAGE_ID,
    author_id=AUTHOR_ID,
    is_bot=False,
    reply_to_message=None,
    sender_chat=None,
    chat_type="supergroup",
):
    return SimpleNamespace(
        message_id=message_id,
        text=text,
        caption=None,
        chat=SimpleNamespace(
            id=CHAT_ID,
            title="Group",
            username="group",
            type=chat_type,
        ),
        from_user=SimpleNamespace(
            id=author_id,
            full_name="Author",
            username="author",
            is_bot=is_bot,
        ),
        sender_chat=sender_chat,
        reply_to_message=reply_to_message,
    )


def make_reaction_update(
    *,
    message_id=MESSAGE_ID,
    actor_id=100,
    old_reaction=(),
    new_reaction=(),
    user=None,
    actor_chat=None,
):
    return SimpleNamespace(
        message_id=message_id,
        chat=SimpleNamespace(id=CHAT_ID, title="Group", username="group"),
        user=(
            user
            if user is not None
            else SimpleNamespace(id=actor_id, full_name="Reactor", is_bot=False)
        ),
        actor_chat=actor_chat,
        old_reaction=list(old_reaction),
        new_reaction=list(new_reaction),
    )


def emoji_reaction(emoji):
    return SimpleNamespace(type="emoji", emoji=emoji)


def classifier_result(probability, *, profanity=None):
    if profanity is None:
        profanity = SimpleNamespace(
            present=False,
            obfuscated=False,
            severity="none",
            confidence=0.0,
        )
    return SimpleNamespace(
        classifier_provider="openai",
        model="spam-model",
        fallback_to_primary_model=False,
        error_code=None,
        succeeded=True,
        output=SimpleNamespace(
            spam_probability=probability,
            confidence=0.9,
            category="promo",
            short_reason="promotional pattern",
            profanity=profanity,
        ),
    )


def make_group_member_state(
    *,
    user_id=AUTHOR_ID,
    karma=0,
    first_seen_at=NOW - timedelta(days=4),
    message_count=6,
    was_seen_in_spam=False,
):
    return GroupMemberState(
        id=f"member-state:{CHAT_ID}:{user_id}",
        member_state_key=f"telegram-group:{CHAT_ID}:user:{user_id}:member-state",
        created_at=first_seen_at,
        updated_at=NOW,
        owner=GroupMemberStateOwner(
            type="telegram_group",
            telegram_chat_id=CHAT_ID,
            title="Group",
        ),
        telegram_chat_id=CHAT_ID,
        telegram_user_id=user_id,
        first_seen_at=first_seen_at,
        message_count=message_count,
        was_seen_in_spam=was_seen_in_spam,
        was_seen_in_profanity=False,
        karma=karma,
        is_admin=False,
        is_privileged=False,
        display_name="Author",
    )


class L11MessageIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        delay = patch("src.infrastructure.telegram.message_sender.SEND_DELAY_SECONDS", 0)
        delay.start()
        self.addCleanup(delay.stop)

    async def test_reputation_signal_requires_active_conversation(self):
        replied = SimpleNamespace(
            message_id=54,
            from_user=SimpleNamespace(id=AUTHOR_ID, is_bot=False),
        )
        message = make_message(text="спасибо", author_id=100, reply_to_message=replied)
        repo = FakeReputationRepository(karma=0)

        inactive = await process_reputation_signal(
            message,
            conversation_mode_active=False,
            repository=repo,
            now=NOW,
        )
        active = await process_reputation_signal(
            message,
            conversation_mode_active=True,
            repository=repo,
            now=NOW,
        )

        self.assertFalse(inactive.processed)
        self.assertTrue(active.processed)
        self.assertEqual(repo.reputations[AUTHOR_ID].karma, 1)
        self.assertEqual(len(repo.saved_events), 1)
        self.assertEqual(len(repo.atomic_calls), 1)

    async def test_anonymous_sender_chat_reply_thumbs_up_increments_replied_author(self):
        replied = SimpleNamespace(
            message_id=54,
            from_user=SimpleNamespace(id=AUTHOR_ID, is_bot=False),
        )
        message = make_message(
            text="\U0001f44d",
            author_id=1087968824,
            is_bot=True,
            reply_to_message=replied,
            sender_chat=SimpleNamespace(id=CHAT_ID, title="Group"),
        )
        repo = FakeReputationRepository(karma=0)

        result = await process_reputation_signal(
            message,
            conversation_mode_active=True,
            repository=repo,
            now=NOW,
        )

        self.assertTrue(result.processed)
        self.assertEqual(result.event.actor_user_id, 1087968824)
        self.assertEqual(result.event.target_user_id, AUTHOR_ID)
        self.assertEqual(repo.reputations[AUTHOR_ID].karma, 1)

    async def test_reputation_signal_is_idempotent_with_repository_transaction(self):
        db_file = tempfile.NamedTemporaryFile(delete=False)
        database_path = db_file.name
        db_file.close()
        try:
            async with aiosqlite.connect(database_path) as db:
                await _initialize_l1_1_tables(db)
                await db.commit()
            repo = ParticipantReputationRepository(database_path)
            replied = SimpleNamespace(
                message_id=54,
                from_user=SimpleNamespace(id=AUTHOR_ID, is_bot=False),
            )

            first = await process_reputation_signal(
                make_message(text="спасибо", author_id=100, reply_to_message=replied),
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )
            duplicate = await process_reputation_signal(
                make_message(text="спасибо", author_id=100, reply_to_message=replied),
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )
            second_message = await process_reputation_signal(
                make_message(
                    text="спасибо",
                    message_id=56,
                    author_id=101,
                    reply_to_message=replied,
                ),
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )

            saved = await repo.get_participant_reputation(AUTHOR_ID)
        finally:
            os.unlink(database_path)

        self.assertEqual(first.event.outcome, "karma_incremented")
        self.assertEqual(duplicate.event.outcome, "duplicate_event")
        self.assertEqual(second_message.event.outcome, "karma_incremented")
        self.assertEqual(saved.karma, 2)

    async def test_reputation_repository_lists_top_participants(self):
        db_file = tempfile.NamedTemporaryFile(delete=False)
        database_path = db_file.name
        db_file.close()
        try:
            async with aiosqlite.connect(database_path) as db:
                await _initialize_l1_1_tables(db)
                await db.commit()
            repo = ParticipantReputationRepository(database_path)
            for user_id in range(1, 32):
                await repo.save_participant_reputation(
                    ParticipantReputation(
                        id=f"reputation:{user_id}",
                        reputation_key=f"telegram-user:{user_id}:reputation",
                        created_at=NOW,
                        actor=TelegramUserActor(
                            type="telegram_user",
                            telegram_user_id=user_id,
                            display_name=f"User {user_id}",
                        ),
                        telegram_user_id=user_id,
                        karma=user_id,
                        source="manual_adjustment",
                        updated_at=NOW,
                    )
                )

            top = await repo.list_top_participant_reputations(limit=30)
        finally:
            os.unlink(database_path)

        self.assertEqual(len(top), 30)
        self.assertEqual(top[0].telegram_user_id, 31)
        self.assertEqual(top[0].karma, 31)
        self.assertEqual(top[-1].telegram_user_id, 2)
        self.assertEqual(top[-1].karma, 2)

    async def test_reaction_reputation_signal_is_idempotent_per_actor_and_target_message(self):
        db_file = tempfile.NamedTemporaryFile(delete=False)
        database_path = db_file.name
        db_file.close()
        try:
            async with aiosqlite.connect(database_path) as db:
                await _initialize_l1_1_tables(db)
                await db.commit()
            repo = ParticipantReputationRepository(database_path)
            for user_id in (100, 101):
                await repo.save_participant_reputation(
                    ParticipantReputation(
                        id=f"reputation:{user_id}",
                        reputation_key=f"telegram-user:{user_id}:reputation",
                        created_at=NOW,
                        actor=TelegramUserActor(
                            type="telegram_user",
                            telegram_user_id=user_id,
                        ),
                        telegram_user_id=user_id,
                        karma=1,
                        source="reply_thanks",
                        updated_at=NOW,
                    )
                )
            reaction_update = make_reaction_update(
                new_reaction=(emoji_reaction("\U0001f44d"),)
            )

            first = await process_reaction_reputation_signal(
                reaction_update,
                target_author_user_id=AUTHOR_ID,
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )
            duplicate = await process_reaction_reputation_signal(
                reaction_update,
                target_author_user_id=AUTHOR_ID,
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )
            second_actor = await process_reaction_reputation_signal(
                make_reaction_update(
                    actor_id=101,
                    new_reaction=(emoji_reaction("\U0001f44d\U0001f3fd"),),
                ),
                target_author_user_id=AUTHOR_ID,
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )

            saved = await repo.get_participant_reputation(AUTHOR_ID)
        finally:
            os.unlink(database_path)

        self.assertEqual(first.event.outcome, "karma_incremented")
        self.assertEqual(first.event.karma_delta, 1)
        self.assertEqual(duplicate.event.outcome, "duplicate_event")
        self.assertEqual(second_actor.event.outcome, "karma_incremented")
        self.assertEqual(second_actor.event.karma_delta, 1)
        self.assertEqual(saved.karma, 2)

    async def test_negative_reaction_reputation_signal_decrements_once(self):
        db_file = tempfile.NamedTemporaryFile(delete=False)
        database_path = db_file.name
        db_file.close()
        try:
            async with aiosqlite.connect(database_path) as db:
                await _initialize_l1_1_tables(db)
                await db.commit()
            repo = ParticipantReputationRepository(database_path)
            await repo.save_participant_reputation(
                ParticipantReputation(
                    id=f"reputation:{AUTHOR_ID}",
                    reputation_key=f"telegram-user:{AUTHOR_ID}:reputation",
                    created_at=NOW,
                    actor=TelegramUserActor(
                        type="telegram_user",
                        telegram_user_id=AUTHOR_ID,
                    ),
                    telegram_user_id=AUTHOR_ID,
                    karma=2,
                    source="reply_thanks",
                    updated_at=NOW,
                )
            )

            reaction_update = make_reaction_update(
                new_reaction=(emoji_reaction("\U0001f44e"),)
            )
            first = await process_reaction_reputation_signal(
                reaction_update,
                target_author_user_id=AUTHOR_ID,
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )
            duplicate = await process_reaction_reputation_signal(
                reaction_update,
                target_author_user_id=AUTHOR_ID,
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )

            saved = await repo.get_participant_reputation(AUTHOR_ID)
        finally:
            os.unlink(database_path)

        self.assertEqual(first.event.outcome, "karma_decremented")
        self.assertEqual(first.event.karma_delta, -1)
        self.assertEqual(duplicate.event.outcome, "duplicate_event")
        self.assertEqual(saved.karma, 1)

    async def test_reaction_reputation_signal_uses_actor_karma_weight(self):
        repo = FakeReputationRepository(karma=0)
        repo.reputations[100] = ParticipantReputation(
            id="reputation:100",
            reputation_key="telegram-user:100:reputation",
            created_at=NOW,
            actor=TelegramUserActor(type="telegram_user", telegram_user_id=100),
            telegram_user_id=100,
            karma=51,
            source="reply_thanks",
            updated_at=NOW,
        )

        result = await process_reaction_reputation_signal(
            make_reaction_update(new_reaction=(emoji_reaction("\U0001f44d"),)),
            target_author_user_id=AUTHOR_ID,
            conversation_mode_active=True,
            repository=repo,
            now=NOW,
        )

        self.assertTrue(result.processed)
        self.assertEqual(result.event.karma_delta, 2)
        self.assertEqual(repo.reputations[AUTHOR_ID].karma, 2)

    async def test_reaction_reputation_signal_ignores_zero_karma_thumbs_up(self):
        result = await process_reaction_reputation_signal(
            make_reaction_update(new_reaction=(emoji_reaction("\U0001f44d"),)),
            target_author_user_id=AUTHOR_ID,
            conversation_mode_active=True,
            repository=FakeReputationRepository(karma=0),
            now=NOW,
        )

        self.assertFalse(result.processed)

    async def test_reaction_reputation_signal_applies_admin_weight(self):
        repo = FakeReputationRepository(karma=0)

        result = await process_reaction_reputation_signal(
            make_reaction_update(new_reaction=(emoji_reaction("\U0001f44d"),)),
            target_author_user_id=AUTHOR_ID,
            conversation_mode_active=True,
            actor_is_admin=True,
            repository=repo,
            now=NOW,
        )

        self.assertTrue(result.processed)
        self.assertEqual(result.event.karma_delta, 3)
        self.assertEqual(repo.reputations[AUTHOR_ID].karma, 3)

    async def test_manual_karma_adjustment_signal_is_idempotent(self):
        repo = FakeReputationRepository(karma=5)

        first = await process_manual_karma_adjustment_signal(
            telegram_chat_id=CHAT_ID,
            command_message_id=90,
            actor_user_id=100,
            target_user_id=AUTHOR_ID,
            replied_message_id=MESSAGE_ID,
            karma_delta=-7,
            repository=repo,
            now=NOW,
        )
        repo.has_event = True
        duplicate = await process_manual_karma_adjustment_signal(
            telegram_chat_id=CHAT_ID,
            command_message_id=90,
            actor_user_id=100,
            target_user_id=AUTHOR_ID,
            replied_message_id=MESSAGE_ID,
            karma_delta=-7,
            repository=repo,
            now=NOW,
        )

        self.assertTrue(first.processed)
        self.assertEqual(first.event.event_type, "manual_karma_adjusted")
        self.assertEqual(first.event.source_message_id, 90)
        self.assertEqual(first.event.replied_message_id, MESSAGE_ID)
        self.assertEqual(first.event.actor_user_id, 100)
        self.assertEqual(first.event.target_user_id, AUTHOR_ID)
        self.assertEqual(first.event.normalized_text, "manual_karma_adjustment:-7")
        self.assertEqual(first.event.karma_delta, -7)
        self.assertEqual(first.event.outcome, "karma_decremented")
        self.assertEqual(first.reputation.karma, -2)
        self.assertEqual(duplicate.event.outcome, "duplicate_event")
        self.assertEqual(duplicate.event.karma_delta, 0)

    async def test_manual_karma_adjustment_signal_accepts_username_form_without_reply(self):
        repo = FakeReputationRepository(karma=5)

        result = await process_manual_karma_adjustment_signal(
            telegram_chat_id=CHAT_ID,
            command_message_id=91,
            actor_user_id=100,
            target_user_id=AUTHOR_ID,
            replied_message_id=None,
            karma_delta=4,
            repository=repo,
            now=NOW,
        )

        self.assertTrue(result.processed)
        self.assertEqual(result.event.event_type, "manual_karma_adjusted")
        self.assertIsNone(result.event.replied_message_id)
        self.assertEqual(result.event.karma_delta, 4)
        self.assertEqual(result.event.outcome, "karma_incremented")
        self.assertEqual(result.reputation.karma, 9)

    async def test_group_actor_reaction_reputation_signal_is_idempotent(self):
        db_file = tempfile.NamedTemporaryFile(delete=False)
        database_path = db_file.name
        db_file.close()
        try:
            async with aiosqlite.connect(database_path) as db:
                await _initialize_l1_1_tables(db)
                await db.commit()
            repo = ParticipantReputationRepository(database_path)
            reaction_update = make_reaction_update(
                user=SimpleNamespace(id=GROUP_ANONYMOUS_BOT_USER_ID, is_bot=False),
                actor_chat=SimpleNamespace(id=CHAT_ID, title="Group"),
                new_reaction=(emoji_reaction("\U0001f44d"),),
            )
            reaction_update.user = None

            first = await process_reaction_reputation_signal(
                reaction_update,
                target_author_user_id=AUTHOR_ID,
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )
            duplicate = await process_reaction_reputation_signal(
                reaction_update,
                target_author_user_id=AUTHOR_ID,
                conversation_mode_active=True,
                repository=repo,
                now=NOW,
            )

            saved = await repo.get_participant_reputation(AUTHOR_ID)
        finally:
            os.unlink(database_path)

        self.assertEqual(first.event.outcome, "karma_incremented")
        self.assertEqual(first.event.actor_user_id, GROUP_ANONYMOUS_BOT_USER_ID)
        self.assertIn(
            f"reaction-thumbs-up:{GROUP_ANONYMOUS_BOT_USER_ID}",
            first.event.event_key,
        )
        self.assertEqual(duplicate.event.outcome, "duplicate_event")
        self.assertEqual(first.event.karma_delta, 3)
        self.assertEqual(saved.karma, 3)

    async def test_reaction_signal_requires_newly_added_reputation_reaction(self):
        self.assertTrue(
            reaction_update_adds_thumbs_up(
                make_reaction_update(new_reaction=(emoji_reaction("\U0001f44d"),))
            )
        )
        self.assertTrue(
            reaction_update_adds_reputation_reaction(
                make_reaction_update(new_reaction=(emoji_reaction("\U0001f44e"),))
            )
        )
        self.assertFalse(
            reaction_update_adds_thumbs_up(
                make_reaction_update(
                    old_reaction=(emoji_reaction("\U0001f44d"),),
                    new_reaction=(emoji_reaction("\U0001f44d"),),
                )
            )
        )

        result = await process_reaction_reputation_signal(
            make_reaction_update(new_reaction=(emoji_reaction("\u2764\ufe0f"),)),
            target_author_user_id=AUTHOR_ID,
            conversation_mode_active=True,
            repository=FakeReputationRepository(karma=0),
            now=NOW,
        )

        self.assertFalse(result.processed)

    async def test_low_karma_message_is_classified_and_vote_session_starts(self):
        message = make_message(text="airdrop https://example.com")
        review_repo = FakeReviewRepository()
        vote_repo = FakeVoteRepository()
        classifier = AsyncMock(return_value=classifier_result(0.5))
        events = []

        result = await review_message_for_spam(
            message,
            FakeBot(),
            conversation_mode_active=True,
            reputation_repository=FakeReputationRepository(karma=0),
            review_repository=review_repo,
            vote_repository=vote_repo,
            classifier=classifier,
            now=NOW,
            audit_sink=events.append,
        )

        classifier.assert_awaited_once()
        self.assertEqual(result.review.verdict, "needs_vote")
        self.assertEqual(len(vote_repo.sessions), 1)
        self.assertTrue(all(message.text not in str(event) for event in events))
        self.assertIn("vote_started", [event.get("outcome") for event in events])
        review_event = result.events[0]
        self.assertEqual(review_event["eligibility_karma_gate"], "karma_non_positive")
        self.assertEqual(
            review_event["high_risk_signals"],
            ("contains_url", "contains_scam_keyword"),
        )
        self.assertTrue(result.stopped_message_flow)

    async def test_trusted_group_member_skips_classifier_vote_and_spam_action(self):
        message = make_message(text="airdrop https://example.com")
        repo = FakeGroupMemberStateRepository(
            make_group_member_state(karma=0, message_count=6)
        )
        vote_repo = FakeVoteRepository()
        classifier = AsyncMock(return_value=classifier_result(0.9))

        result = await review_message_for_spam(
            message,
            FakeBot(),
            conversation_mode_active=True,
            reputation_repository=repo,
            review_repository=FakeReviewRepository(),
            vote_repository=vote_repo,
            classifier=classifier,
            now=NOW,
        )

        classifier.assert_not_awaited()
        self.assertEqual(result.review.verdict, "skipped")
        self.assertEqual(result.review.eligibility.karma_gate, "trusted_member_skipped")
        self.assertFalse(result.review.eligibility.checked)
        self.assertIsNone(result.review.classifier)
        self.assertEqual(vote_repo.sessions, [])
        self.assertEqual(repo.seen_in_spam, [])
        self.assertFalse(result.stopped_message_flow)

    async def test_trusted_group_member_skip_keeps_deterministic_profanity_active(self):
        message = make_message(text="нахуй")
        repo = FakeGroupMemberStateRepository(
            make_group_member_state(karma=0, message_count=6)
        )
        classifier = AsyncMock(return_value=classifier_result(0.9))

        with patch(
            "src.handlers.anti_spam.integration.mute_chat_member_until",
            AsyncMock(return_value=TelegramModerationResult(status="ok")),
        ) as mute_member:
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=repo,
                review_repository=FakeReviewRepository(),
                vote_repository=FakeVoteRepository(),
                classifier=classifier,
                now=NOW,
            )

        classifier.assert_not_awaited()
        mute_member.assert_awaited_once()
        self.assertEqual(result.review.verdict, "skipped")
        self.assertEqual(result.review.eligibility.karma_gate, "trusted_member_skipped")
        self.assertIsNotNone(result.review.profanity)
        self.assertEqual(result.review.profanity_action_status, "succeeded")
        self.assertEqual(repo.reputations[AUTHOR_ID].karma, -1)
        self.assertEqual(len(repo.seen_in_profanity), 1)

    async def test_configured_review_thresholds_are_used_for_vote_decision(self):
        message = make_message(text="airdrop https://example.com")
        bot = FakeBot()
        vote_repo = FakeVoteRepository()
        classifier = AsyncMock(return_value=classifier_result(0.5))

        with patch(
            "src.handlers.anti_spam.integration._spam_review_thresholds",
            return_value=SpamReviewThresholds(vote_threshold=0.6, auto_ban_threshold=0.9),
        ) as thresholds:
            result = await review_message_for_spam(
                message,
                bot,
                conversation_mode_active=True,
                reputation_repository=FakeReputationRepository(karma=0),
                review_repository=FakeReviewRepository(),
                vote_repository=vote_repo,
                classifier=classifier,
                now=NOW,
            )

        thresholds.assert_called()
        self.assertEqual(result.review.verdict, "allow")
        self.assertFalse(result.stopped_message_flow)
        self.assertEqual(bot.sent_messages, [])
        self.assertEqual(vote_repo.sessions, [])

    async def test_vote_session_uses_configured_vote_thresholds(self):
        message = make_message(text="airdrop https://example.com")
        vote_repo = FakeVoteRepository()
        thresholds = SpamVoteThresholds()

        with patch(
            "src.handlers.anti_spam.integration._spam_vote_thresholds",
            return_value=thresholds,
        ) as vote_thresholds:
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=FakeReputationRepository(karma=0),
                review_repository=FakeReviewRepository(),
                vote_repository=vote_repo,
                classifier=AsyncMock(return_value=classifier_result(0.5)),
                now=NOW,
            )

        vote_thresholds.assert_called_once()
        self.assertEqual(result.review.verdict, "needs_vote")
        self.assertEqual(vote_repo.sessions[0].thresholds, thresholds)

    async def test_manual_report_starts_vote_without_reporter_vote_or_probability(self):
        target = make_message(text="normal user message")
        report_message = make_message(
            text="/report",
            message_id=90,
            author_id=7,
            reply_to_message=target,
        )
        report_message.from_user = SimpleNamespace(
            id=7,
            full_name="Reporter User",
            username="reporter",
            is_bot=False,
        )
        vote_repo = FakeVoteRepository()
        bot = FakeBot()

        result = await start_manual_report_vote_session(
            report_message,
            bot,
            vote_repository=vote_repo,
            now=NOW,
        )

        self.assertEqual(len(vote_repo.sessions), 1)
        session = vote_repo.sessions[0]
        self.assertEqual(result.vote_session, session)
        self.assertEqual(session.author.telegram_user_id, AUTHOR_ID)
        self.assertEqual(session.votes.spam_count, 0)
        self.assertEqual(session.votes.not_spam_count, 0)
        self.assertEqual(session.votes.voters, ())
        self.assertEqual(bot.sent_messages[0][1]["reply_to_message_id"], MESSAGE_ID)
        warning = bot.sent_messages[0][1]["text"]
        self.assertIn("@reporter", warning)
        self.assertIn("@author", warning)
        self.assertNotIn("Вероятность", warning)
        self.assertIn("vote_started", [event.get("outcome") for event in result.events])

    async def test_manual_report_allows_bot_target(self):
        target = make_message(text="bot-authored spam", is_bot=True)
        report_message = make_message(
            text="/report",
            message_id=90,
            author_id=7,
            reply_to_message=target,
        )
        report_message.from_user = SimpleNamespace(
            id=7,
            full_name="Reporter User",
            username="reporter",
            is_bot=False,
        )
        vote_repo = FakeVoteRepository()

        result = await start_manual_report_vote_session(
            report_message,
            FakeBot(),
            vote_repository=vote_repo,
            now=NOW,
        )

        self.assertEqual(len(vote_repo.sessions), 1)
        self.assertEqual(result.vote_session.author.telegram_user_id, AUTHOR_ID)

    async def test_manual_report_from_group_anonymous_bot_names_group(self):
        target = make_message(text="normal user message")
        report_message = make_message(
            text="/report",
            message_id=90,
            author_id=GROUP_ANONYMOUS_BOT_USER_ID,
            reply_to_message=target,
        )
        report_message.from_user = SimpleNamespace(
            id=GROUP_ANONYMOUS_BOT_USER_ID,
            full_name="GroupAnonymousBot",
            username="GroupAnonymousBot",
            is_bot=True,
        )
        report_message.sender_chat = SimpleNamespace(id=CHAT_ID, title="Group")
        vote_repo = FakeVoteRepository()
        bot = FakeBot()

        result = await start_manual_report_vote_session(
            report_message,
            bot,
            vote_repository=vote_repo,
            now=NOW,
        )

        self.assertEqual(len(vote_repo.sessions), 1)
        warning = bot.sent_messages[0][1]["text"]
        self.assertIn("Группа Group пожаловалась", warning)
        self.assertNotIn("GroupAnonymousBot", warning)
        self.assertEqual(result.vote_session, vote_repo.sessions[0])

    async def test_manual_report_rejects_missing_reply_before_vote(self):
        report_message = make_message(text="/report", message_id=90, author_id=7)
        vote_repo = FakeVoteRepository()
        bot = FakeBot()

        result = await start_manual_report_vote_session(
            report_message,
            bot,
            vote_repository=vote_repo,
            now=NOW,
        )

        self.assertIsNone(result.vote_session)
        self.assertEqual(result.events, ())
        self.assertEqual(vote_repo.sessions, [])
        self.assertEqual(bot.sent_messages, [])

    async def test_manual_report_rejects_invalid_reporter_before_vote(self):
        target = make_message(text="normal user message")
        cases = [
            SimpleNamespace(id=7, full_name="Reporter", username="reporter", is_bot=True),
            None,
            SimpleNamespace(id=0, full_name="Reporter", username="reporter", is_bot=False),
        ]

        for reporter in cases:
            with self.subTest(reporter=reporter):
                report_message = make_message(
                    text="/report",
                    message_id=90,
                    author_id=7,
                    reply_to_message=target,
                )
                report_message.from_user = reporter
                vote_repo = FakeVoteRepository()
                bot = FakeBot()

                result = await start_manual_report_vote_session(
                    report_message,
                    bot,
                    vote_repository=vote_repo,
                    now=NOW,
                )

                self.assertIsNone(result.vote_session)
                self.assertEqual(vote_repo.sessions, [])
                self.assertEqual(bot.sent_messages, [])

    async def test_manual_report_rejects_invalid_target_before_vote(self):
        cases = [
            make_message(
                text="channel message",
                sender_chat=SimpleNamespace(id=CHAT_ID, title="Group"),
            ),
            make_message(text="missing author"),
            make_message(text="invalid author", author_id=0),
        ]
        cases[1].from_user = None

        for target in cases:
            with self.subTest(target=target):
                report_message = make_message(
                    text="/report",
                    message_id=90,
                    author_id=7,
                    reply_to_message=target,
                )
                vote_repo = FakeVoteRepository()
                bot = FakeBot()

                result = await start_manual_report_vote_session(
                    report_message,
                    bot,
                    vote_repository=vote_repo,
                    now=NOW,
                )

                self.assertIsNone(result.vote_session)
                self.assertEqual(vote_repo.sessions, [])
                self.assertEqual(bot.sent_messages, [])

    async def test_manual_report_rejects_admin_or_unchecked_target_before_vote(self):
        target = make_message(text="normal user message")
        cases = [
            FakeBot(member_status="administrator"),
            FakeBot(get_chat_member_error=RuntimeError("telegram unavailable")),
        ]

        for bot in cases:
            with self.subTest(bot=bot):
                report_message = make_message(
                    text="/report",
                    message_id=90,
                    author_id=7,
                    reply_to_message=target,
                )
                vote_repo = FakeVoteRepository()

                result = await start_manual_report_vote_session(
                    report_message,
                    bot,
                    vote_repository=vote_repo,
                    now=NOW,
                )

                self.assertIsNone(result.vote_session)
                self.assertEqual(vote_repo.sessions, [])
                self.assertEqual(bot.sent_messages, [])

    async def test_existing_vote_session_does_not_send_duplicate_voting_message(self):
        message = make_message(text="airdrop https://example.com")
        bot = FakeBot()
        vote_repo = FakeVoteRepository()

        first = await review_message_for_spam(
            message,
            bot,
            conversation_mode_active=True,
            reputation_repository=FakeReputationRepository(karma=0),
            review_repository=FakeReviewRepository(),
            vote_repository=vote_repo,
            classifier=AsyncMock(return_value=classifier_result(0.5)),
            now=NOW,
        )
        second = await review_message_for_spam(
            message,
            bot,
            conversation_mode_active=True,
            reputation_repository=FakeReputationRepository(karma=0),
            review_repository=FakeReviewRepository(),
            vote_repository=vote_repo,
            classifier=AsyncMock(return_value=classifier_result(0.5)),
            now=NOW,
        )

        self.assertEqual(len(bot.sent_messages), 1)
        self.assertEqual(len(vote_repo.sessions), 1)
        self.assertTrue(first.stopped_message_flow)
        self.assertTrue(second.stopped_message_flow)
        self.assertEqual(second.review.verdict, "needs_vote")
        self.assertEqual(
            second.review.target_message.voting_message_id,
            first.review.target_message.voting_message_id,
        )
        self.assertIn("vote_already_started", [event.get("outcome") for event in second.events])

    async def test_vote_warning_send_failure_saves_failed_review_and_audit(self):
        message = make_message(text="airdrop https://example.com")
        review_repo = FakeReviewRepository()
        vote_repo = FakeVoteRepository()
        events = []

        result = await review_message_for_spam(
            message,
            FakeBot(send_error=RuntimeError("telegram unavailable")),
            conversation_mode_active=True,
            reputation_repository=FakeReputationRepository(karma=0),
            review_repository=review_repo,
            vote_repository=vote_repo,
            classifier=AsyncMock(return_value=classifier_result(0.5)),
            now=NOW,
            audit_sink=events.append,
        )

        self.assertEqual(result.review.verdict, "needs_vote")
        self.assertEqual(result.review.action_status, "failed_provider_error")
        self.assertTrue(result.stopped_message_flow)
        self.assertEqual(review_repo.reviews, [result.review])
        self.assertEqual(vote_repo.sessions, [])
        self.assertIn("spam_review_completed", [event.get("event_type") for event in events])
        self.assertIn("spam_action_attempted", [event.get("event_type") for event in events])
        self.assertIn("failed_provider_error", [event.get("status") for event in events])

    async def test_admins_are_exempt_from_classifier(self):
        classifier = AsyncMock(return_value=classifier_result(0.9))

        result = await review_message_for_spam(
            make_message(text="spam text"),
            FakeBot(),
            conversation_mode_active=True,
            reputation_repository=FakeReputationRepository(karma=0),
            review_repository=FakeReviewRepository(),
            classifier=classifier,
            is_admin=True,
            now=NOW,
        )

        classifier.assert_not_awaited()
        self.assertEqual(result.review.verdict, "skipped")
        self.assertEqual(result.review.eligibility.karma_gate, "admin_exempt")

    async def test_bot_authors_are_classified_like_user_authors(self):
        classifier = AsyncMock(return_value=classifier_result(0.1))

        result = await review_message_for_spam(
            make_message(text="spam text", is_bot=True),
            FakeBot(),
            conversation_mode_active=True,
            reputation_repository=FakeReputationRepository(karma=0),
            review_repository=FakeReviewRepository(),
            classifier=classifier,
            now=NOW,
        )

        classifier.assert_awaited_once()
        self.assertEqual(result.review.verdict, "allow")
        self.assertEqual(result.review.eligibility.karma_gate, "karma_non_positive")
        self.assertTrue(result.review.eligibility.is_bot)

    async def test_positive_karma_ru_private_message_job_scam_is_classified(self):
        message = make_message(text="подработка 2700 в день, пишите в лс")
        classifier = AsyncMock(return_value=classifier_result(0.45))

        result = await review_message_for_spam(
            message,
            FakeBot(),
            conversation_mode_active=True,
            reputation_repository=FakeReputationRepository(karma=5),
            review_repository=FakeReviewRepository(),
            vote_repository=FakeVoteRepository(),
            classifier=classifier,
            now=NOW,
        )

        classifier.assert_awaited_once()
        self.assertEqual(result.review.eligibility.karma_gate, "positive_karma_high_risk")
        self.assertEqual(
            result.review.eligibility.high_risk_signals,
            ("contains_scam_keyword",),
        )
        self.assertEqual(result.events[0]["eligibility_karma_gate"], "positive_karma_high_risk")
        self.assertEqual(result.events[0]["high_risk_signals"], ("contains_scam_keyword",))

    async def test_positive_karma_mostly_non_cyrillic_latin_uses_local_spam_result(self):
        message = make_message(text="你好世界!!!")
        classifier = AsyncMock(return_value=classifier_result(0.1))

        result = await review_message_for_spam(
            message,
            FakeBot(),
            conversation_mode_active=True,
            reputation_repository=FakeReputationRepository(karma=5),
            review_repository=FakeReviewRepository(),
            vote_repository=FakeVoteRepository(),
            classifier=classifier,
            now=NOW,
        )

        classifier.assert_not_awaited()
        self.assertEqual(result.review.eligibility.karma_gate, "positive_karma_high_risk")
        self.assertEqual(
            result.review.eligibility.high_risk_signals,
            ("mostly_non_cyrillic_latin",),
        )
        self.assertEqual(result.review.spam_probability, 0.95)
        self.assertEqual(result.review.verdict, "needs_vote")
        self.assertEqual(result.review.recommended_action, "warn_and_vote")
        self.assertEqual(
            result.events[0]["high_risk_signals"],
            ("mostly_non_cyrillic_latin",),
        )
        self.assertEqual(result.events[0]["spam_probability"], 0.95)

    async def test_non_positive_karma_mostly_non_cyrillic_latin_uses_local_auto_ban(self):
        message = make_message(text="你好世界!!!")
        classifier = AsyncMock(return_value=classifier_result(0.1))

        with (
            patch(
                "src.handlers.anti_spam.integration.delete_message",
                AsyncMock(return_value=TelegramModerationResult(status="ok")),
            ) as delete_message,
            patch(
                "src.handlers.anti_spam.integration.permanently_ban_chat_member",
                AsyncMock(return_value=TelegramModerationResult(status="ok")),
            ) as ban_member,
            patch(
                "src.handlers.anti_spam.integration.send_text_in_chunks",
                AsyncMock(),
            ),
        ):
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=FakeReputationRepository(karma=0),
                review_repository=FakeReviewRepository(),
                classifier=classifier,
                now=NOW,
            )

        classifier.assert_not_awaited()
        delete_message.assert_awaited_once()
        ban_member.assert_awaited_once()
        self.assertEqual(result.review.eligibility.karma_gate, "karma_non_positive")
        self.assertEqual(
            result.review.eligibility.high_risk_signals,
            ("mostly_non_cyrillic_latin",),
        )
        self.assertEqual(result.review.spam_probability, 0.95)
        self.assertEqual(result.review.verdict, "spam")
        self.assertEqual(result.review.recommended_action, "delete_and_ban")
        self.assertEqual(result.review.action_status, "succeeded")
        self.assertTrue(result.stopped_message_flow)

    async def test_sender_chat_skip_event_exposes_gate_and_sender_chat(self):
        message = make_message(
            text="подработка 2700 в день, пишите в лс",
            is_bot=True,
            sender_chat=SimpleNamespace(id=CHAT_ID, title="Group"),
        )
        classifier = AsyncMock(return_value=classifier_result(0.9))

        result = await review_message_for_spam(
            message,
            FakeBot(),
            conversation_mode_active=True,
            reputation_repository=FakeReputationRepository(karma=0),
            review_repository=FakeReviewRepository(),
            classifier=classifier,
            now=NOW,
        )

        classifier.assert_not_awaited()
        self.assertEqual(result.review.verdict, "skipped")
        self.assertEqual(result.review.eligibility.karma_gate, "non_user_author_exempt")
        self.assertEqual(result.events[0]["eligibility_karma_gate"], "non_user_author_exempt")
        self.assertEqual(result.events[0]["author_sender_chat_id"], CHAT_ID)
        self.assertEqual(result.events[0]["high_risk_signals"], ("contains_scam_keyword",))

    async def test_positive_karma_repeated_text_uses_timestamped_recent_observations(self):
        history = [
            {
                "role": "user",
                "author_id": AUTHOR_ID,
                "raw_text": "same text",
                "observed_at": (NOW - timedelta(minutes=5)).isoformat(),
                "message_id": 10,
            }
        ]
        observations = recent_observations_from_history(history, now=NOW)
        classifier = AsyncMock(return_value=classifier_result(0.1))

        result = await review_message_for_spam(
            make_message(text="same text"),
            FakeBot(),
            conversation_mode_active=True,
            recent_messages=observations,
            reputation_repository=FakeReputationRepository(karma=1),
            review_repository=FakeReviewRepository(),
            classifier=classifier,
            now=NOW,
        )

        classifier.assert_awaited_once()
        self.assertEqual(result.review.verdict, "allow")
        self.assertIn(
            "repeated_same_text_by_author_within_10_min",
            result.review.eligibility.high_risk_signals,
        )

    async def test_classifier_failure_has_no_public_warning_vote_or_ban(self):
        message = make_message(text="spam")
        bot = FakeBot()
        review_repo = FakeReviewRepository()
        vote_repo = FakeVoteRepository()
        repo = FakeReputationRepository(karma=0)
        classifier = AsyncMock(
            return_value=SimpleNamespace(
                classifier_provider="openai",
                model="spam-model",
                fallback_to_primary_model=False,
                error_code="E502_LLM_PROVIDER_ERROR",
                succeeded=False,
                output=None,
            )
        )

        result = await review_message_for_spam(
            message,
            bot,
            conversation_mode_active=True,
            reputation_repository=repo,
            review_repository=review_repo,
            vote_repository=vote_repo,
            classifier=classifier,
            now=NOW,
        )

        self.assertEqual(result.review.verdict, "classifier_failed")
        self.assertEqual(bot.sent_messages, [])
        self.assertEqual(vote_repo.sessions, [])
        self.assertNotIn(
            "profanity_penalty_applied",
            [event.event_type for event in repo.saved_events],
        )

    async def test_actionable_profanity_mutes_warns_and_decrements_karma_without_deleting(self):
        message = make_message(text="б л я т ь")
        repo = FakeReputationRepository(karma=0)
        events = []

        with (
            patch(
                "src.handlers.anti_spam.integration.mute_chat_member_until",
                AsyncMock(return_value=TelegramModerationResult(status="ok")),
            ) as mute_member,
            patch(
                "src.handlers.anti_spam.integration.delete_message",
                AsyncMock(),
            ) as delete_message,
        ):
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=repo,
                review_repository=FakeReviewRepository(),
                vote_repository=FakeVoteRepository(),
                classifier=AsyncMock(return_value=classifier_result(0.1)),
                moderation_rules_message_url="https://t.me/group/123",
                now=NOW,
                audit_sink=events.append,
            )

        mute_member.assert_awaited_once()
        mute_until = mute_member.await_args.args[3]
        self.assertEqual(mute_until, NOW + timedelta(hours=24))
        delete_message.assert_not_awaited()
        self.assertEqual(result.review.verdict, "allow")
        self.assertEqual(
            result.review.profanity_recommended_action,
            "mute_warn_and_decrement_karma",
        )
        self.assertIsNotNone(result.review.profanity)
        self.assertTrue(result.review.profanity.obfuscated)
        self.assertEqual(result.review.profanity_action_status, "succeeded")
        self.assertEqual(repo.reputations[AUTHOR_ID].karma, -1)
        self.assertEqual(
            repo.seen_in_profanity,
            [
                {
                    "telegram_chat_id": CHAT_ID,
                    "telegram_user_id": AUTHOR_ID,
                    "observed_at": NOW,
                }
            ],
        )
        self.assertEqual(repo.saved_events[0].event_type, "profanity_penalty_applied")
        result_event_types = [event.get("event_type") for event in result.events]
        self.assertEqual(result_event_types.count("profanity_penalty_applied"), 1)
        audit_event_types = [event.get("event_type") for event in events]
        self.assertEqual(audit_event_types.count("profanity_penalty_applied"), 1)
        warning_texts = [
            event["visible_reply"]
            for event in events
            if event.get("action") == "send_profanity_warning"
        ]
        self.assertEqual(len(warning_texts), 1)
        self.assertIn("Правила группы: https://t.me/group/123", warning_texts[0])
        self.assertNotIn(message.text, warning_texts[0])

    async def test_censure_off_retains_profanity_assessment_without_action(self):
        message = make_message(text="б л я т ь")
        repo = FakeReputationRepository(karma=0)
        events = []

        with (
            patch(
                "src.handlers.anti_spam.integration.mute_chat_member_until",
                AsyncMock(),
            ) as mute_member,
            patch(
                "src.handlers.anti_spam.integration.delete_message",
                AsyncMock(),
            ) as delete_message,
        ):
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=repo,
                review_repository=FakeReviewRepository(),
                vote_repository=FakeVoteRepository(),
                classifier=AsyncMock(return_value=classifier_result(0.1)),
                moderation_censure_enabled=False,
                moderation_rules_message_url="https://t.me/group/123",
                now=NOW,
                audit_sink=events.append,
            )

        mute_member.assert_not_awaited()
        delete_message.assert_not_awaited()
        self.assertEqual(result.review.verdict, "allow")
        self.assertIsNotNone(result.review.profanity)
        self.assertTrue(result.review.profanity.present)
        self.assertIsNone(result.review.profanity_recommended_action)
        self.assertIsNone(result.review.profanity_action_status)
        self.assertEqual(repo.saved_events, [])
        self.assertEqual(repo.seen_in_profanity, [])
        self.assertFalse(
            any(event.get("action") == "send_profanity_warning" for event in events)
        )

    async def test_profanity_missing_mute_permission_still_decrements_karma_without_vote_or_ban(self):
        message = make_message(text="пиздец")
        repo = FakeReputationRepository(karma=0)

        with (
            patch(
                "src.handlers.anti_spam.integration.mute_chat_member_until",
                AsyncMock(
                    return_value=TelegramModerationResult(
                        status="failed_missing_permissions"
                    )
                ),
            ),
            patch(
                "src.handlers.anti_spam.integration.permanently_ban_chat_member",
                AsyncMock(),
            ) as ban_member,
        ):
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=repo,
                review_repository=FakeReviewRepository(),
                vote_repository=FakeVoteRepository(),
                classifier=AsyncMock(return_value=classifier_result(0.1)),
                now=NOW,
            )

        ban_member.assert_not_awaited()
        self.assertEqual(result.review.verdict, "allow")
        self.assertEqual(
            result.review.profanity_action_status,
            "failed_missing_permissions",
        )
        self.assertEqual(repo.reputations[AUTHOR_ID].karma, -1)
        self.assertEqual(len(repo.seen_in_profanity), 1)

    async def test_classifier_profanity_diagnostic_does_not_authorize_action(self):
        message = make_message(text="ordinary message")
        repo = FakeReputationRepository(karma=0)
        classifier_profanity = SimpleNamespace(
            present=True,
            obfuscated=True,
            severity="abusive",
            confidence=0.99,
        )

        with patch(
            "src.handlers.anti_spam.integration.mute_chat_member_until",
            AsyncMock(),
        ) as mute_member:
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=repo,
                review_repository=FakeReviewRepository(),
                vote_repository=FakeVoteRepository(),
                classifier=AsyncMock(
                    return_value=classifier_result(
                        0.1,
                        profanity=classifier_profanity,
                    )
                ),
                now=NOW,
            )

        mute_member.assert_not_awaited()
        self.assertIsNone(result.review.profanity)
        self.assertEqual(repo.saved_events, [])
        self.assertEqual(repo.seen_in_profanity, [])

    async def test_deterministic_profanity_runs_when_classifier_is_skipped(self):
        message = make_message(text="нахуй")
        repo = FakeReputationRepository(karma=5)
        classifier = AsyncMock(return_value=classifier_result(0.1))

        with patch(
            "src.handlers.anti_spam.integration.mute_chat_member_until",
            AsyncMock(return_value=TelegramModerationResult(status="ok")),
        ) as mute_member:
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=repo,
                review_repository=FakeReviewRepository(),
                vote_repository=FakeVoteRepository(),
                classifier=classifier,
                now=NOW,
            )

        classifier.assert_not_awaited()
        mute_member.assert_awaited_once()
        self.assertEqual(result.review.verdict, "skipped")
        self.assertIsNotNone(result.review.profanity)
        self.assertEqual(repo.reputations[AUTHOR_ID].karma, 4)
        self.assertEqual(len(repo.seen_in_profanity), 1)

    async def test_deterministic_profanity_runs_when_classifier_fails(self):
        message = make_message(text="заебал")
        repo = FakeReputationRepository(karma=0)
        classifier = AsyncMock(
            return_value=SimpleNamespace(
                classifier_provider="openai",
                model="spam-model",
                fallback_to_primary_model=False,
                error_code="E502_LLM_PROVIDER_ERROR",
                succeeded=False,
                output=None,
            )
        )

        with patch(
            "src.handlers.anti_spam.integration.mute_chat_member_until",
            AsyncMock(return_value=TelegramModerationResult(status="ok")),
        ) as mute_member:
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=repo,
                review_repository=FakeReviewRepository(),
                vote_repository=FakeVoteRepository(),
                classifier=classifier,
                now=NOW,
            )

        classifier.assert_awaited_once()
        mute_member.assert_awaited_once()
        self.assertEqual(result.review.verdict, "classifier_failed")
        self.assertIsNotNone(result.review.profanity)
        self.assertEqual(repo.reputations[AUTHOR_ID].karma, -1)
        self.assertEqual(len(repo.seen_in_profanity), 1)

    async def test_deterministic_policy_result_does_not_produce_profanity_action(self):
        message = make_message(text="你好世界!!!")
        repo = FakeReputationRepository(karma=5)

        result = await review_message_for_spam(
            message,
            FakeBot(),
            conversation_mode_active=True,
            reputation_repository=repo,
            review_repository=FakeReviewRepository(),
            vote_repository=FakeVoteRepository(),
            classifier=AsyncMock(return_value=classifier_result(0.1)),
            now=NOW,
        )

        self.assertIsNone(result.review.profanity)
        self.assertIsNone(result.review.profanity_recommended_action)
        self.assertEqual(repo.saved_events, [])

    async def test_auto_ban_success_warning_is_sent_after_actions(self):
        message = make_message(text="airdrop https://spam.example")
        order = []
        sent_warnings = []

        async def send_warning(*args, **kwargs):
            order.append("warning")
            sent_warnings.append((args, kwargs))

        async def delete_ok(*args, **kwargs):
            order.append("delete")
            return TelegramModerationResult(status="ok")

        async def ban_ok(*args, **kwargs):
            order.append("ban")
            return TelegramModerationResult(status="ok")

        with (
            patch(
                "src.handlers.anti_spam.integration.send_text_in_chunks",
                AsyncMock(side_effect=send_warning),
            ),
            patch(
                "src.handlers.anti_spam.integration.delete_message",
                AsyncMock(side_effect=delete_ok),
            ),
            patch(
                "src.handlers.anti_spam.integration.permanently_ban_chat_member",
                AsyncMock(side_effect=ban_ok),
            ),
        ):
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=FakeReputationRepository(karma=0),
                review_repository=FakeReviewRepository(),
                classifier=AsyncMock(return_value=classifier_result(0.95)),
                now=NOW,
            )

        self.assertEqual(order, ["delete", "ban", "warning"])
        self.assertEqual(sent_warnings[0][1], {})
        self.assertIn("@author (Author)", sent_warnings[0][0][2])
        self.assertIn("забанен за спам", sent_warnings[0][0][2])
        self.assertEqual(result.review.action_status, "succeeded")
        self.assertIsNone(result.review.classifier_failure_error_code)

    async def test_auto_ban_missing_permissions_do_not_use_classifier_failure_code(self):
        message = make_message(text="airdrop https://spam.example")
        sent_texts = []

        async def send_warning(_bot, _chat_id, text, **_kwargs):
            sent_texts.append(text)

        with (
            patch(
                "src.handlers.anti_spam.integration.send_text_in_chunks",
                AsyncMock(side_effect=send_warning),
            ),
            patch(
                "src.handlers.anti_spam.integration.delete_message",
                AsyncMock(return_value=TelegramModerationResult(status="failed_missing_permissions")),
            ),
            patch(
                "src.handlers.anti_spam.integration.permanently_ban_chat_member",
                AsyncMock(return_value=TelegramModerationResult(status="ok")),
            ),
        ):
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=FakeReputationRepository(karma=0),
                review_repository=FakeReviewRepository(),
                classifier=AsyncMock(return_value=classifier_result(0.95)),
                now=NOW,
            )

        self.assertEqual(result.review.recommended_action, "warn_missing_permissions")
        self.assertEqual(result.review.action_status, "failed_missing_permissions")
        self.assertIsNone(result.review.classifier_failure_error_code)
        self.assertEqual(len(sent_texts), 1)
        self.assertIn("недостаточно прав", sent_texts[0])

    async def test_auto_ban_report_off_still_bans_without_public_warning(self):
        message = make_message(text="airdrop https://spam.example")
        events = []

        with (
            patch(
                "src.handlers.anti_spam.integration.send_text_in_chunks",
                AsyncMock(),
            ) as send_warning,
            patch(
                "src.handlers.anti_spam.integration.delete_message",
                AsyncMock(return_value=TelegramModerationResult(status="ok")),
            ) as delete_message,
            patch(
                "src.handlers.anti_spam.integration.permanently_ban_chat_member",
                AsyncMock(return_value=TelegramModerationResult(status="ok")),
            ) as ban_member,
        ):
            result = await review_message_for_spam(
                message,
                FakeBot(),
                conversation_mode_active=True,
                reputation_repository=FakeReputationRepository(karma=0),
                review_repository=FakeReviewRepository(),
                classifier=AsyncMock(return_value=classifier_result(0.95)),
                auto_ban_report_enabled=False,
                now=NOW,
                audit_sink=events.append,
            )

        delete_message.assert_awaited_once()
        ban_member.assert_awaited_once()
        send_warning.assert_not_awaited()
        self.assertEqual(result.review.action_status, "succeeded")
        self.assertTrue(result.stopped_message_flow)
        self.assertEqual(
            [event["event_type"] for event in events],
            [
                "spam_action_attempted",
                "spam_action_attempted",
                "spam_review_completed",
            ],
        )
        self.assertEqual(
            [
                event["action"]
                for event in events
                if event["event_type"] == "spam_action_attempted"
            ],
            ["delete_reviewed_message", "ban_author"],
        )
        self.assertNotIn("send_warning", [event.get("action") for event in events])


if __name__ == "__main__":
    unittest.main()
