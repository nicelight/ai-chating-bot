import unittest
from datetime import datetime, timezone

from src.contracts import ParticipantReputation, TelegramUserActor
from src.slices.participant_reputation.application.reputation_service import (
    ManualKarmaAdjustmentCommand,
    ReactionThankYouCommand,
    ReputationEvent,
    ReplyThankYouCommand,
    process_manual_karma_adjustment,
    process_reaction_reputation,
    process_reaction_thumbs_up,
    process_reply_thanks,
)
from src.slices.participant_reputation.domain.reputation_policy import (
    build_reaction_reputation_event_key,
    build_reputation_event_key,
    is_thumbs_down_reaction_emoji,
    is_thumbs_up_reaction_emoji,
    is_thank_you_text,
    normalize_reputation_reaction_emoji,
    normalize_thank_you_text,
)


NOW = datetime(2026, 4, 29, 12, 0, tzinfo=timezone.utc)


class InMemoryReputationStore:
    def __init__(self):
        self.reputations = {}
        self.events = {}

    def has_reputation_event(self, event_key):
        return event_key in self.events

    def get_participant_reputation(self, telegram_user_id):
        return self.reputations.get(telegram_user_id)

    def save_participant_reputation(self, reputation):
        self.reputations[reputation.telegram_user_id] = reputation
        return reputation

    def save_reputation_event(self, event):
        self.events[event.event_key] = event


def make_command(**overrides):
    values = {
        "conversation_mode_active": True,
        "telegram_chat_id": -1001234567890,
        "telegram_message_id": 77,
        "actor_user_id": 42,
        "text": " Спасибо   большое!! ",
        "replied_message_id": 55,
        "replied_author_user_id": 7,
    }
    values.update(overrides)
    return ReplyThankYouCommand(**values)


def make_reaction_command(**overrides):
    values = {
        "conversation_mode_active": True,
        "telegram_chat_id": -1001234567890,
        "telegram_message_id": 55,
        "actor_user_id": 42,
        "target_author_user_id": 7,
        "emoji": "\U0001f44d",
        "actor_current_karma": 1,
    }
    values.update(overrides)
    return ReactionThankYouCommand(**values)


def make_manual_adjustment_command(**overrides):
    values = {
        "telegram_chat_id": -1001234567890,
        "telegram_message_id": 88,
        "actor_user_id": 42,
        "target_user_id": 7,
        "replied_message_id": 55,
        "karma_delta": 15,
    }
    values.update(overrides)
    return ManualKarmaAdjustmentCommand(**values)


class ReputationNormalizationTests(unittest.TestCase):
    def test_normalizes_dictionary_phrases(self):
        examples = {
            "Спасибо!": "спасибо",
            "  СПАСИБО   большое!! ": "спасибо большое",
            "Thank you.": "thank you",
            "спасибо🙏🙏": "спасибо",
            "спасибо 😊": "спасибо",
            "БЛАГОДАРЮ…": "благодарю",
            "ну спасибо конечно": "спасибо",
            "thanks!!! extra": "thanks",
            "это было супер, благодарю за помощь": "благодарю",
            "thank you, that helped": "thank you",
            "спасибо ❤️": "спасибо",
            "\U0001f44d": "thumbs_up",
            "\U0001f44d\ufe0f": "thumbs_up",
            "\U0001f44d\U0001f3fd": "thumbs_up",
        }

        for raw, expected in examples.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_thank_you_text(raw), expected)
                self.assertTrue(is_thank_you_text(raw))

    def test_rejects_long_newline_substring_and_unmatched_symbols(self):
        rejected = (
            "thank\nyou",
            "спасибо " + ("x" * 65),
            "неспасибо",
            "thankyou",
            "x" * 65,
        )

        for text in rejected:
            with self.subTest(text=text):
                self.assertFalse(is_thank_you_text(text))

    def test_builds_idempotent_event_key_from_chat_and_message(self):
        self.assertEqual(
            build_reputation_event_key(-1001234567890, 77),
            "telegram-group:-1001234567890:message:77:reputation-event",
        )
        with self.assertRaises(ValueError):
            build_reputation_event_key(-1001234567890, 0)

    def test_detects_thumbs_up_reaction_variants(self):
        for emoji in (
            "\U0001f44d",
            "\U0001f44d\ufe0f",
            "\U0001f44d\U0001f3fb",
            "\U0001f44d\U0001f3ff",
        ):
            with self.subTest(emoji=emoji):
                self.assertTrue(is_thumbs_up_reaction_emoji(emoji))

        for emoji in ("\U0001f44e", "\U0001f44d\U0001f3fbx", "thanks"):
            with self.subTest(emoji=emoji):
                self.assertFalse(is_thumbs_up_reaction_emoji(emoji))

    def test_detects_reputation_reaction_polarity(self):
        for emoji in ("\U0001f44e", "\U0001f44e\ufe0f", "\U0001f44e\U0001f3fd"):
            with self.subTest(emoji=emoji):
                self.assertTrue(is_thumbs_down_reaction_emoji(emoji))
                self.assertEqual(normalize_reputation_reaction_emoji(emoji), "thumbs_down")

        self.assertEqual(normalize_reputation_reaction_emoji("\U0001f44d"), "thumbs_up")
        self.assertIsNone(normalize_reputation_reaction_emoji("thanks"))

    def test_builds_reaction_event_key_without_conflicting_with_reply_thanks(self):
        self.assertEqual(
            build_reaction_reputation_event_key(-1001234567890, 55, 42),
            (
                "telegram-group:-1001234567890:message:55:"
                "reputation-event:reaction-thumbs-up:42"
            ),
        )
        self.assertNotEqual(
            build_reaction_reputation_event_key(-1001234567890, 55, 42),
            build_reputation_event_key(-1001234567890, 55),
        )
        self.assertEqual(
            build_reaction_reputation_event_key(
                -1001234567890,
                55,
                42,
                "thumbs_down",
            ),
            (
                "telegram-group:-1001234567890:message:55:"
                "reputation-event:reaction-thumbs-down:42"
            ),
        )


