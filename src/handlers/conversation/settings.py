"""Database helpers for conversation settings management."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import aiosqlite

from src.config import DATABASE_PATH
from src.contracts.telegram import (
    normalize_group_username as normalize_telegram_group_username,
    normalize_user_username,
)

from .constants import (
    DEFAULT_INACTIVITY_TIMEOUT,
    DEFAULT_MESSAGE_PERIOD,
    DEFAULT_REDIRECTION_GROUP,
    DEFAULT_REPLIES_CAP,
    DEFAULT_SPAM_AUTO_BAN_THRESHOLD,
    DEFAULT_SPAM_VOTE_THRESHOLD,
)

ASSISTANT_CALL_WINDOW = timedelta(hours=2)
LEGACY_DEFAULT_REDIRECTION_GROUP = DEFAULT_REDIRECTION_GROUP


def normalize_group_username(raw_value: str | None) -> str | None:
    """Normalize a Telegram group username to canonical '@name' form."""
    return normalize_telegram_group_username(raw_value)


def normalize_known_user_username(raw_value: str | None) -> str | None:
    """Normalize a Telegram user username to canonical '@name' form."""
    return normalize_user_username(raw_value)


async def remember_telegram_user(user: Any) -> None:
    """Remember a Telegram user's username for local admin commands."""
    user_id = getattr(user, "id", None)
    if not isinstance(user_id, int) or user_id < 1 or getattr(user, "is_bot", False):
        return
    username = normalize_known_user_username(getattr(user, "username", None))
    if username is None:
        return
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO Users (telegram_user_id, username)
            VALUES (?, ?)
            ON CONFLICT(telegram_user_id) DO UPDATE SET
                username = excluded.username
            """,
            (user_id, username),
        )
        await db.commit()


async def add_allowed_client_group(
    telegram_chat_id: int,
    *,
    title: str | None,
    username: str | None,
    added_by_user_id: int,
) -> None:
    """Allow the bot to serve one Telegram group."""
    normalized_username = normalize_group_username(username)
    cleaned_title = title.strip() if isinstance(title, str) and title.strip() else None
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AllowedClientGroups (
                telegram_chat_id,
                title,
                username,
                added_by_user_id,
                added_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(telegram_chat_id) DO UPDATE SET
                title = excluded.title,
                username = excluded.username,
                added_by_user_id = excluded.added_by_user_id,
                added_at = excluded.added_at
            """,
            (
                telegram_chat_id,
                cleaned_title,
                normalized_username,
                added_by_user_id,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        await db.commit()


async def is_client_group_allowed(telegram_chat_id: int) -> bool:
    """Return True when a Telegram group is owner-allowed for bot operation."""
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            cursor = await db.execute(
                """
                SELECT 1
                FROM AllowedClientGroups
                WHERE telegram_chat_id = ?
                LIMIT 1
                """,
                (telegram_chat_id,),
            )
            return await cursor.fetchone() is not None
    except aiosqlite.OperationalError as exc:
        if "no such table" in str(exc):
            return False
        raise


async def resolve_telegram_user_id_by_username(raw_username: str) -> int | None:
    """Resolve a username from locally stored bot data."""
    username = normalize_known_user_username(raw_username)
    if username is None:
        return None
    bare_username = username[1:]
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            """
            SELECT telegram_user_id
            FROM Users
            WHERE lower(ltrim(username, '@')) = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (bare_username,),
        )
        row = await cursor.fetchone()
        if row is not None:
            return int(row[0])

        cursor = await db.execute(
            """
            SELECT author_telegram_user_id
            FROM SpamReviews
            WHERE author_telegram_user_id IS NOT NULL
              AND author_username IS NOT NULL
              AND lower(ltrim(author_username, '@')) = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (bare_username,),
        )
        row = await cursor.fetchone()
        if row is not None:
            return int(row[0])
    return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_datetime(raw_value: Any) -> datetime | None:
    if raw_value is None or raw_value == "":
        return None
    if isinstance(raw_value, datetime):
        return _as_utc(raw_value)
    if isinstance(raw_value, str):
        try:
            parsed = datetime.fromisoformat(raw_value)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _next_calendar_day_start(now: datetime) -> datetime:
    utc_now = _as_utc(now)
    return (utc_now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def _current_calendar_day_start(now: datetime) -> datetime:
    return _as_utc(now).replace(hour=0, minute=0, second=0, microsecond=0)


def _isoformat(value: datetime | None) -> str | None:
    return _as_utc(value).isoformat() if value is not None else None


def _configured_redirection_group(raw_value: str | None) -> str | None:
    normalized = normalize_group_username(raw_value)
    if normalized == LEGACY_DEFAULT_REDIRECTION_GROUP:
        return None
    return normalized


def _assistant_call_limit_response(
    *,
    allowed: bool,
    did_record: bool,
    assistant_call_count: int,
    lockout_until: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    is_locked_out = _is_future_datetime(lockout_until, now)
    window_started_at = max(
        _as_utc(now) - ASSISTANT_CALL_WINDOW,
        _current_calendar_day_start(now),
    )
    return {
        "allowed": allowed,
        "did_record": did_record,
        "is_locked_out": is_locked_out,
        "assistant_call_count": assistant_call_count,
        "window_started_at": window_started_at,
        "window_expires_at": _as_utc(now),
        "lockout_until": lockout_until if is_locked_out else None,
    }


def _is_future_datetime(value: datetime | None, now: datetime) -> bool:
    if value is None:
        return False
    try:
        return value > now
    except TypeError:
        return value.replace(tzinfo=None) > now.replace(tzinfo=None)


def _validate_assistant_call_limit_args(max_calls: int) -> None:
    if max_calls < 1:
        raise ValueError("max_calls must be at least 1")


async def _cleanup_previous_day_assistant_call_limits(
    db: aiosqlite.Connection,
    now: datetime,
) -> None:
    await db.execute(
        "DELETE FROM AssistantCallLimits WHERE created_at < ?",
        (_isoformat(_current_calendar_day_start(now)),),
    )


async def _begin_rate_limit_transaction(db: aiosqlite.Connection) -> None:
    await db.execute("PRAGMA busy_timeout = 5000")
    await db.execute("BEGIN IMMEDIATE")


async def _active_assistant_call_lockout(
    db: aiosqlite.Connection,
    group_id: int,
    telegram_user_id: int,
    now: datetime,
) -> datetime | None:
    cursor = await db.execute(
        """
        SELECT lockout_until
        FROM AssistantCallLimits
        WHERE group_id = ?
            AND telegram_user_id = ?
            AND lockout_until IS NOT NULL
        ORDER BY lockout_until DESC
        LIMIT 1
        """,
        (group_id, telegram_user_id),
    )
    row = await cursor.fetchone()
    lockout_until = _parse_datetime(row[0]) if row else None
    return lockout_until if _is_future_datetime(lockout_until, now) else None


async def _recent_assistant_call_count(
    db: aiosqlite.Connection,
    group_id: int,
    telegram_user_id: int,
    now: datetime,
) -> int:
    window_start = max(
        now - ASSISTANT_CALL_WINDOW,
        _current_calendar_day_start(now),
    )
    cursor = await db.execute(
        """
        SELECT COUNT(*)
        FROM AssistantCallLimits
        WHERE group_id = ?
            AND telegram_user_id = ?
            AND lockout_until IS NULL
            AND created_at >= ?
        """,
        (group_id, telegram_user_id, _isoformat(window_start)),
    )
    row = await cursor.fetchone()
    return int(row[0] or 0) if row else 0


async def _create_assistant_call_lockout(
    db: aiosqlite.Connection,
    group_id: int,
    telegram_user_id: int,
    now: datetime,
) -> datetime:
    lockout_until = _next_calendar_day_start(now)
    await db.execute(
        """
        INSERT INTO AssistantCallLimits (
            group_id,
            telegram_user_id,
            call_type,
            created_at,
            lockout_until
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            group_id,
            telegram_user_id,
            "lockout",
            _isoformat(now),
            _isoformat(lockout_until),
        ),
    )
    return lockout_until


async def get_or_create_group(chat_id: int) -> int:
    """Get the group's internal ID, creating it if absent."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute("SELECT id FROM Groups WHERE telegram_chat_id = ?", (chat_id,))
        row = await cursor.fetchone()
        if row:
            return row[0]

        cursor = await db.execute("INSERT INTO Groups (telegram_chat_id) VALUES (?)", (chat_id,))
        await db.commit()
        return cursor.lastrowid


async def set_conversation_status(group_id: int, is_active: bool) -> None:
    """Enable or disable conversation mode for a group."""
    is_active_flag = 1 if is_active else 0
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, is_active, message_count)
            VALUES (?, ?, ?)
            ON CONFLICT(group_id)
            DO UPDATE SET is_active = excluded.is_active, message_count = excluded.message_count
            """,
            (group_id, is_active_flag, 0),
        )
        await db.execute(
            "UPDATE Groups SET is_conversation_active = ? WHERE id = ?",
            (is_active_flag, group_id),
        )
        await db.commit()


async def set_multi_agent_enabled(group_id: int, enabled: bool) -> None:
    """Persist whether explicit assistant calls compare two providers."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, multi_agent_enabled)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET multi_agent_enabled = excluded.multi_agent_enabled
            """,
            (group_id, int(enabled)),
        )
        await db.commit()


async def set_role(group_id: int, role: str) -> None:
    """Persist a custom role/persona for the group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, role)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET role = excluded.role
            """,
            (group_id, role),
        )
        await db.commit()


async def set_goal(group_id: int, goal: str) -> None:
    """Persist a goal for the group conversation."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, goal)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET goal = excluded.goal
            """,
            (group_id, goal),
        )
        await db.commit()


async def set_message_period(group_id: int, message_period: int) -> None:
    """Configure how many messages must pass before the bot may respond."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, message_period)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET message_period = excluded.message_period
            """,
            (group_id, message_period),
        )
        await db.commit()


async def set_inactivity_timeout(group_id: int, timeout_seconds: int) -> None:
    """Configure inactivity timeout for proactive responses."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, inactivity_timeout)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET inactivity_timeout = excluded.inactivity_timeout
            """,
            (group_id, timeout_seconds),
        )
        await db.commit()


async def set_replies_cap(group_id: int, replies_cap: int) -> None:
    """Configure maximum direct replies per user in local history."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, replies_cap)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET replies_cap = excluded.replies_cap
            """,
            (group_id, replies_cap),
        )
        await db.commit()


async def set_redirection_group(group_id: int, redirection_group: str | None) -> None:
    """Persist canonical redirection group username."""
    if redirection_group is None:
        normalized = None
    else:
        normalized = normalize_group_username(redirection_group)
        if normalized is None:
            return
        if normalized == LEGACY_DEFAULT_REDIRECTION_GROUP:
            normalized = None
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, redirection_group)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET redirection_group = excluded.redirection_group
            """,
            (group_id, normalized),
        )
        await db.commit()


