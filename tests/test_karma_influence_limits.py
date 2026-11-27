import asyncio
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src.database import database
from src.handlers.anti_spam.integration import process_reputation_signal, process_manual_karma_adjustment_signal
from src.slices.participant_reputation.application.reputation_service import ReputationEvent, ReputationInfluenceRejected
from src.slices.participant_reputation.infrastructure.group_member_state_repository import GroupMemberStateRepository

NOW = datetime(2026, 11, 26, 10, tzinfo=timezone.utc)
CHAT = -100123


class KarmaInfluenceLimitsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = str(Path(self.directory.name) / 'state.sqlite3')
        with patch.object(database, 'DATABASE_PATH', self.path):
            await database.initialize_db()
        self.repo = GroupMemberStateRepository(self.path, telegram_chat_id=CHAT)
        self.actor = await self.repo.ensure_group_member_state(telegram_chat_id=CHAT, telegram_user_id=1, observed_at=NOW)
        self.target = await self.repo.ensure_group_member_state(telegram_chat_id=CHAT, telegram_user_id=2, observed_at=NOW)

    def event(self, index, *, when=NOW, kind='reply_thanks_processed', target=2):
        return ReputationEvent(id=f'e{index}', event_key=f'event:{index}', event_type=kind, created_at=when,
                               telegram_chat_id=CHAT, source_message_id=index, actor_user_id=1,
                               target_user_id=target, normalized_text='спасибо', karma_delta=1, outcome='karma_incremented')

    async def save(self, event, *, admin=False):
        return await self.repo.record_reputation_event_and_increment(event, self.target, actor_is_admin=admin)

    async def test_thresholds_and_exact_rolling_boundary(self):
        for karma, minutes in ((0, 30), (10, 30), (11, 5), (30, 5)):
            with self.subTest(karma=karma):
                await self.repo.save_group_member_state(replace(self.actor, karma=karma))
                start = NOW + timedelta(days=karma+1)
                await self.save(self.event(karma*10+1, when=start))
                await self.save(self.event(karma*10+2, when=start, kind='reaction_thumbs_down_processed'))
                with self.assertRaises(ReputationInfluenceRejected):
                    await self.save(self.event(karma*10+3, when=start+timedelta(minutes=minutes, microseconds=-1000)))
                inserted, _ = await self.save(self.event(karma*10+3, when=start+timedelta(minutes=minutes)))
                self.assertTrue(inserted)

    async def test_concurrent_mixed_signals_persist_combined_quota(self):
        results = await asyncio.gather(*(self.save(self.event(i, kind=('reply_thanks_processed' if i%2 else 'reaction_thumbs_up_processed'))) for i in range(1, 7)), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, tuple) and r[0] for r in results), 2)
        self.assertEqual(sum(isinstance(r, ReputationInfluenceRejected) for r in results), 4)
        self.repo = GroupMemberStateRepository(self.path, telegram_chat_id=CHAT)
        with self.assertRaises(ReputationInfluenceRejected):
            await self.save(self.event(9, target=3))
        self.assertEqual((await self.repo.get_participant_reputation(2)).karma, 2)

    async def test_self_and_negative_admin_exception_and_unlimited(self):
        for admin in (False, True):
            with self.assertRaises(ReputationInfluenceRejected):
                await self.save(self.event(1, target=1), admin=admin)
        await self.repo.save_group_member_state(replace(self.actor, karma=-1))
        with self.assertRaises(ReputationInfluenceRejected):
            await self.save(self.event(2))
        for i in range(3, 7):
            self.assertTrue((await self.save(self.event(i), admin=True))[0])
        await self.repo.save_group_member_state(replace(self.actor, karma=31))
        for i in range(7, 11):
            self.assertTrue((await self.save(self.event(i)))[0])

    async def test_duplicate_does_not_consume_slot_and_system_penalties_exempt(self):
        self.assertTrue((await self.save(self.event(1)))[0])
        self.assertFalse((await self.save(self.event(1)))[0])
        self.assertTrue((await self.save(self.event(2)))[0])
        with self.assertRaises(ReputationInfluenceRejected):
            await self.save(self.event(3))
        self.assertTrue((await self.save(self.event(4, target=1, kind='profanity_penalty_applied')))[0])

    async def test_manual_admin_exempt_but_self_rejected_without_phantom_karma(self):
        await self.repo.save_group_member_state(replace(self.actor, karma=-1))
        for i in range(1, 5):
            result = await process_manual_karma_adjustment_signal(telegram_chat_id=CHAT, command_message_id=i,
                actor_user_id=1, target_user_id=2, replied_message_id=9, karma_delta=3, repository=self.repo, now=NOW)
            self.assertEqual(result.event.karma_delta, 3)
        result = await process_manual_karma_adjustment_signal(telegram_chat_id=CHAT, command_message_id=5,
            actor_user_id=1, target_user_id=1, replied_message_id=9, karma_delta=3, repository=self.repo, now=NOW)
        self.assertEqual(result.event.outcome, 'influence_rejected')
        self.assertEqual(result.event.karma_delta, 0)
        self.assertEqual(result.reputation.karma, -1)
        self.assertEqual((await self.repo.get_participant_reputation(2)).karma, 12)

    async def test_out_of_order_observation_cannot_bypass_quota(self):
        await self.save(self.event(1, when=NOW + timedelta(seconds=2)))
        await self.save(self.event(2, when=NOW + timedelta(seconds=1)))
        with self.assertRaises(ReputationInfluenceRejected):
            await self.save(self.event(3, when=NOW))
