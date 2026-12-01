import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import aiosqlite

os.environ.setdefault("BOT_TOKEN", "test-bot-token")
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key")

from src.database import database
from src.slices.debate_summary.repository import DebateEntry, DebateRepository
from src.slices.participant_reputation.infrastructure.group_member_state_repository import (
    GroupMemberStateRepository,
)


CHAT = -10011
DAY = "2026-12-01"


def entry(user_id, score, *messages):
    return DebateEntry(user_id, str(user_id), score, "Причина", messages)


class DebateRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = str(Path(temp.name) / "debate.db")
        with patch.object(database, "DATABASE_PATH", self.path):
            await database.initialize_db()
        self.repo = DebateRepository(self.path)
        self.members = GroupMemberStateRepository(self.path)

    async def set_balance(self, user_id, karma, crumbs):
        await self.members.ensure_group_member_state(
            telegram_chat_id=CHAT, telegram_user_id=user_id,
            observed_at=datetime.now(timezone.utc),
        )
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """UPDATE GroupMembers SET karma=?, knowledge_crumbs=?
                   WHERE telegram_chat_id=? AND telegram_user_id=?""",
                (karma, crumbs, CHAT, user_id),
            )
            await db.commit()

    async def test_only_fresh_pairs_can_earn_and_old_awards_survive(self):
        first = await self.repo.save(CHAT, 3, 101, True, DAY, 2, [entry(101, 5, 1, 2)])
        entries = [entry(101, 7, 1, 2, 4), entry(102, 9, 5, 6), entry(103, -1, 7, 8)]
        second = await self.repo.save(CHAT, 9, 101, True, DAY, 8, entries)
        self.assertEqual([p.award for p in second.participants], [0, 9, 0])
        self.assertIsNone(await self.repo.claim(CHAT, second.id, 101))
        self.assertIsNone(await self.repo.claim(CHAT - 1, second.id, 102))
        await self.repo.mark_sent(CHAT, second.id, "scores")
        restarted = DebateRepository(self.path)
        restored = await restarted.get_by_command(CHAT, 9)
        self.assertEqual(restored.participants, second.participants)
        self.assertTrue(restored.scores_sent)
        self.assertFalse(restored.awards_sent)
        self.assertEqual(await restarted.get_unpublished(CHAT, 101), restored)
        self.assertIsNone(await restarted.get_unpublished(CHAT, 102))
        self.assertIsNone(await restarted.get_unpublished(CHAT - 1, 101))
        await restarted.mark_sent(CHAT, second.id, "awards")
        self.assertEqual((await restarted.get_unpublished(CHAT, 101)).id, first.id)
        self.assertEqual((await restarted.claim(CHAT, first.id, 101)).amount, 5)
        self.assertEqual((await restarted.claim(CHAT, second.id, 102)).amount, 9)

    async def test_duplicate_clicks_atomically_cross_one_boundary(self):
        await self.set_balance(42, 13, 28)
        run = await self.repo.save(CHAT, 10, 99, True, DAY, 9, [entry(42, 5, 7, 9)])
        attempts = await asyncio.gather(*(self.repo.claim(CHAT, run.id, 42) for _ in range(4)))
        self.assertEqual(sum(c.amount for c in attempts), 5)
        self.assertEqual(sum(c.karma_gain for c in attempts), 1)
        self.assertEqual({c.total_crumbs for c in attempts}, {33})
        self.assertEqual(sum(c.already_claimed for c in attempts), 3)
        state = await self.members.get_group_member_state(CHAT, 42)
        self.assertEqual((state.knowledge_crumbs, state.karma), (33, 14))
        self.assertIsNone(await self.repo.claim(CHAT, run.id, 99))

    async def test_daily_limit_rechecked_during_save_and_replay_is_stable(self):
        self.assertEqual(await self.repo.access(CHAT, 1, False, DAY), "low_karma")
        await self.set_balance(1, 10, 0)
        entries = [entry(4, 3, 1, 2)]
        async def run(command):
            return await self.repo.save(CHAT, command, 1, False, DAY, 2, entries)
        runs = await asyncio.gather(run(3), run(4))
        winner = next(r for r in runs if r)
        self.assertEqual(runs.count(None), 1)
        self.assertEqual(await self.repo.access(CHAT, 1, False, DAY), "daily_limit")
        self.assertEqual(await self.repo.access(CHAT, 1, True, DAY), "ok")
        self.assertEqual(await self.repo.access(CHAT, 1, False, "2026-12-02"), "ok")
        self.assertEqual(await run(3 if runs[0] else 4), winner)
