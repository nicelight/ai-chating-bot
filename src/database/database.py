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
                goal TEXT DEFAULT '',
                message_count INTEGER DEFAULT 0,
                message_period INTEGER,
                inactivity_timeout INTEGER,
                last_message_time TIMESTAMP,
                FOREIGN KEY (group_id) REFERENCES Groups (id)
            );
        """)

        # Backfill new columns for existing installations
        cursor = await db.execute("PRAGMA table_info(AiConversationSettings);")
        existing_columns = {row[1] for row in await cursor.fetchall()}
        if "goal" not in existing_columns:
            await db.execute("ALTER TABLE AiConversationSettings ADD COLUMN goal TEXT DEFAULT '';")
        if "message_period" not in existing_columns:
            await db.execute("ALTER TABLE AiConversationSettings ADD COLUMN message_period INTEGER;")
        if "inactivity_timeout" not in existing_columns:
            await db.execute("ALTER TABLE AiConversationSettings ADD COLUMN inactivity_timeout INTEGER;")

        await db.commit()