async def set_auto_ban_report_enabled(group_id: int, enabled: bool) -> None:
    """Configure whether automatic ban reports are posted to the group chat."""
    enabled_flag = 1 if enabled else 0
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, auto_ban_report_enabled)
            VALUES (?, ?)
            ON CONFLICT(group_id)
            DO UPDATE SET auto_ban_report_enabled = excluded.auto_ban_report_enabled
            """,
            (group_id, enabled_flag),
        )
        await db.commit()


async def set_spam_vote_threshold(group_id: int, threshold: float) -> None:
    """Configure the spam probability that starts community voting."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, spam_vote_threshold)
            VALUES (?, ?)
            ON CONFLICT(group_id)
            DO UPDATE SET spam_vote_threshold = excluded.spam_vote_threshold
            """,
            (group_id, threshold),
        )
        await db.commit()


async def set_spam_auto_ban_threshold(group_id: int, threshold: float) -> None:
    """Configure the spam probability that triggers automatic banning."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, spam_auto_ban_threshold)
            VALUES (?, ?)
            ON CONFLICT(group_id)
            DO UPDATE SET spam_auto_ban_threshold = excluded.spam_auto_ban_threshold
            """,
            (group_id, threshold),
        )
        await db.commit()


async def set_moderation_rules_message_url(group_id: int, rules_url: str | None) -> None:
    """Persist an optional Telegram message URL for group rules."""
    cleaned_url = rules_url.strip() if isinstance(rules_url, str) else None
    if cleaned_url == "":
        cleaned_url = None
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, moderation_rules_message_url)
            VALUES (?, ?)
            ON CONFLICT(group_id)
            DO UPDATE SET moderation_rules_message_url = excluded.moderation_rules_message_url
            """,
            (group_id, cleaned_url),
        )
        await db.commit()


