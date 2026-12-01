"""Bounded window of incoming group messages, including non-scoring positions."""

import aiosqlite

from src.config import DATABASE_PATH


async def initialize_history(db: aiosqlite.Connection) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS DebateHistory (
            chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            author_id INTEGER, name TEXT NOT NULL, text TEXT NOT NULL,
            PRIMARY KEY (chat_id, message_id)
        )
    """)


async def record_message(chat_id: int, message_id: int, author_id: int | None, name: str, text: str) -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        inserted = await db.execute("""
            INSERT OR IGNORE INTO DebateHistory (chat_id, message_id, author_id, name, text)
            SELECT ?, ?, ?, ?, ? WHERE EXISTS (
                SELECT 1 FROM AllowedClientGroups a
                JOIN Groups g USING (telegram_chat_id)
                WHERE a.telegram_chat_id = ? AND g.is_conversation_active = 1
            )
        """, (chat_id, message_id, author_id, name, text, chat_id))
        if inserted.rowcount:
            # Include room for the command itself when it arrives at the middleware.
            await db.execute("""
                DELETE FROM DebateHistory WHERE chat_id = ? AND message_id < (
                    SELECT message_id FROM DebateHistory WHERE chat_id = ?
                    ORDER BY message_id DESC LIMIT 1 OFFSET 50
                )
            """, (chat_id, chat_id))
        await db.commit()


async def recent_debate_messages(chat_id: int, before_id: int) -> list[dict]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT message_id, author_id, name, text FROM DebateHistory
            WHERE chat_id = ? AND message_id < ?
            ORDER BY message_id DESC LIMIT 50
        """, (chat_id, before_id))
        return [dict(row) for row in reversed(await cursor.fetchall())]
