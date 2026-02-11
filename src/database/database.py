import aiosqlite
from src.config import DATABASE_PATH

async def initialize_db():
    """Initializes the database and creates tables if they don't exist."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        # Table for Groups
        await db.execute("""
            CREATE TABLE IF NOT EXISTS Groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_chat_id INTEGER UNIQUE NOT NULL,
                is_conversation_active INTEGER NOT NULL DEFAULT 0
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
                replies_cap INTEGER DEFAULT 10,
                redirection_group TEXT DEFAULT '@deaf_gif_bot',
                last_message_time TIMESTAMP,
                FOREIGN KEY (group_id) REFERENCES Groups (id)
            );
        """)

        # Backfill new columns for existing installations
        cursor = await db.execute("PRAGMA table_info(Groups);")
        group_columns = {row[1] for row in await cursor.fetchall()}
        if "is_conversation_active" not in group_columns:
            await db.execute(
                "ALTER TABLE Groups ADD COLUMN is_conversation_active INTEGER NOT NULL DEFAULT 0;"
            )

        cursor = await db.execute("PRAGMA table_info(AiConversationSettings);")
        settings_columns = {row[1] for row in await cursor.fetchall()}
        if "goal" not in settings_columns:
            await db.execute("ALTER TABLE AiConversationSettings ADD COLUMN goal TEXT DEFAULT '';")
        if "message_period" not in settings_columns:
            await db.execute("ALTER TABLE AiConversationSettings ADD COLUMN message_period INTEGER;")
        if "inactivity_timeout" not in settings_columns:
            await db.execute("ALTER TABLE AiConversationSettings ADD COLUMN inactivity_timeout INTEGER;")
        if "replies_cap" not in settings_columns:
            await db.execute("ALTER TABLE AiConversationSettings ADD COLUMN replies_cap INTEGER DEFAULT 10;")
        if "redirection_group" not in settings_columns:
            await db.execute(
                "ALTER TABLE AiConversationSettings ADD COLUMN redirection_group TEXT DEFAULT '@deaf_gif_bot';"
            )

        # Sync the group activity flag with conversation settings state
        await db.execute(
            """
            UPDATE Groups
            SET is_conversation_active = COALESCE(
                (
                    SELECT is_active
                    FROM AiConversationSettings
                    WHERE group_id = Groups.id
                ),
                is_conversation_active,
                0
            );
            """
        )
        await db.execute(
            """
            UPDATE AiConversationSettings
            SET replies_cap = COALESCE(replies_cap, 10),
                redirection_group = COALESCE(redirection_group, '@deaf_gif_bot')
            """
        )

        await db.commit()
