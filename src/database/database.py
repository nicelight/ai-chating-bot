import aiosqlite
from src.config import DATABASE_PATH, SPAM_AUTO_BAN_THRESHOLD, SPAM_VOTE_THRESHOLD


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
        await db.execute(f"""
            CREATE TABLE IF NOT EXISTS AiConversationSettings (
                group_id INTEGER PRIMARY KEY,
                is_active BOOLEAN DEFAULT 0,
                role TEXT DEFAULT 'You are a helpful assistant.',
                goal TEXT DEFAULT '',
                message_count INTEGER DEFAULT 0,
                message_period INTEGER,
                inactivity_timeout INTEGER,
                replies_cap INTEGER DEFAULT 10,
                redirection_group TEXT DEFAULT NULL,
                auto_ban_report_enabled INTEGER NOT NULL DEFAULT 1,
                spam_vote_threshold REAL DEFAULT {SPAM_VOTE_THRESHOLD},
                spam_auto_ban_threshold REAL DEFAULT {SPAM_AUTO_BAN_THRESHOLD},
                moderation_censure_enabled INTEGER NOT NULL DEFAULT 1,
                moderation_rules_message_url TEXT DEFAULT NULL,
                daily_quiz_enabled INTEGER NOT NULL DEFAULT 1,
                daily_quiz_thematic TEXT DEFAULT NULL,
                daily_quiz_vote_time_minutes INTEGER DEFAULT NULL,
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
                "ALTER TABLE AiConversationSettings ADD COLUMN redirection_group TEXT DEFAULT NULL;"
            )
        if "auto_ban_report_enabled" not in settings_columns:
            await db.execute(
                "ALTER TABLE AiConversationSettings ADD COLUMN auto_ban_report_enabled INTEGER NOT NULL DEFAULT 1;"
            )
        if "spam_vote_threshold" not in settings_columns:
            await db.execute(
                f"ALTER TABLE AiConversationSettings ADD COLUMN spam_vote_threshold REAL DEFAULT {SPAM_VOTE_THRESHOLD};"
            )
        if "spam_auto_ban_threshold" not in settings_columns:
            await db.execute(
                f"ALTER TABLE AiConversationSettings ADD COLUMN spam_auto_ban_threshold REAL DEFAULT {SPAM_AUTO_BAN_THRESHOLD};"
            )
        if "moderation_censure_enabled" not in settings_columns:
            await db.execute(
                "ALTER TABLE AiConversationSettings ADD COLUMN moderation_censure_enabled INTEGER NOT NULL DEFAULT 1;"
            )
        if "moderation_rules_message_url" not in settings_columns:
            await db.execute(
                "ALTER TABLE AiConversationSettings ADD COLUMN moderation_rules_message_url TEXT DEFAULT NULL;"
            )
        if "daily_quiz_enabled" not in settings_columns:
            await db.execute(
                "ALTER TABLE AiConversationSettings ADD COLUMN daily_quiz_enabled INTEGER NOT NULL DEFAULT 1;"
            )
        if "daily_quiz_thematic" not in settings_columns:
            await db.execute(
                "ALTER TABLE AiConversationSettings ADD COLUMN daily_quiz_thematic TEXT DEFAULT NULL;"
            )
        if "daily_quiz_vote_time_minutes" not in settings_columns:
            await db.execute(
                "ALTER TABLE AiConversationSettings ADD COLUMN daily_quiz_vote_time_minutes INTEGER DEFAULT NULL;"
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
                auto_ban_report_enabled = COALESCE(auto_ban_report_enabled, 1),
                spam_vote_threshold = COALESCE(spam_vote_threshold, ?),
                spam_auto_ban_threshold = COALESCE(spam_auto_ban_threshold, ?),
                moderation_censure_enabled = COALESCE(moderation_censure_enabled, 1),
                daily_quiz_enabled = COALESCE(daily_quiz_enabled, 1),
                redirection_group = CASE
                    WHEN LOWER(redirection_group) = '@deaf_gif_bot' THEN NULL
                    ELSE redirection_group
                END
            """,
            (SPAM_VOTE_THRESHOLD, SPAM_AUTO_BAN_THRESHOLD),
        )

        await _initialize_conversation_rate_limit_tables(db)
        await _initialize_client_access_tables(db)
        await _initialize_l1_1_tables(db)
        await _initialize_daily_quiz_tables(db)

        await db.commit()