async def set_moderation_censure_enabled(group_id: int, enabled: bool) -> None:
    """Configure whether profanity moderation actions are enabled."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO AiConversationSettings (group_id, moderation_censure_enabled)
            VALUES (?, ?)
            ON CONFLICT(group_id)
            DO UPDATE SET moderation_censure_enabled = excluded.moderation_censure_enabled
            """,
            (group_id, 1 if enabled else 0),
        )
        await db.commit()


async def get_configured_redirection_group(group_id: int) -> str | None:
    """Return the configured redirection group, or None when it is not configured."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT redirection_group FROM AiConversationSettings WHERE group_id = ?",
            (group_id,),
        )
        row = await cursor.fetchone()

    return _configured_redirection_group(row[0] if row else None)


async def check_assistant_call_allowed(
    group_id: int,
    telegram_user_id: int,
    *,
    max_calls: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Check whether a user may receive another assistant call in the current window."""
    _validate_assistant_call_limit_args(max_calls)
    current_time = _as_utc(now or _now())
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await _begin_rate_limit_transaction(db)
        try:
            await _cleanup_previous_day_assistant_call_limits(db, current_time)
            lockout_until = await _active_assistant_call_lockout(
                db,
                group_id,
                telegram_user_id,
                current_time,
            )
            assistant_call_count = await _recent_assistant_call_count(
                db,
                group_id,
                telegram_user_id,
                current_time,
            )
            if lockout_until is not None:
                await db.commit()
                return _assistant_call_limit_response(
                    allowed=False,
                    did_record=False,
                    assistant_call_count=assistant_call_count,
                    lockout_until=lockout_until,
                    now=current_time,
                )

            if assistant_call_count >= max_calls:
                lockout_until = await _create_assistant_call_lockout(
                    db,
                    group_id,
                    telegram_user_id,
                    current_time,
                )
                await db.commit()
                return _assistant_call_limit_response(
                    allowed=False,
                    did_record=False,
                    assistant_call_count=assistant_call_count,
                    lockout_until=lockout_until,
                    now=current_time,
                )

            await db.commit()
            return _assistant_call_limit_response(
                allowed=True,
                did_record=False,
                assistant_call_count=assistant_call_count,
                lockout_until=None,
                now=current_time,
            )
        except Exception:
            await db.rollback()
            raise


