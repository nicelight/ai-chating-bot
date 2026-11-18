import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from src.handlers.conversation.message_context import find_message_author_id
from src.services import history_snapshot


class HistorySnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def round_trip(self, entries):
        bot = SimpleNamespace(id=123)
        chat_id = -100123
        key = StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=chat_id)
        source = MemoryStorage()
        restored = MemoryStorage()
        await source.set_data(key, {"history": entries})
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(history_snapshot, "HISTORY_DIRECTORY", Path(directory)):
                await history_snapshot.dump_history_to_disk(bot, source, [chat_id])
                await history_snapshot.load_history_from_disk(bot, restored)
        return (await restored.get_data(key))["history"]

    async def test_restart_preserves_reaction_author_and_observation_metadata(self):
        entry = {
            "role": "user",
            "content": "User: hello",
            "message_id": 456,
            "author_id": 789,
            "raw_text": "hello",
            "observed_at": "2026-11-18T12:00:00+00:00",
        }
        restored = await self.round_trip([entry])
        self.assertEqual(restored, [entry])
        self.assertEqual(find_message_author_id(restored, [], 456), 789)

    async def test_legacy_role_content_snapshots_still_load(self):
        entries = [{"role": "user", "content": "Legacy message"}]
        self.assertEqual(await self.round_trip(entries), entries)

    async def test_invalid_optional_metadata_is_not_restored(self):
        entry = {
            "role": "user", "content": "Valid text",
            "message_id": True, "author_id": "789",
            "raw_text": ["invalid"], "observed_at": "not a timestamp",
            "unexpected": "ignored",
        }
        self.assertEqual(await self.round_trip([entry]), [
            {"role": "user", "content": "Valid text"},
        ])

    async def test_sender_chat_id_remains_signed_and_is_not_a_user_author(self):
        entry = {"role": "user", "content": "Channel: text", "message_id": 456, "author_id": -100456}
        restored = await self.round_trip([entry])
        self.assertEqual(restored, [entry])
        self.assertIsNone(find_message_author_id(restored, [], 456))

    def test_invalid_required_content_still_rejects_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.jsonl"
            path.write_text(json.dumps({"role": "user", "content": 42}), encoding="utf-8")
            with self.assertRaises(ValueError):
                history_snapshot._read_history_file(path)


if __name__ == "__main__":
    unittest.main()