async def _initialize_conversation_rate_limit_tables(db: aiosqlite.Connection) -> None:
    """Add conversation assistant call rate-limit storage."""
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS AssistantCallLimits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            telegram_user_id INTEGER NOT NULL,
            call_type TEXT NOT NULL,
            created_at TEXT NOT NULL,
            lockout_until TEXT,
            FOREIGN KEY (group_id) REFERENCES Groups (id)
        );
        """
    )
    limit_columns = {
        row[1]
        for row in await (await db.execute("PRAGMA table_info(AssistantCallLimits);")).fetchall()
    }
    if "assistant_call_count" in limit_columns or "window_started_at" in limit_columns:
        timestamp_candidates = [
            column
            for column in ("updated_at", "created_at", "window_started_at")
            if column in limit_columns
        ]
        timestamp_expr = (
            "COALESCE(" + ", ".join(timestamp_candidates + ["CURRENT_TIMESTAMP"]) + ")"
            if timestamp_candidates
            else "CURRENT_TIMESTAMP"
        )
        await db.execute("ALTER TABLE AssistantCallLimits RENAME TO AssistantCallLimits_legacy;")
        await db.execute(
            """
            CREATE TABLE AssistantCallLimits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id INTEGER NOT NULL,
                telegram_user_id INTEGER NOT NULL,
                call_type TEXT NOT NULL,
                created_at TEXT NOT NULL,
                lockout_until TEXT,
                FOREIGN KEY (group_id) REFERENCES Groups (id)
            );
            """
        )
        if "lockout_until" in limit_columns:
            await db.execute(
                """
                INSERT INTO AssistantCallLimits (
                    group_id,
                    telegram_user_id,
                    call_type,
                    created_at,
                    lockout_until
                )
                SELECT
                    group_id,
                    telegram_user_id,
                    'legacy_window',
                    {timestamp_expr},
                    lockout_until
                FROM AssistantCallLimits_legacy
                WHERE lockout_until IS NOT NULL
                """.format(timestamp_expr=timestamp_expr)
            )
        await db.execute("DROP TABLE AssistantCallLimits_legacy;")
    await db.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_assistant_call_limits_user_created
        ON AssistantCallLimits (group_id, telegram_user_id, created_at);
        """
    )
    await db.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_assistant_call_limits_lockout
        ON AssistantCallLimits (lockout_until);
        """
    )


async def _initialize_client_access_tables(db: aiosqlite.Connection) -> None:
    """Add owner-managed client group allowlist storage."""
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS AllowedClientGroups (
            telegram_chat_id INTEGER PRIMARY KEY,
            title TEXT,
            username TEXT,
            added_by_user_id INTEGER NOT NULL,
            added_at TEXT NOT NULL
        );
        """
    )