async def record_assistant_call(
    group_id: int,
    telegram_user_id: int,
    *,
    max_calls: int,
    call_type: str = "assistant_call",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record a counted assistant call and lock the user out after the cap is reached."""
    _validate_assistant_call_limit_args(max_calls)
    current_time = _as_utc(now or _now())
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await _begin_rate_limit_transaction(db)
        try:
            await _cleanup_previous_day_assistant_call_limits(db, current_time)
            lockout_until = await _active_assistant_call_lockout(
                db,
                group_id,
                telegram_user_id,
                current_time,
            )
            assistant_call_count = await _recent_assistant_call_count(
                db,
                group_id,
                telegram_user_id,
                current_time,
            )
            if lockout_until is not None:
                await db.commit()
                return _assistant_call_limit_response(
                    allowed=False,
                    did_record=False,
                    assistant_call_count=assistant_call_count,
                    lockout_until=lockout_until,
                    now=current_time,
                )

            if assistant_call_count >= max_calls:
                lockout_until = await _create_assistant_call_lockout(
                    db,
                    group_id,
                    telegram_user_id,
                    current_time,
                )
                await db.commit()
                return _assistant_call_limit_response(
                    allowed=False,
                    did_record=False,
                    assistant_call_count=assistant_call_count,
                    lockout_until=lockout_until,
                    now=current_time,
                )

            await db.execute(
                """
                INSERT INTO AssistantCallLimits (
                    group_id,
                    telegram_user_id,
                    call_type,
                    created_at,
                    lockout_until
                )
                VALUES (?, ?, ?, ?, NULL)
                """,
                (
                    group_id,
                    telegram_user_id,
                    call_type,
                    _isoformat(current_time),
                ),
            )
            assistant_call_count += 1
            await db.commit()
            return _assistant_call_limit_response(
                allowed=True,
                did_record=True,
                assistant_call_count=assistant_call_count,
                lockout_until=None,
                now=current_time,
            )
        except Exception:
            await db.rollback()
            raise


async def get_conversation_settings(group_id: int) -> dict[str, Any]:
    """Fetch conversation settings for a group with environment defaults."""
    defaults = {
        "is_active": False,
        "message_count": 0,
        "message_period": DEFAULT_MESSAGE_PERIOD,
        "inactivity_timeout": DEFAULT_INACTIVITY_TIMEOUT,
        "last_message_time": None,
        "replies_cap": DEFAULT_REPLIES_CAP,
        "redirection_group": None,
        "auto_ban_report_enabled": True,
        "spam_vote_threshold": DEFAULT_SPAM_VOTE_THRESHOLD,
        "spam_auto_ban_threshold": DEFAULT_SPAM_AUTO_BAN_THRESHOLD,
        "moderation_censure_enabled": True,
        "moderation_rules_message_url": None,
        "multi_agent_enabled": False,
    }

    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            """
            SELECT
                acs.is_active,
                acs.message_count,
                acs.message_period,
                acs.inactivity_timeout,
                acs.last_message_time,
                acs.replies_cap,
                acs.redirection_group,
                acs.auto_ban_report_enabled,
                acs.spam_vote_threshold,
                acs.spam_auto_ban_threshold,
                acs.moderation_censure_enabled,
                acs.moderation_rules_message_url,
                g.is_conversation_active,
                acs.multi_agent_enabled
            FROM Groups AS g
            LEFT JOIN AiConversationSettings AS acs ON acs.group_id = g.id
            WHERE g.id = ?
            """,
            (group_id,),
        )
        row = await cursor.fetchone()

    if not row:
        return defaults

    (
        stored_is_active,
        stored_message_count,
        stored_period,
        stored_timeout,
        last_message_time_raw,
        stored_replies_cap,
        stored_redirection_group,
        stored_auto_ban_report_enabled,
        stored_spam_vote_threshold,
        stored_spam_auto_ban_threshold,
        stored_moderation_censure_enabled,
        stored_moderation_rules_message_url,
        group_flag,
        stored_multi_agent_enabled,
    ) = row
    is_active_value = stored_is_active if stored_is_active is not None else group_flag
    is_active = bool(is_active_value)

    if last_message_time_raw:
        try:
            last_message_time = datetime.fromisoformat(last_message_time_raw)
        except ValueError:
            last_message_time = None
    else:
        last_message_time = None

    message_period = stored_period if stored_period and stored_period > 0 else DEFAULT_MESSAGE_PERIOD
    inactivity_timeout = stored_timeout if stored_timeout and stored_timeout > 0 else DEFAULT_INACTIVITY_TIMEOUT
    message_count_value = stored_message_count if stored_message_count is not None else 0
    replies_cap = stored_replies_cap if stored_replies_cap and stored_replies_cap > 0 else DEFAULT_REPLIES_CAP
    redirection_group = _configured_redirection_group(stored_redirection_group)
    auto_ban_report_enabled = (
        True if stored_auto_ban_report_enabled is None else bool(stored_auto_ban_report_enabled)
    )
    spam_vote_threshold = (
        stored_spam_vote_threshold
        if stored_spam_vote_threshold is not None
        else DEFAULT_SPAM_VOTE_THRESHOLD
    )
    spam_auto_ban_threshold = (
        stored_spam_auto_ban_threshold
        if stored_spam_auto_ban_threshold is not None
        else DEFAULT_SPAM_AUTO_BAN_THRESHOLD
    )
    moderation_censure_enabled = (
        True
        if stored_moderation_censure_enabled is None
        else bool(stored_moderation_censure_enabled)
    )

    return {
        "is_active": is_active,
        "message_count": message_count_value,
        "message_period": message_period,
        "inactivity_timeout": inactivity_timeout,
        "last_message_time": last_message_time,
        "replies_cap": replies_cap,
        "redirection_group": redirection_group,
        "auto_ban_report_enabled": auto_ban_report_enabled,
        "spam_vote_threshold": spam_vote_threshold,
        "spam_auto_ban_threshold": spam_auto_ban_threshold,
        "moderation_censure_enabled": moderation_censure_enabled,
        "moderation_rules_message_url": stored_moderation_rules_message_url,
        "multi_agent_enabled": bool(stored_multi_agent_enabled),
    }


async def get_role_and_goal(group_id: int) -> tuple[str, str]:
    """Return stored role and goal for the group with sensible defaults."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT role, goal FROM AiConversationSettings WHERE group_id = ?",
            (group_id,),
        )
        row = await cursor.fetchone()

    default_role = "You are a helpful assistant."
    role_value = row[0] if row and row[0] else default_role
    goal_value = row[1] if row and row[1] else ""
    return role_value, goal_value


async def update_message_counter_and_time(group_id: int) -> None:
    """Increment the message counter and update last-message timestamp."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            UPDATE AiConversationSettings
            SET message_count = message_count + 1, last_message_time = ?
            WHERE group_id = ?
            """,
            (datetime.now(), group_id),
        )
        await db.commit()


async def reset_message_counter(group_id: int) -> None:
    """Reset the message counter for a group."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "UPDATE AiConversationSettings SET message_count = 0 WHERE group_id = ?",
            (group_id,),
        )
        await db.commit()


async def is_global_redirection_group_chat(chat_username: str | None) -> bool:
    """Return True when this chat is configured as redirection group in any group settings."""
    normalized = normalize_group_username(chat_username)
    if not normalized:
        return False

    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            """
            SELECT 1
            FROM AiConversationSettings
            WHERE redirection_group IS NOT NULL
                AND LOWER(redirection_group) = ?
            LIMIT 1
            """,
            (normalized,),
        )
        return await cursor.fetchone() is not None
