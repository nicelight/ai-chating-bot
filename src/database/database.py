import aiosqlite
from src.slices.debate_summary.history import initialize_history
from src.config import DATABASE_PATH, SPAM_AUTO_BAN_THRESHOLD, SPAM_VOTE_THRESHOLD


_LEGACY_CREATED_AT = "1970-01-01T00:00:00+00:00"
_LEGACY_AUDIT_RETENTION_UNTIL = "9999-12-31T00:00:00+00:00"


async def initialize_db():
    """Initializes the database and creates tables if they don't exist."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await initialize_history(db)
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
                id TEXT,
                member_state_key TEXT,
                created_at TEXT,
                updated_at TEXT,
                telegram_chat_id INTEGER,
                telegram_user_id INTEGER,
                display_name TEXT,
                first_seen_at TEXT,
                message_count INTEGER NOT NULL DEFAULT 0,
                was_seen_in_spam INTEGER NOT NULL DEFAULT 0,
                was_seen_in_profanity INTEGER NOT NULL DEFAULT 0,
                karma INTEGER DEFAULT 0,
                knowledge_crumbs INTEGER NOT NULL DEFAULT 0,
                is_admin INTEGER NOT NULL DEFAULT 0,
                is_privileged INTEGER NOT NULL DEFAULT 0,
                last_event_id TEXT,
                FOREIGN KEY (user_id) REFERENCES Users (id),
                FOREIGN KEY (group_id) REFERENCES Groups (id),
                PRIMARY KEY (user_id, group_id)
            );
        """)
        await _migrate_group_members_table(db)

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
                daily_quiz_pin_enabled INTEGER NOT NULL DEFAULT 1,
                multi_agent_enabled INTEGER NOT NULL DEFAULT 0,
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
        if "daily_quiz_pin_enabled" not in settings_columns:
            await db.execute(
                "ALTER TABLE AiConversationSettings ADD COLUMN daily_quiz_pin_enabled INTEGER NOT NULL DEFAULT 1;"
            )

        if "multi_agent_enabled" not in settings_columns:
            await db.execute(
                "ALTER TABLE AiConversationSettings ADD COLUMN multi_agent_enabled INTEGER NOT NULL DEFAULT 0;"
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
                daily_quiz_pin_enabled = COALESCE(daily_quiz_pin_enabled, 1),
                multi_agent_enabled = COALESCE(multi_agent_enabled, 0),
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
        await _migrate_legacy_arduino_reputation_to_group_members(db)
        await _initialize_daily_quiz_tables(db)
        await _initialize_debate_summary_tables(db)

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


async def _migrate_group_members_table(db: aiosqlite.Connection) -> None:
    """Expand legacy GroupMembers into the canonical group-local state table."""
    cursor = await db.execute("PRAGMA table_info(GroupMembers);")
    columns = {row[1] for row in await cursor.fetchall()}
    for column_name, column_type in (
        ("id", "TEXT"),
        ("member_state_key", "TEXT"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
        ("telegram_chat_id", "INTEGER"),
        ("telegram_user_id", "INTEGER"),
        ("display_name", "TEXT"),
        ("first_seen_at", "TEXT"),
        ("message_count", "INTEGER NOT NULL DEFAULT 0"),
        ("was_seen_in_spam", "INTEGER NOT NULL DEFAULT 0"),
        ("was_seen_in_profanity", "INTEGER NOT NULL DEFAULT 0"),
        ("knowledge_crumbs", "INTEGER NOT NULL DEFAULT 0"),
        ("is_admin", "INTEGER NOT NULL DEFAULT 0"),
        ("is_privileged", "INTEGER NOT NULL DEFAULT 0"),
        ("last_event_id", "TEXT"),
    ):
        if column_name not in columns:
            await db.execute(
                f"ALTER TABLE GroupMembers ADD COLUMN {column_name} {column_type};"
            )
            columns.add(column_name)
    await db.execute(
        """
        UPDATE GroupMembers
        SET telegram_chat_id = COALESCE(
                telegram_chat_id,
                (SELECT telegram_chat_id FROM Groups WHERE Groups.id = GroupMembers.group_id)
            ),
            telegram_user_id = COALESCE(
                telegram_user_id,
                (SELECT telegram_user_id FROM Users WHERE Users.id = GroupMembers.user_id)
            ),
            created_at = COALESCE(created_at, CURRENT_TIMESTAMP),
            first_seen_at = COALESCE(first_seen_at, created_at, CURRENT_TIMESTAMP),
            updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP),
            message_count = COALESCE(message_count, 0),
            was_seen_in_spam = COALESCE(was_seen_in_spam, 0),
            was_seen_in_profanity = COALESCE(was_seen_in_profanity, 0),
            karma = COALESCE(karma, 0),
            knowledge_crumbs = COALESCE(knowledge_crumbs, 0),
            is_admin = COALESCE(is_admin, 0),
            is_privileged = COALESCE(is_privileged, 0)
        """
    )
    await db.execute(
        """
        UPDATE GroupMembers
        SET id = COALESCE(
                id,
                'member-state:' || telegram_chat_id || ':' || telegram_user_id
            ),
            member_state_key = COALESCE(
                member_state_key,
                'telegram-group:' || telegram_chat_id || ':user:' || telegram_user_id || ':member-state'
            )
        WHERE telegram_chat_id IS NOT NULL
          AND telegram_user_id IS NOT NULL
        """
    )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_group_members_chat_user
        ON GroupMembers (telegram_chat_id, telegram_user_id);
        """
    )


async def _add_missing_columns(
    db: aiosqlite.Connection,
    table_name: str,
    columns: tuple[tuple[str, str], ...],
) -> set[str]:
    cursor = await db.execute(f"PRAGMA table_info({table_name});")
    existing_columns = {row[1] for row in await cursor.fetchall()}
    for column_name, column_type in columns:
        if column_name not in existing_columns:
            await db.execute(
                f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type};"
            )
            existing_columns.add(column_name)
    return existing_columns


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
    await _add_missing_columns(
        db,
        "ParticipantReputations",
        (
            ("id", "TEXT"),
            ("reputation_key", "TEXT"),
            ("created_at", "TEXT"),
            ("updated_at", "TEXT"),
            ("actor_type", "TEXT"),
            ("actor_telegram_user_id", "INTEGER"),
            ("actor_display_name", "TEXT"),
            ("telegram_user_id", "INTEGER"),
            ("karma", "INTEGER"),
            ("source", "TEXT"),
            ("last_event_id", "TEXT"),
        ),
    )
    await db.execute(
        """
        UPDATE ParticipantReputations
        SET telegram_user_id = COALESCE(telegram_user_id, actor_telegram_user_id, rowid),
            karma = COALESCE(karma, 0),
            created_at = COALESCE(created_at, ?),
            actor_type = COALESCE(actor_type, 'telegram_user'),
            actor_telegram_user_id = COALESCE(
                actor_telegram_user_id,
                telegram_user_id,
                rowid
            ),
            source = COALESCE(source, 'legacy'),
            id = COALESCE(
                id,
                'reputation:' || COALESCE(telegram_user_id, actor_telegram_user_id, rowid)
            ),
            reputation_key = COALESCE(
                reputation_key,
                'telegram-user:' || COALESCE(
                    telegram_user_id,
                    actor_telegram_user_id,
                    rowid
                ) || ':reputation'
            )
        """,
        (_LEGACY_CREATED_AT,),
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
    await _add_missing_columns(
        db,
        "ProcessedReputationEvents",
        (
            ("id", "TEXT"),
            ("event_key", "TEXT"),
            ("event_type", "TEXT"),
            ("created_at", "TEXT"),
            ("telegram_chat_id", "INTEGER"),
            ("source_message_id", "INTEGER"),
            ("replied_message_id", "INTEGER"),
            ("actor_user_id", "INTEGER"),
            ("target_user_id", "INTEGER"),
            ("normalized_text", "TEXT"),
            ("karma_delta", "INTEGER"),
            ("outcome", "TEXT"),
        ),
    )
    await db.execute(
        """
        UPDATE ProcessedReputationEvents
        SET id = COALESCE(id, 'reputation-event:legacy:' || rowid),
            event_key = COALESCE(event_key, id, 'legacy-reputation-event:' || rowid),
            event_type = COALESCE(event_type, 'legacy_reputation_event'),
            created_at = COALESCE(created_at, ?),
            telegram_chat_id = COALESCE(telegram_chat_id, 0),
            source_message_id = COALESCE(source_message_id, 0),
            actor_user_id = COALESCE(actor_user_id, 1),
            target_user_id = COALESCE(target_user_id, actor_user_id, 1),
            normalized_text = COALESCE(normalized_text, ''),
            karma_delta = COALESCE(karma_delta, 0),
            outcome = COALESCE(outcome, 'legacy')
        """,
        (_LEGACY_CREATED_AT,),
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
    await _add_missing_columns(
        db,
        "SpamReviews",
        (
            ("id", "TEXT"),
            ("review_key", "TEXT"),
            ("created_at", "TEXT"),
            ("owner_type", "TEXT"),
            ("owner_telegram_chat_id", "INTEGER"),
            ("owner_title", "TEXT"),
            ("target_telegram_chat_id", "INTEGER"),
            ("target_telegram_message_id", "INTEGER"),
            ("target_voting_message_id", "INTEGER"),
            ("author_telegram_user_id", "INTEGER"),
            ("author_username", "TEXT"),
            ("author_full_name", "TEXT"),
            ("author_display_name", "TEXT"),
            ("author_sender_chat_id", "INTEGER"),
            ("author_karma_at_review", "INTEGER"),
            ("message_text", "TEXT"),
            ("eligibility_conversation_mode_active", "INTEGER"),
            ("eligibility_is_admin", "INTEGER"),
            ("eligibility_is_bot", "INTEGER"),
            ("eligibility_karma_gate", "TEXT"),
            ("eligibility_checked", "INTEGER"),
            ("eligibility_high_risk_signals", "TEXT"),
            ("classifier_provider", "TEXT"),
            ("classifier_model", "TEXT"),
            ("classifier_fallback_to_primary_model", "INTEGER"),
            ("spam_probability", "REAL"),
            ("confidence", "REAL"),
            ("category", "TEXT"),
            ("short_reason", "TEXT"),
            ("profanity_present", "INTEGER"),
            ("profanity_obfuscated", "INTEGER"),
            ("profanity_severity", "TEXT"),
            ("profanity_confidence", "REAL"),
            ("verdict", "TEXT"),
            ("recommended_action", "TEXT"),
            ("action_status", "TEXT"),
            ("profanity_recommended_action", "TEXT"),
            ("profanity_action_status", "TEXT"),
            ("profanity_action_event_key", "TEXT"),
            ("profanity_reputation_event_key", "TEXT"),
            ("classifier_failure_error_code", "TEXT"),
            ("audit_retention_until", "TEXT"),
        ),
    )
    await db.execute(
        """
        UPDATE SpamReviews
        SET id = COALESCE(id, 'spam-review:legacy:' || rowid),
            review_key = COALESCE(
                review_key,
                'telegram-group:' || COALESCE(target_telegram_chat_id, owner_telegram_chat_id, 0)
                    || ':message:' || COALESCE(target_telegram_message_id, rowid)
                    || ':spam-review'
            ),
            created_at = COALESCE(created_at, ?),
            owner_type = COALESCE(owner_type, 'telegram_group'),
            owner_telegram_chat_id = COALESCE(
                owner_telegram_chat_id,
                target_telegram_chat_id,
                0
            ),
            target_telegram_chat_id = COALESCE(
                target_telegram_chat_id,
                owner_telegram_chat_id,
                0
            ),
            target_telegram_message_id = COALESCE(target_telegram_message_id, rowid),
            author_display_name = COALESCE(author_display_name, 'Unknown'),
            message_text = COALESCE(message_text, ''),
            eligibility_conversation_mode_active =
                COALESCE(eligibility_conversation_mode_active, 0),
            eligibility_is_admin = COALESCE(eligibility_is_admin, 0),
            eligibility_is_bot = COALESCE(eligibility_is_bot, 0),
            eligibility_karma_gate = COALESCE(
                eligibility_karma_gate,
                'conversation_inactive'
            ),
            eligibility_checked = COALESCE(eligibility_checked, 0),
            verdict = COALESCE(verdict, 'skipped'),
            recommended_action = COALESCE(recommended_action, 'none'),
            audit_retention_until = COALESCE(audit_retention_until, ?)
        """,
        (_LEGACY_CREATED_AT, _LEGACY_AUDIT_RETENTION_UNTIL),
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
    await _add_missing_columns(
        db,
        "SpamVoteSessions",
        (
            ("id", "TEXT"),
            ("vote_session_key", "TEXT"),
            ("created_at", "TEXT"),
            ("expires_at", "TEXT"),
            ("closed_at", "TEXT"),
            ("owner_type", "TEXT"),
            ("owner_telegram_chat_id", "INTEGER"),
            ("owner_title", "TEXT"),
            ("target_telegram_chat_id", "INTEGER"),
            ("target_telegram_message_id", "INTEGER"),
            ("target_voting_message_id", "INTEGER"),
            ("author_telegram_user_id", "INTEGER"),
            ("author_display_name", "TEXT"),
            ("status", "TEXT"),
            ("thresholds_not_spam_min_votes", "INTEGER"),
            ("thresholds_spam_min_votes", "INTEGER"),
            ("thresholds_vote_margin", "INTEGER"),
            ("thresholds_check_interval_seconds", "INTEGER"),
            ("thresholds_timeout_minutes", "INTEGER"),
            ("resolution_action", "TEXT"),
            ("resolution_action_status", "TEXT"),
            ("failure_error_code", "TEXT"),
        ),
    )
    await db.execute(
        """
        UPDATE SpamVoteSessions
        SET id = COALESCE(id, 'spam-vote:legacy:' || rowid),
            vote_session_key = COALESCE(
                vote_session_key,
                'telegram-group:' || COALESCE(target_telegram_chat_id, owner_telegram_chat_id, 0)
                    || ':message:' || COALESCE(target_telegram_message_id, rowid)
                    || ':spam-vote'
            ),
            created_at = COALESCE(created_at, ?),
            expires_at = COALESCE(expires_at, ?),
            owner_type = COALESCE(owner_type, 'telegram_group'),
            owner_telegram_chat_id = COALESCE(
                owner_telegram_chat_id,
                target_telegram_chat_id,
                0
            ),
            target_telegram_chat_id = COALESCE(
                target_telegram_chat_id,
                owner_telegram_chat_id,
                0
            ),
            target_telegram_message_id = COALESCE(target_telegram_message_id, rowid),
            author_telegram_user_id = COALESCE(author_telegram_user_id, 1),
            author_display_name = COALESCE(author_display_name, 'Unknown'),
            status = COALESCE(status, 'active'),
            thresholds_not_spam_min_votes = COALESCE(thresholds_not_spam_min_votes, 4),
            thresholds_spam_min_votes = COALESCE(thresholds_spam_min_votes, 3),
            thresholds_vote_margin = COALESCE(thresholds_vote_margin, 3),
            thresholds_check_interval_seconds =
                COALESCE(thresholds_check_interval_seconds, 60),
            thresholds_timeout_minutes = COALESCE(thresholds_timeout_minutes, 120)
        """,
        (_LEGACY_CREATED_AT, _LEGACY_CREATED_AT),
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
    await _add_missing_columns(
        db,
        "SpamVotes",
        (
            ("vote_session_key", "TEXT"),
            ("voter_telegram_user_id", "INTEGER"),
            ("choice", "TEXT"),
            ("voted_at", "TEXT"),
        ),
    )
    await db.execute(
        """
        UPDATE SpamVotes
        SET vote_session_key = COALESCE(vote_session_key, 'legacy-spam-vote:' || rowid),
            voter_telegram_user_id = COALESCE(voter_telegram_user_id, 1),
            choice = COALESCE(choice, 'spam'),
            voted_at = COALESCE(voted_at, ?)
        """,
        (_LEGACY_CREATED_AT,),
    )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_spam_votes_session_voter
        ON SpamVotes (vote_session_key, voter_telegram_user_id);
        """
    )


async def _migrate_legacy_arduino_reputation_to_group_members(
    db: aiosqlite.Connection,
) -> None:
    """One-time operational copy of legacy global karma into the Arduino group."""
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS RuntimeMigrations (
            name TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        """
    )
    marker_name = "legacy_participant_reputation_to_arduino_group_members"
    cursor = await db.execute(
        "SELECT 1 FROM RuntimeMigrations WHERE name = ? LIMIT 1",
        (marker_name,),
    )
    if await cursor.fetchone() is not None:
        return

    cursor = await db.execute(
        """
        SELECT g.id, g.telegram_chat_id
        FROM Groups AS g
        JOIN AllowedClientGroups AS a
            ON a.telegram_chat_id = g.telegram_chat_id
        WHERE LOWER(REPLACE(COALESCE(a.title, ''), ' ', '')) LIKE '%arduino[ru]%'
           OR LOWER(REPLACE(REPLACE(REPLACE(COALESCE(a.username, ''), '@', ''), '_', ''), '-', ''))
                LIKE '%arduinoru%'
        ORDER BY
            CASE
                WHEN LOWER(REPLACE(COALESCE(a.title, ''), ' ', '')) LIKE '%arduino[ru]%'
                    THEN 0
                ELSE 1
            END,
            g.id
        LIMIT 1
        """
    )
    group_row = await cursor.fetchone()
    if group_row is None:
        return

    target_group_id = int(group_row[0])
    target_chat_id = int(group_row[1])
    now_expr = "CURRENT_TIMESTAMP"
    await db.execute(
        """
        INSERT OR IGNORE INTO Users (telegram_user_id)
        SELECT DISTINCT telegram_user_id
        FROM ParticipantReputations
        WHERE karma != 0
        """
    )
    await db.execute(
        f"""
        INSERT INTO GroupMembers (
            user_id,
            group_id,
            id,
            member_state_key,
            created_at,
            updated_at,
            telegram_chat_id,
            telegram_user_id,
            display_name,
            first_seen_at,
            message_count,
            was_seen_in_spam,
            was_seen_in_profanity,
            karma,
            knowledge_crumbs,
            is_admin,
            is_privileged,
            last_event_id
        )
        SELECT
            u.id,
            ?,
            'member-state:' || ? || ':' || pr.telegram_user_id,
            'telegram-group:' || ? || ':user:' || pr.telegram_user_id || ':member-state',
            COALESCE(pr.created_at, {now_expr}),
            COALESCE(pr.updated_at, pr.created_at, {now_expr}),
            ?,
            pr.telegram_user_id,
            pr.actor_display_name,
            COALESCE(pr.created_at, {now_expr}),
            0,
            0,
            0,
            pr.karma,
            0,
            0,
            0,
            pr.last_event_id
        FROM ParticipantReputations AS pr
        JOIN Users AS u ON u.telegram_user_id = pr.telegram_user_id
        WHERE pr.karma != 0
        ON CONFLICT(user_id, group_id) DO UPDATE SET
            id = COALESCE(GroupMembers.id, excluded.id),
            member_state_key = COALESCE(
                GroupMembers.member_state_key,
                excluded.member_state_key
            ),
            updated_at = excluded.updated_at,
            telegram_chat_id = excluded.telegram_chat_id,
            telegram_user_id = excluded.telegram_user_id,
            display_name = COALESCE(GroupMembers.display_name, excluded.display_name),
            first_seen_at = COALESCE(GroupMembers.first_seen_at, excluded.first_seen_at),
            karma = CASE
                WHEN COALESCE(GroupMembers.karma, 0) = 0 THEN excluded.karma
                ELSE GroupMembers.karma
            END,
            last_event_id = COALESCE(GroupMembers.last_event_id, excluded.last_event_id)
        """,
        (target_group_id, target_chat_id, target_chat_id, target_chat_id),
    )
    await db.execute(
        """
        INSERT INTO RuntimeMigrations (name, applied_at)
        VALUES (?, CURRENT_TIMESTAMP)
        """,
        (marker_name,),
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
    await _add_missing_columns(
        db,
        "DailyQuizSchedules",
        (
            ("id", "INTEGER"),
            ("telegram_chat_id", "INTEGER"),
            ("quiz_date", "TEXT"),
            ("scheduled_at", "TEXT"),
            ("status", "TEXT"),
            ("quiz_message_id", "INTEGER"),
            ("created_at", "TEXT"),
        ),
    )
    await db.execute(
        """
        UPDATE DailyQuizSchedules
        SET id = COALESCE(id, rowid),
            telegram_chat_id = COALESCE(telegram_chat_id, 0),
            quiz_date = COALESCE(quiz_date, '1970-01-01'),
            scheduled_at = COALESCE(scheduled_at, ?),
            status = COALESCE(status, 'planned'),
            created_at = COALESCE(created_at, scheduled_at, ?)
        """,
        (_LEGACY_CREATED_AT, _LEGACY_CREATED_AT),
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
            knowledge_text TEXT NOT NULL,
            poll_id TEXT
        );
        """
    )
    await _add_missing_columns(
        db,
        "DailyQuizSessions",
        (
            ("session_key", "TEXT"),
            ("telegram_chat_id", "INTEGER"),
            ("quiz_message_id", "INTEGER"),
            ("created_at", "TEXT"),
            ("closes_at", "TEXT"),
            ("closed_at", "TEXT"),
            ("status", "TEXT"),
            ("question", "TEXT"),
            ("options_json", "TEXT"),
            ("correct_option_index", "INTEGER"),
            ("knowledge_text", "TEXT"),
            ("poll_id", "TEXT"),
        ),
    )
    await db.execute(
        """
        UPDATE DailyQuizSessions
        SET session_key = COALESCE(session_key, 'daily-quiz:legacy:' || rowid),
            telegram_chat_id = COALESCE(telegram_chat_id, 0),
            quiz_message_id = COALESCE(quiz_message_id, 0),
            created_at = COALESCE(created_at, ?),
            closes_at = COALESCE(closes_at, ?),
            status = COALESCE(status, 'closed'),
            question = COALESCE(question, 'Legacy quiz question'),
            options_json = COALESCE(
                options_json,
                '["Option A","Option B","Option C","Option D","Option E"]'
            ),
            correct_option_index = COALESCE(correct_option_index, 0),
            knowledge_text = COALESCE(knowledge_text, 'Legacy quiz knowledge')
        """,
        (_LEGACY_CREATED_AT, _LEGACY_CREATED_AT),
    )
    await db.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_daily_quiz_sessions_expired
        ON DailyQuizSessions (status, closes_at);
        """
    )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_daily_quiz_sessions_poll_id
        ON DailyQuizSessions (poll_id) WHERE poll_id IS NOT NULL;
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
    await _add_missing_columns(
        db,
        "DailyQuizVotes",
        (
            ("session_key", "TEXT"),
            ("voter_telegram_user_id", "INTEGER"),
            ("choice_index", "INTEGER"),
            ("voted_at", "TEXT"),
        ),
    )
    await db.execute(
        """
        UPDATE DailyQuizVotes
        SET session_key = COALESCE(session_key, 'daily-quiz:legacy:' || rowid),
            voter_telegram_user_id = COALESCE(voter_telegram_user_id, 1),
            choice_index = COALESCE(choice_index, 0),
            voted_at = COALESCE(voted_at, ?)
        """,
        (_LEGACY_CREATED_AT,),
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
    await _add_missing_columns(
        db,
        "KnowledgeCrumbs",
        (
            ("telegram_user_id", "INTEGER"),
            ("crumbs", "INTEGER"),
            ("updated_at", "TEXT"),
        ),
    )
    await db.execute(
        """
        UPDATE KnowledgeCrumbs
        SET telegram_user_id = COALESCE(telegram_user_id, 1),
            crumbs = COALESCE(crumbs, 0),
            updated_at = COALESCE(updated_at, ?)
        """,
        (_LEGACY_CREATED_AT,),
    )


async def _initialize_debate_summary_tables(db: aiosqlite.Connection) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS DebateRuns (
            id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            command_id INTEGER NOT NULL,
            caller_id INTEGER NOT NULL,
            utc_day TEXT NOT NULL,
            window_end INTEGER NOT NULL,
            scores_sent INTEGER NOT NULL DEFAULT 0,
            awards_sent INTEGER NOT NULL DEFAULT 0,
            UNIQUE(chat_id, command_id)
        )
    """)
    await db.execute("""
        CREATE INDEX IF NOT EXISTS ix_debate_runs_daily
        ON DebateRuns(chat_id, caller_id, utc_day)
    """)
    await db.execute("""
        CREATE INDEX IF NOT EXISTS ix_debate_runs_window
        ON DebateRuns(chat_id, window_end)
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS DebateParticipants (
            run_id INTEGER NOT NULL REFERENCES DebateRuns(id),
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            score INTEGER NOT NULL CHECK(score BETWEEN -2 AND 10),
            reason TEXT NOT NULL,
            award INTEGER NOT NULL CHECK(award BETWEEN 0 AND 10),
            claimed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(run_id, user_id)
        )
    """)
