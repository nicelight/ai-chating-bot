SELECT_SESSION_SQL = """
    SELECT
        id,
        vote_session_key,
        created_at,
        expires_at,
        closed_at,
        owner_type,
        owner_telegram_chat_id,
        owner_title,
        target_telegram_chat_id,
        target_telegram_message_id,
        target_voting_message_id,
        author_telegram_user_id,
        author_display_name,
        status,
        thresholds_not_spam_min_votes,
        thresholds_spam_min_votes,
        thresholds_vote_margin,
        thresholds_check_interval_seconds,
        thresholds_timeout_minutes,
        resolution_action,
        resolution_action_status,
        failure_error_code
    FROM SpamVoteSessions
"""

UPSERT_SESSION_SQL = """
    INSERT INTO SpamVoteSessions (
        id,
        vote_session_key,
        created_at,
        expires_at,
        closed_at,
        owner_type,
        owner_telegram_chat_id,
        owner_title,
        target_telegram_chat_id,
        target_telegram_message_id,
        target_voting_message_id,
        author_telegram_user_id,
        author_display_name,
        status,
        thresholds_not_spam_min_votes,
        thresholds_spam_min_votes,
        thresholds_vote_margin,
        thresholds_check_interval_seconds,
        thresholds_timeout_minutes,
        resolution_action,
        resolution_action_status,
        failure_error_code
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(vote_session_key) DO UPDATE SET
        expires_at = excluded.expires_at,
        closed_at = excluded.closed_at,
        target_voting_message_id = excluded.target_voting_message_id,
        author_display_name = excluded.author_display_name,
        status = excluded.status,
        resolution_action = excluded.resolution_action,
        resolution_action_status = excluded.resolution_action_status,
        failure_error_code = excluded.failure_error_code
"""

UPSERT_VOTE_SQL = """
    INSERT INTO SpamVotes (
        vote_session_key,
        voter_telegram_user_id,
        choice,
        voted_at
    )
    VALUES (?, ?, ?, ?)
    ON CONFLICT(vote_session_key, voter_telegram_user_id) DO UPDATE SET
        choice = excluded.choice,
        voted_at = excluded.voted_at
"""

UPDATE_SESSION_RESOLUTION_SQL = """
    UPDATE SpamVoteSessions
    SET status = ?,
        closed_at = ?,
        resolution_action = ?,
        resolution_action_status = ?,
        failure_error_code = ?
    WHERE vote_session_key = ?
"""

SELECT_VOTES_SQL = """
    SELECT voter_telegram_user_id, choice, voted_at
    FROM SpamVotes
    WHERE vote_session_key = ?
    ORDER BY voted_at, voter_telegram_user_id
"""
