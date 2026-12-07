import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.database import database
from src.handlers import debate
from src.slices.debate_summary.repository import DebateRepository
from src.slices.participant_reputation.infrastructure.group_member_state_repository import GroupMemberStateRepository


CHAT_ID = -1000001234


def group_message(user_id=10):
    return SimpleNamespace(
        message_id=100,
        chat=SimpleNamespace(id=CHAT_ID, type="supergroup"),
        from_user=SimpleNamespace(id=user_id, is_bot=False),
        sender_chat=None,
        answer=AsyncMock(),
    )


def button_press(message, action, user_id):
    return SimpleNamespace(
        id="query", data=f"debate:{action}:{CHAT_ID}:1", message=message,
        from_user=SimpleNamespace(id=user_id, is_bot=False), answer=AsyncMock(),
    )


class DebateFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = str(Path(folder.name) / "test.sqlite")
        with patch.object(database, "DATABASE_PATH", path):
            await database.initialize_db()
        self.debate_db = DebateRepository(path)
        self.members = GroupMemberStateRepository(path)
        self.stub("DebateRepository", lambda: self.debate_db)
        self.stub("_enabled", AsyncMock(return_value=True))
        self.admin = self.stub("is_user_admin", AsyncMock(return_value=True))
        self.history = self.stub("recent_debate_messages", AsyncMock(return_value=[
            {"author_id": 20, "message_id": 90, "name": "Аня", "text": "Первое"},
            {"author_id": 20, "message_id": 91, "name": "Аня", "text": "Второе"},
            {"author_id": 21, "message_id": 92, "name": "Борис", "text": "Только одно"},
            {"author_id": None, "message_id": 93, "name": "", "text": "Аня: чужая реплика"},
        ]))
        self.assess = self.stub("assess_debate", AsyncMock(return_value={20: (5, "Пример расчёта.", (90, 91))}))

    def stub(self, attribute, substitute):
        mock = patch.object(debate, attribute, substitute)
        self.addCleanup(mock.stop)
        return mock.start()

    async def member(self, user_id, *, karma=0, crumbs=0):
        state = await self.members.ensure_group_member_state(
            telegram_chat_id=CHAT_ID, telegram_user_id=user_id,
            observed_at=datetime.now(timezone.utc),
        )
        await self.members.save_group_member_state(replace(state, karma=karma, knowledge_crumbs=crumbs))

    async def test_three_posts_and_private_details_and_claim(self):
        await self.member(20, crumbs=8)
        message = group_message()
        await debate.cmd_debate_summary(message, None)
        notice, scores, awards = message.answer.await_args_list
        self.assertIn("50", notice.args[0])
        self.assertEqual(self.assess.await_args.args[1], {20: "Аня"})
        self.assertIn("Аня · 5", scores.args[0])
        self.assertNotIn("Пример расчёта", scores.args[0])
        self.assertIn("Аня · 5", awards.args[0])
        details = button_press(message, "details", 25)
        claim = button_press(message, "claim", 20)
        for post, query in ((scores, details), (awards, claim)):
            self.assertEqual(post.kwargs["reply_markup"].inline_keyboard[0][0].callback_data, query.data)

        await debate.debate_callback(details)
        private = message.answer.await_args
        self.assertIn("Пример расчёта", private.args[0])
        self.assertEqual(private.kwargs["ephemeral_message_parameters"].receiver_user_id, 25)
        self.assertEqual((await self.members.get_group_member_state(CHAT_ID, 20)).knowledge_crumbs, 8)

        await debate.debate_callback(claim)
        receipt = claim.answer.await_args
        self.assertTrue(receipt.kwargs["show_alert"])
        self.assertIn("стало 13", receipt.args[0])
        self.assertIn("Карма +1", receipt.args[0])
        self.assertIn("остаток крупиц: 3", receipt.args[0])
        await debate.debate_callback(claim)
        self.assertIn("уже забрал", claim.answer.await_args.args[0])
        state = await self.members.get_group_member_state(CHAT_ID, 20)
        self.assertEqual((state.karma, state.knowledge_crumbs), (1, 13))

    async def test_skipped_messages_do_not_earn_rewards_or_consume_an_empty_run(self):
        message = group_message()
        self.assess.return_value = {}
        await debate.cmd_debate_summary(message, None)
        self.assertIsNone(await self.debate_db.get_by_command(CHAT_ID, message.message_id))
        self.assess.return_value = {20: (5, "Проверила расчёт.", (91,))}
        await debate.cmd_debate_summary(message, None)
        run = await self.debate_db.get_by_command(CHAT_ID, message.message_id)
        self.assertEqual((run.participants[0].score, run.participants[0].award), (5, 0))

    async def test_denial_personal_only_and_no_score_fetch_for_negative_karma(self):
        self.admin.return_value = False
        message = group_message()
        await debate.cmd_debate_summary(message, None)
        private = message.answer.await_args
        self.assertIn("достигнет 10", private.args[0])
        self.assertEqual(private.kwargs["ephemeral_message_parameters"].receiver_user_id, 10)
        self.assess.assert_not_awaited()
        await self.member(10, karma=-1)
        self.admin.return_value = True
        query = button_press(message, "details", 10)
        with patch.object(self.debate_db, "get", AsyncMock()) as load_review:
            await debate.debate_callback(query)
            load_review.assert_not_awaited()
        self.assertIn("от нуля", query.answer.await_args.args[0])
        self.assertEqual(message.answer.await_count, 1)

    async def test_ephemeral_commands_use_unique_update_ids_and_captured_windows(self):
        message = group_message()
        message.message_id = 0
        message.ephemeral_message_id = 9
        for update_id in (301, 302, 302):
            await debate.cmd_debate_summary(
                message, None, event_update=SimpleNamespace(update_id=update_id),
                debate_window=self.history.return_value,
            )
        self.history.assert_not_awaited()
        self.assertEqual(self.assess.await_count, 2)
        self.assertEqual(message.answer.await_count, 6)
        first = await self.debate_db.get_by_command(CHAT_ID, -302)
        second = await self.debate_db.get_by_command(CHAT_ID, -303)
        self.assertEqual(first.participants[0].award, 5)
        self.assertEqual(second.participants[0].award, 0)

    async def test_incomplete_publishing_replays_only_missing_post(self):
        message = group_message()
        message.answer.side_effect = [None, None, OSError("temporary")]
        with self.assertRaises(OSError):
            await debate.cmd_debate_summary(message, None)
        message = group_message()
        message.message_id += 1
        await debate.cmd_debate_summary(message, None)
        message.answer.assert_awaited_once()
        self.assertIn("Крупицы", message.answer.await_args.args[0])
        self.assess.assert_awaited_once()