async def _initialize_l1_1_tables(db: aiosqlite.Connection) -> None:
    """Add L1.1 storage without changing existing conversation tables."""
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS ParticipantReputations (
            id TEXT PRIMARY KEY,
            reputation_key TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            actor_type TEXT NOT NULL,
            actor_telegram_user_id INTEGER NOT NULL,
            actor_display_name TEXT,
            telegram_user_id INTEGER NOT NULL,
            karma INTEGER NOT NULL,
            source TEXT NOT NULL,
            last_event_id TEXT
        );
        """
    )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_participant_reputations_user_key
        ON ParticipantReputations (telegram_user_id, reputation_key);
        """
    )

    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS ProcessedReputationEvents (
            id TEXT PRIMARY KEY,
            event_key TEXT NOT NULL UNIQUE,
            event_type TEXT NOT NULL,
            created_at TEXT NOT NULL,
            telegram_chat_id INTEGER NOT NULL,
            source_message_id INTEGER NOT NULL,
            replied_message_id INTEGER,
            actor_user_id INTEGER NOT NULL,
            target_user_id INTEGER NOT NULL,
            normalized_text TEXT NOT NULL,
            karma_delta INTEGER NOT NULL,
            outcome TEXT NOT NULL
        );
        """
    )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_processed_reputation_events_event_key
        ON ProcessedReputationEvents (event_key);
        """
    )

    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS SpamReviews (
            id TEXT PRIMARY KEY,
            review_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            owner_type TEXT NOT NULL,
            owner_telegram_chat_id INTEGER NOT NULL,
            owner_title TEXT,
            target_telegram_chat_id INTEGER NOT NULL,
            target_telegram_message_id INTEGER NOT NULL,
            target_voting_message_id INTEGER,
            author_telegram_user_id INTEGER,
            author_username TEXT,
            author_full_name TEXT,
            author_display_name TEXT NOT NULL,
            author_sender_chat_id INTEGER,
            author_karma_at_review INTEGER,
            message_text TEXT NOT NULL,
            eligibility_conversation_mode_active INTEGER NOT NULL,
            eligibility_is_admin INTEGER NOT NULL,
            eligibility_is_bot INTEGER NOT NULL,
            eligibility_karma_gate TEXT NOT NULL,
            eligibility_checked INTEGER NOT NULL,
            eligibility_high_risk_signals TEXT,
            classifier_provider TEXT,
            classifier_model TEXT,
            classifier_fallback_to_primary_model INTEGER,
            spam_probability REAL,
            confidence REAL,
            category TEXT,
            short_reason TEXT,
            profanity_present INTEGER,
            profanity_obfuscated INTEGER,
            profanity_severity TEXT,
            profanity_confidence REAL,
            verdict TEXT NOT NULL,
            recommended_action TEXT NOT NULL,
            action_status TEXT,
            profanity_recommended_action TEXT,
            profanity_action_status TEXT,
            profanity_action_event_key TEXT,
            profanity_reputation_event_key TEXT,
            classifier_failure_error_code TEXT,
            audit_retention_until TEXT NOT NULL
        );
        """
    )
    cursor = await db.execute("PRAGMA table_info(SpamReviews);")
    spam_review_columns = {row[1] for row in await cursor.fetchall()}
    for column_name, column_type in (
        ("profanity_present", "INTEGER"),
        ("profanity_obfuscated", "INTEGER"),
        ("profanity_severity", "TEXT"),
        ("profanity_confidence", "REAL"),
        ("profanity_recommended_action", "TEXT"),
        ("profanity_action_status", "TEXT"),
        ("profanity_action_event_key", "TEXT"),
        ("profanity_reputation_event_key", "TEXT"),
    ):
        if column_name not in spam_review_columns:
            await db.execute(
                f"ALTER TABLE SpamReviews ADD COLUMN {column_name} {column_type};"
            )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_spam_reviews_review_key
        ON SpamReviews (review_key);
        """
    )

    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS SpamVoteSessions (
            id TEXT PRIMARY KEY,
            vote_session_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            closed_at TEXT,
            owner_type TEXT NOT NULL,
            owner_telegram_chat_id INTEGER NOT NULL,
            owner_title TEXT,
            target_telegram_chat_id INTEGER NOT NULL,
            target_telegram_message_id INTEGER NOT NULL,
            target_voting_message_id INTEGER,
            author_telegram_user_id INTEGER NOT NULL,
            author_display_name TEXT NOT NULL,
            status TEXT NOT NULL,
            thresholds_not_spam_min_votes INTEGER NOT NULL,
            thresholds_spam_min_votes INTEGER NOT NULL,
            thresholds_vote_margin INTEGER NOT NULL,
            thresholds_check_interval_seconds INTEGER NOT NULL,
            thresholds_timeout_minutes INTEGER NOT NULL,
            resolution_action TEXT,
            resolution_action_status TEXT,
            failure_error_code TEXT
        );
        """
    )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_spam_vote_sessions_vote_session_key
        ON SpamVoteSessions (vote_session_key);
        """
    )

    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS SpamVotes (
            vote_session_key TEXT NOT NULL,
            voter_telegram_user_id INTEGER NOT NULL,
            choice TEXT NOT NULL,
            voted_at TEXT NOT NULL,
            PRIMARY KEY (vote_session_key, voter_telegram_user_id),
            FOREIGN KEY (vote_session_key)
                REFERENCES SpamVoteSessions (vote_session_key)
                ON DELETE CASCADE
        );
        """
    )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_spam_votes_session_voter
        ON SpamVotes (vote_session_key, voter_telegram_user_id);
        """
    )


async def _initialize_daily_quiz_tables(db: aiosqlite.Connection) -> None:
    """Add daily quiz storage."""
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS DailyQuizSchedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_chat_id INTEGER NOT NULL,
            quiz_date TEXT NOT NULL,
            scheduled_at TEXT NOT NULL,
            status TEXT NOT NULL,
            quiz_message_id INTEGER,
            created_at TEXT NOT NULL,
            UNIQUE (telegram_chat_id, quiz_date)
        );
        """
    )
    await db.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_daily_quiz_schedules_due
        ON DailyQuizSchedules (status, scheduled_at);
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS DailyQuizSessions (
            session_key TEXT PRIMARY KEY,
            telegram_chat_id INTEGER NOT NULL,
            quiz_message_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            closes_at TEXT NOT NULL,
            closed_at TEXT,
            status TEXT NOT NULL,
            question TEXT NOT NULL,
            options_json TEXT NOT NULL,
            correct_option_index INTEGER NOT NULL,
            knowledge_text TEXT NOT NULL
        );
        """
    )
    await db.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_daily_quiz_sessions_expired
        ON DailyQuizSessions (status, closes_at);
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS DailyQuizVotes (
            session_key TEXT NOT NULL,
            voter_telegram_user_id INTEGER NOT NULL,
            choice_index INTEGER NOT NULL,
            voted_at TEXT NOT NULL,
            PRIMARY KEY (session_key, voter_telegram_user_id),
            FOREIGN KEY (session_key)
                REFERENCES DailyQuizSessions (session_key)
                ON DELETE CASCADE
        );
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS KnowledgeCrumbs (
            telegram_user_id INTEGER PRIMARY KEY,
            crumbs INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        """
    )
