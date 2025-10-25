import aiosqlite
from src.config import DATABASE_PATH

async def initialize_db():
    """Initializes the database and creates tables if they don't exist."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        # Table for Groups
        await db.execute("""
            CREATE TABLE IF NOT EXISTS Groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_chat_id INTEGER UNIQUE NOT NULL
            );
        """)

        # Table for Users
        await db.execute("""
            CREATE TABLE IF NOT EXISTS Users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_user_id INTEGER UNIQUE NOT NULL,
                username TEXT
            );
        """)

        # Table for Group Members (linking Users and Groups)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS GroupMembers (
                user_id INTEGER NOT NULL,
                group_id INTEGER NOT NULL,
                karma INTEGER DEFAULT 0,
                FOREIGN KEY (user_id) REFERENCES Users (id),
                FOREIGN KEY (group_id) REFERENCES Groups (id),
                PRIMARY KEY (user_id, group_id)
            );
        """)

        # Table for AI Conversation Settings
        await db.execute("""
            CREATE TABLE IF NOT EXISTS AiConversationSettings (
                group_id INTEGER PRIMARY KEY,
                is_active BOOLEAN DEFAULT 0,
                role TEXT DEFAULT 'You are a helpful assistant.',
                message_count INTEGER DEFAULT 0,
                last_message_time TIMESTAMP,
                FOREIGN KEY (group_id) REFERENCES Groups (id)
            );
        """)

        await db.commit()
