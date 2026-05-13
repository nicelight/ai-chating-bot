from __future__ import annotations

from datetime import datetime

import aiosqlite

from src.config import DATABASE_PATH
from src.contracts import (
    ProfanityAssessment,
    SpamClassifierReview,
    SpamReview,
    SpamReviewAuthor,
    SpamReviewEligibility,
    TelegramGroupOwner,
    TelegramMessageRef,
)


class SpamReviewRepository:
    def __init__(self, database_path: str | None = None) -> None:
        self.database_path = database_path or DATABASE_PATH

    async def save_review(self, review: SpamReview) -> SpamReview:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                INSERT INTO SpamReviews (
                    id,
                    review_key,
                    created_at,
                    owner_type,
                    owner_telegram_chat_id,
                    owner_title,
                    target_telegram_chat_id,
                    target_telegram_message_id,
                    target_voting_message_id,
                    author_telegram_user_id,
                    author_username,
                    author_full_name,
                    author_display_name,
                    author_sender_chat_id,
                    author_karma_at_review,
                    message_text,
                    eligibility_conversation_mode_active,
                    eligibility_is_admin,
                    eligibility_is_bot,
                    eligibility_karma_gate,
                    eligibility_checked,
                    eligibility_high_risk_signals,
                    classifier_provider,
                    classifier_model,
                    classifier_fallback_to_primary_model,
                    spam_probability,
                    confidence,
                    category,
                    short_reason,
                    profanity_present,
                    profanity_obfuscated,
                    profanity_severity,
                    profanity_confidence,
                    verdict,
                    recommended_action,
                    action_status,
                    profanity_recommended_action,
                    profanity_action_status,
                    profanity_action_event_key,
                    profanity_reputation_event_key,
                    classifier_failure_error_code,
                    audit_retention_until
                )
                VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(review_key) DO UPDATE SET
                    target_voting_message_id = excluded.target_voting_message_id,
                    author_username = excluded.author_username,
                    author_full_name = excluded.author_full_name,
                    author_display_name = excluded.author_display_name,
                    author_sender_chat_id = excluded.author_sender_chat_id,
                    author_karma_at_review = excluded.author_karma_at_review,
                    message_text = excluded.message_text,
                    eligibility_conversation_mode_active =
                        excluded.eligibility_conversation_mode_active,
                    eligibility_is_admin = excluded.eligibility_is_admin,
                    eligibility_is_bot = excluded.eligibility_is_bot,
                    eligibility_karma_gate = excluded.eligibility_karma_gate,
                    eligibility_checked = excluded.eligibility_checked,
                    eligibility_high_risk_signals =
                        excluded.eligibility_high_risk_signals,
                    classifier_provider = excluded.classifier_provider,
                    classifier_model = excluded.classifier_model,
                    classifier_fallback_to_primary_model =
                        excluded.classifier_fallback_to_primary_model,
                    spam_probability = excluded.spam_probability,
                    confidence = excluded.confidence,
                    category = excluded.category,
                    short_reason = excluded.short_reason,
                    profanity_present = excluded.profanity_present,
                    profanity_obfuscated = excluded.profanity_obfuscated,
                    profanity_severity = excluded.profanity_severity,
                    profanity_confidence = excluded.profanity_confidence,
                    verdict = excluded.verdict,
                    recommended_action = excluded.recommended_action,
                    action_status = excluded.action_status,
                    profanity_recommended_action =
                        excluded.profanity_recommended_action,
                    profanity_action_status = excluded.profanity_action_status,
                    profanity_action_event_key = excluded.profanity_action_event_key,
                    profanity_reputation_event_key =
                        excluded.profanity_reputation_event_key,
                    classifier_failure_error_code =
                        excluded.classifier_failure_error_code,
                    audit_retention_until = excluded.audit_retention_until
                """,
                _review_values(review),
            )
            await db.commit()
        saved = await self.get_review(review.review_key)
        if saved is None:
            raise RuntimeError("spam review was not saved")
        return saved

    async def get_review(self, review_key: str) -> SpamReview | None:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                """
                SELECT
                    id,
                    review_key,
                    created_at,
                    owner_type,
                    owner_telegram_chat_id,
                    owner_title,
                    target_telegram_chat_id,
                    target_telegram_message_id,
                    target_voting_message_id,
                    author_telegram_user_id,
                    author_username,
                    author_full_name,
                    author_display_name,
                    author_sender_chat_id,
                    author_karma_at_review,
                    message_text,
                    eligibility_conversation_mode_active,
                    eligibility_is_admin,
                    eligibility_is_bot,
                    eligibility_karma_gate,
                    eligibility_checked,
                    eligibility_high_risk_signals,
                    classifier_provider,
                    classifier_model,
                    classifier_fallback_to_primary_model,
                    spam_probability,
                    confidence,
                    category,
                    short_reason,
                    profanity_present,
                    profanity_obfuscated,
                    profanity_severity,
                    profanity_confidence,
                    verdict,
                    recommended_action,
                    action_status,
                    profanity_recommended_action,
                    profanity_action_status,
                    profanity_action_event_key,
                    profanity_reputation_event_key,
                    classifier_failure_error_code,
                    audit_retention_until
                FROM SpamReviews
                WHERE review_key = ?
                """,
                (review_key,),
            )
            row = await cursor.fetchone()
        return _review_from_row(row) if row else None

    async def record_missing_permission_failure(self, review_key: str) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute(
                """
                UPDATE SpamReviews
                SET recommended_action = ?,
                    action_status = ?
                WHERE review_key = ?
                """,
                (
                    "warn_missing_permissions",
                    "failed_missing_permissions",
                    review_key,
                ),
            )
            await db.commit()

    async def delete_reviews_due_for_audit_retention(
        self, now: datetime
    ) -> int:
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                "DELETE FROM SpamReviews WHERE audit_retention_until <= ?",
                (_format_datetime(now),),
            )
            await db.commit()
            return cursor.rowcount


def _review_values(review: SpamReview) -> tuple[object, ...]:
    high_risk_signals = review.eligibility.high_risk_signals
    return (
        review.id,
        review.review_key,
        _format_datetime(review.created_at),
        review.owner.type,
        review.owner.telegram_chat_id,
        review.owner.title,
        review.target_message.telegram_chat_id,
        review.target_message.telegram_message_id,
        review.target_message.voting_message_id,
        review.author.telegram_user_id,
        review.author.username,
        review.author.full_name,
        review.author.display_name,
        review.author.sender_chat_id,
        review.author.karma_at_review,
        review.message_text,
        _to_db_bool(review.eligibility.conversation_mode_active),
        _to_db_bool(review.eligibility.is_admin),
        _to_db_bool(review.eligibility.is_bot),
        review.eligibility.karma_gate,
        _to_db_bool(review.eligibility.checked),
        "|".join(high_risk_signals) if high_risk_signals else None,
        review.classifier.provider if review.classifier else None,
        review.classifier.model if review.classifier else None,
        (
            _to_db_bool(review.classifier.fallback_to_primary_model)
            if review.classifier
            and review.classifier.fallback_to_primary_model is not None
            else None
        ),
        review.spam_probability,
        review.confidence,
        review.category,
        review.short_reason,
        _to_db_bool(review.profanity.present) if review.profanity else None,
        _to_db_bool(review.profanity.obfuscated) if review.profanity else None,
        review.profanity.severity if review.profanity else None,
        review.profanity.confidence if review.profanity else None,
        review.verdict,
        review.recommended_action,
        review.action_status,
        review.profanity_recommended_action,
        review.profanity_action_status,
        review.profanity_action_event_key,
        review.profanity_reputation_event_key,
        review.classifier_failure_error_code,
        _format_datetime(review.audit_retention_until),
    )


def _review_from_row(row: tuple[object, ...]) -> SpamReview:
    classifier = None
    if row[22] is not None and row[23] is not None:
        classifier = SpamClassifierReview(
            provider=str(row[22]),
            model=str(row[23]),
            fallback_to_primary_model=_optional_bool(row[24]),
        )

    profanity = None
    if row[29] is not None and row[30] is not None and row[31] is not None and row[32] is not None:
        profanity = ProfanityAssessment(
            present=bool(row[29]),
            obfuscated=bool(row[30]),
            severity=str(row[31]),
            confidence=float(row[32]),
        )

    return SpamReview(
        id=str(row[0]),
        review_key=str(row[1]),
        created_at=_parse_datetime(row[2]),
        owner=TelegramGroupOwner(
            type="telegram_group",
            telegram_chat_id=int(row[4]),
            title=str(row[5]) if row[5] is not None else None,
        ),
        target_message=TelegramMessageRef(
            telegram_chat_id=int(row[6]),
            telegram_message_id=int(row[7]),
            voting_message_id=int(row[8]) if row[8] is not None else None,
        ),
        author=SpamReviewAuthor(
            telegram_user_id=int(row[9]) if row[9] is not None else None,
            username=str(row[10]) if row[10] is not None else None,
            full_name=str(row[11]) if row[11] is not None else None,
            display_name=str(row[12]),
            sender_chat_id=int(row[13]) if row[13] is not None else None,
            karma_at_review=int(row[14]) if row[14] is not None else None,
        ),
        message_text=str(row[15]),
        eligibility=SpamReviewEligibility(
            conversation_mode_active=bool(row[16]),
            is_admin=bool(row[17]),
            is_bot=bool(row[18]),
            karma_gate=str(row[19]),
            checked=bool(row[20]),
            high_risk_signals=_split_optional_tuple(row[21]),
        ),
        classifier=classifier,
        spam_probability=float(row[25]) if row[25] is not None else None,
        confidence=float(row[26]) if row[26] is not None else None,
        category=str(row[27]) if row[27] is not None else None,
        short_reason=str(row[28]) if row[28] is not None else None,
        profanity=profanity,
        verdict=str(row[33]),
        recommended_action=str(row[34]),
        action_status=str(row[35]) if row[35] is not None else None,
        profanity_recommended_action=str(row[36]) if row[36] is not None else None,
        profanity_action_status=str(row[37]) if row[37] is not None else None,
        profanity_action_event_key=str(row[38]) if row[38] is not None else None,
        profanity_reputation_event_key=str(row[39]) if row[39] is not None else None,
        classifier_failure_error_code=str(row[40]) if row[40] is not None else None,
        audit_retention_until=_parse_datetime(row[41]),
    )


def _to_db_bool(value: bool) -> int:
    return 1 if value else 0


def _optional_bool(value: object) -> bool | None:
    return bool(value) if value is not None else None


def _split_optional_tuple(value: object) -> tuple[str, ...] | None:
    if value is None:
        return None
    text = str(value)
    return tuple(part for part in text.split("|") if part)


def _format_datetime(value: datetime) -> str:
    return value.isoformat()


def _parse_datetime(value: object) -> datetime:
    return datetime.fromisoformat(str(value))