class ReputationApplicationTests(unittest.TestCase):
    def test_processes_reply_thanks_and_increments_target_global_karma(self):
        store = InMemoryReputationStore()

        result = process_reply_thanks(make_command(), store, now=NOW)

        self.assertTrue(result.processed)
        self.assertIsInstance(result.event, ReputationEvent)
        self.assertIsInstance(result.reputation, ParticipantReputation)
        self.assertEqual(result.reputation.telegram_user_id, 7)
        self.assertEqual(result.reputation.reputation_key, "telegram-user:7:reputation")
        self.assertEqual(result.reputation.karma, 1)
        self.assertEqual(result.reputation.source, "reply_thanks")
        self.assertEqual(result.reputation.last_event_id, result.event.id)
        self.assertEqual(len(store.events), 1)

        payload = result.event.to_payload()
        self.assertEqual(
            payload,
            {
                "id": "reputation-event:-1001234567890:77",
                "event_key": (
                    "telegram-group:-1001234567890:message:"
                    "77:reputation-event"
                ),
                "event_type": "reply_thanks_processed",
                "created_at": "2026-04-29T12:00:00+00:00",
                "telegram_chat_id": -1001234567890,
                "source_message_id": 77,
                "actor_user_id": 42,
                "target_user_id": 7,
                "normalized_text": "спасибо большое",
                "karma_delta": 1,
                "outcome": "karma_incremented",
                "replied_message_id": 55,
            },
        )

    def test_processes_reply_thumbs_up_message_as_thanks(self):
        store = InMemoryReputationStore()

        result = process_reply_thanks(
            make_command(text="\U0001f44d\U0001f3fd"),
            store,
            now=NOW,
        )

        self.assertTrue(result.processed)
        self.assertEqual(result.reputation.telegram_user_id, 7)
        self.assertEqual(result.reputation.karma, 1)
        self.assertEqual(result.event.event_type, "reply_thanks_processed")
        self.assertEqual(result.event.normalized_text, "thumbs_up")

    def test_duplicate_reply_message_emits_duplicate_event_without_increment(self):
        store = InMemoryReputationStore()

        first = process_reply_thanks(make_command(), store, now=NOW)
        second = process_reply_thanks(make_command(), store, now=NOW)

        self.assertEqual(first.reputation.karma, 1)
        self.assertEqual(second.event.outcome, "duplicate_event")
        self.assertEqual(second.event.karma_delta, 0)
        self.assertEqual(second.reputation.karma, 1)
        self.assertEqual(store.reputations[7].karma, 1)
        self.assertEqual(len(store.events), 1)

    def test_processes_thumbs_up_reaction_and_increments_target_karma(self):
        store = InMemoryReputationStore()

        result = process_reaction_thumbs_up(make_reaction_command(), store, now=NOW)

        self.assertTrue(result.processed)
        self.assertIsInstance(result.event, ReputationEvent)
        self.assertEqual(result.reputation.telegram_user_id, 7)
        self.assertEqual(result.reputation.karma, 1)
        self.assertEqual(result.reputation.source, "reply_thanks")
        self.assertEqual(result.event.event_type, "reaction_thumbs_up_processed")
        self.assertEqual(
            result.event.event_key,
            (
                "telegram-group:-1001234567890:message:55:"
                "reputation-event:reaction-thumbs-up:42"
            ),
        )

    def test_duplicate_thumbs_up_reaction_does_not_increment_twice(self):
        store = InMemoryReputationStore()

        first = process_reaction_thumbs_up(make_reaction_command(), store, now=NOW)
        duplicate = process_reaction_thumbs_up(make_reaction_command(), store, now=NOW)

        self.assertEqual(first.reputation.karma, 1)
        self.assertEqual(duplicate.event.outcome, "duplicate_event")
        self.assertEqual(duplicate.event.karma_delta, 0)
        self.assertEqual(duplicate.reputation.karma, 1)
        self.assertEqual(store.reputations[7].karma, 1)
        self.assertEqual(len(store.events), 1)

    def test_processes_thumbs_down_reaction_and_decrements_target_karma(self):
        store = InMemoryReputationStore()
        store.reputations[7] = ParticipantReputation(
            id="reputation:7",
            reputation_key="telegram-user:7:reputation",
            created_at=NOW,
            actor=TelegramUserActor(type="telegram_user", telegram_user_id=7),
            telegram_user_id=7,
            karma=2,
            source="reply_thanks",
        )

        result = process_reaction_reputation(
            make_reaction_command(emoji="\U0001f44e"),
            store,
            now=NOW,
        )
        duplicate = process_reaction_reputation(
            make_reaction_command(emoji="\U0001f44e"),
            store,
            now=NOW,
        )

        self.assertTrue(result.processed)
        self.assertEqual(result.reputation.karma, 1)
        self.assertEqual(result.event.event_type, "reaction_thumbs_down_processed")
        self.assertEqual(result.event.normalized_text, "thumbs_down")
        self.assertEqual(result.event.karma_delta, -1)
        self.assertEqual(result.event.outcome, "karma_decremented")
        self.assertEqual(duplicate.event.outcome, "duplicate_event")
        self.assertEqual(duplicate.event.karma_delta, 0)
        self.assertEqual(store.reputations[7].karma, 1)
        self.assertEqual(len(store.events), 1)

    def test_reaction_weight_depends_on_actor_karma_and_admin_context(self):
        cases = (
            (make_reaction_command(actor_current_karma=-1), False, None),
            (make_reaction_command(actor_current_karma=0), False, None),
            (make_reaction_command(actor_current_karma=0, emoji="\U0001f44e"), True, -1),
            (make_reaction_command(actor_current_karma=1), True, 1),
            (make_reaction_command(actor_current_karma=50, emoji="\U0001f44e"), True, -1),
            (make_reaction_command(actor_current_karma=51), True, 2),
            (make_reaction_command(actor_current_karma=51, emoji="\U0001f44e"), True, -2),
            (make_reaction_command(actor_current_karma=-5, actor_is_admin=True), True, 3),
            (
                make_reaction_command(
                    actor_current_karma=-5,
                    actor_is_admin=True,
                    emoji="\U0001f44e",
                ),
                True,
                -1,
            ),
            (make_reaction_command(actor_is_group_actor=True), True, 3),
        )

        for command, expected_processed, expected_delta in cases:
            with self.subTest(command=command):
                store = InMemoryReputationStore()
                result = process_reaction_reputation(command, store, now=NOW)

                self.assertEqual(result.processed, expected_processed)
                if expected_processed:
                    self.assertEqual(result.event.karma_delta, expected_delta)
                    self.assertEqual(store.reputations[7].karma, expected_delta)
                else:
                    self.assertEqual(store.reputations, {})
                    self.assertEqual(store.events, {})

    def test_self_reaction_from_concrete_user_is_ignored(self):
        store = InMemoryReputationStore()

        result = process_reaction_reputation(
            make_reaction_command(
                actor_user_id=7,
                target_author_user_id=7,
                actor_current_karma=100,
            ),
            store,
            now=NOW,
        )

        self.assertFalse(result.processed)
        self.assertEqual(store.reputations, {})
        self.assertEqual(store.events, {})

    def test_group_actor_pseudo_id_is_not_treated_as_concrete_self_reaction(self):
        store = InMemoryReputationStore()

        result = process_reaction_reputation(
            make_reaction_command(
                actor_user_id=7,
                target_author_user_id=7,
                actor_is_group_actor=True,
            ),
            store,
            now=NOW,
        )

        self.assertTrue(result.processed)
        self.assertEqual(result.event.karma_delta, 3)
        self.assertEqual(store.reputations[7].karma, 3)

    def test_manual_karma_adjustment_applies_signed_delta_and_is_idempotent(self):
        store = InMemoryReputationStore()

        first = process_manual_karma_adjustment(
            make_manual_adjustment_command(karma_delta=-15),
            store,
            now=NOW,
        )
        duplicate = process_manual_karma_adjustment(
            make_manual_adjustment_command(karma_delta=-15),
            store,
            now=NOW,
        )

        self.assertTrue(first.processed)
        self.assertEqual(first.event.event_type, "manual_karma_adjusted")
        self.assertEqual(first.event.event_key, (
            "telegram-group:-1001234567890:message:88:"
            "reputation-event:manual-karma-adjustment"
        ))
        self.assertEqual(first.event.source_message_id, 88)
        self.assertEqual(first.event.replied_message_id, 55)
        self.assertEqual(first.event.normalized_text, "manual_karma_adjustment:-15")
        self.assertEqual(first.event.karma_delta, -15)
        self.assertEqual(first.event.outcome, "karma_decremented")
        self.assertEqual(first.reputation.karma, -15)
        self.assertEqual(first.reputation.source, "manual_adjustment")
        self.assertEqual(duplicate.event.outcome, "duplicate_event")
        self.assertEqual(duplicate.event.karma_delta, 0)
        self.assertEqual(store.reputations[7].karma, -15)

    def test_manual_karma_adjustment_accepts_username_form_without_reply(self):
        store = InMemoryReputationStore()

        result = process_manual_karma_adjustment(
            make_manual_adjustment_command(replied_message_id=None, karma_delta=9),
            store,
            now=NOW,
        )

        self.assertTrue(result.processed)
        self.assertIsNone(result.event.replied_message_id)
        self.assertEqual(result.event.karma_delta, 9)
        self.assertEqual(result.event.outcome, "karma_incremented")
        self.assertEqual(store.reputations[7].karma, 9)

    def test_manual_karma_adjustment_rejects_zero_or_missing_target(self):
        for command in (
            make_manual_adjustment_command(karma_delta=0),
            make_manual_adjustment_command(target_user_id=None),
        ):
            with self.subTest(command=command):
                store = InMemoryReputationStore()
                result = process_manual_karma_adjustment(command, store, now=NOW)

                self.assertFalse(result.processed)
                self.assertEqual(store.reputations, {})
                self.assertEqual(store.events, {})

    def test_reaction_and_reply_events_on_same_message_do_not_conflict(self):
        store = InMemoryReputationStore()

        reaction = process_reaction_thumbs_up(make_reaction_command(), store, now=NOW)
        reply = process_reply_thanks(
            make_command(telegram_message_id=55, replied_author_user_id=7),
            store,
            now=NOW,
        )

        self.assertEqual(reaction.event.outcome, "karma_incremented")
        self.assertEqual(reply.event.outcome, "karma_incremented")
        self.assertEqual(store.reputations[7].karma, 2)
        self.assertEqual(len(store.events), 2)

    def test_increments_existing_reputation_without_group_scope(self):
        store = InMemoryReputationStore()
        store.reputations[7] = ParticipantReputation(
            id="reputation:7",
            reputation_key="telegram-user:7:reputation",
            created_at=NOW,
            actor=TelegramUserActor(type="telegram_user", telegram_user_id=7),
            telegram_user_id=7,
            karma=2,
            source="migration",
        )

        result = process_reply_thanks(make_command(telegram_chat_id=-222), store, now=NOW)

        self.assertEqual(result.reputation.karma, 3)
        self.assertEqual(result.reputation.reputation_key, "telegram-user:7:reputation")
        self.assertEqual(result.reputation.source, "reply_thanks")

    def test_allows_self_thanks(self):
        store = InMemoryReputationStore()

        result = process_reply_thanks(
            make_command(actor_user_id=42, replied_author_user_id=42),
            store,
            now=NOW,
        )

        self.assertEqual(result.reputation.telegram_user_id, 42)
        self.assertEqual(result.reputation.karma, 1)

    def test_skips_when_conversation_mode_is_inactive(self):
        store = InMemoryReputationStore()

        result = process_reply_thanks(
            make_command(conversation_mode_active=False),
            store,
            now=NOW,
        )

        self.assertFalse(result.processed)
        self.assertEqual(store.reputations, {})
        self.assertEqual(store.events, {})

    def test_skips_non_dictionary_text_and_non_user_replies(self):
        skipped_commands = (
            make_command(text="I appreciate this a lot"),
            make_command(replied_author_user_id=None),
            make_command(replied_author_user_id=0),
            make_command(replied_message_id=None),
        )

        for command in skipped_commands:
            with self.subTest(command=command):
                store = InMemoryReputationStore()
                result = process_reply_thanks(command, store, now=NOW)

                self.assertFalse(result.processed)
                self.assertEqual(store.reputations, {})
                self.assertEqual(store.events, {})


if __name__ == "__main__":
    unittest.main()
