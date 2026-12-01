import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite

from src.database import database
from src.infrastructure.telegram.debate_history import DebateHistoryMiddleware
from src.slices.debate_summary import history


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_window_counts_media_and_commands_but_excludes_private_updates(self):
        chat_id = -10022
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "test.db")
            with patch.object(database, "DATABASE_PATH", path), patch.object(history, "DATABASE_PATH", path):
                await database.initialize_db()
                async with aiosqlite.connect(path) as db:
                    await db.execute("INSERT INTO Groups(telegram_chat_id,is_conversation_active) VALUES (?,1)", (chat_id,))
                    await db.execute("""INSERT INTO AllowedClientGroups(telegram_chat_id,added_at,added_by_user_id)
                                     VALUES (?,'today',22)""", (chat_id,))
                    await db.commit()
                middleware, next_handler = DebateHistoryMiddleware(), AsyncMock()
                event = SimpleNamespace(chat=SimpleNamespace(id=chat_id,type="group"), ephemeral_message_id=None,
                                        receiver_user=None, sender_chat=None, forward_origin=None,
                                        from_user=SimpleNamespace(id=22,full_name="Аня",is_bot=False))
                for message_id in range(1, 54):
                    event.message_id = message_id
                    event.text = None if message_id == 52 else "Текст"
                    await middleware(next_handler, event, {})
                event.message_id, event.ephemeral_message_id, event.text = 0, 3, "Личное"
                await middleware(next_handler, event, {})
                event.text = "/debate_summary@brigadir"
                data = {}
                await middleware(next_handler, event, data)
                window = data["debate_window"]
                self.assertEqual([row["message_id"] for row in window], list(range(4, 54)))
                self.assertEqual(window[-2]["text"], "")
                self.assertEqual(window[-1]["author_id"], 22)
                await history.record_message(-10023, 11, 22, "Аня", "Отключённая группа")
                self.assertEqual(await history.recent_debate_messages(-10023, 15), [])
