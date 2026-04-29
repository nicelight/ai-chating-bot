import unittest

from src.infrastructure.telegram.spam_voting import (
    answer_callback,
    answer_vote_accepted,
    answer_vote_changed,
    answer_vote_rejected,
    create_spam_vote_keyboard,
    make_spam_vote_callback_data,
    parse_spam_vote_callback_data,
)


SESSION_KEY = "telegram-group:-1001234567890:message:55:spam-vote"


class FakeCallbackError(Exception):
    pass


class FakeCallbackQuery:
    def __init__(self, *, error=None):
        self.error = error
        self.answers = []

    async def answer(self, **kwargs):
        self.answers.append(kwargs)
        if self.error is not None:
            raise self.error


class TelegramSpamVotingAdapterTests(unittest.IsolatedAsyncioTestCase):
    def test_keyboard_exposes_spam_and_not_spam_buttons(self):
        keyboard = create_spam_vote_keyboard(SESSION_KEY)

        row = keyboard.inline_keyboard[0]
        self.assertEqual([button.text for button in row], ["Спам", "Не спам"])
        self.assertEqual(
            [button.callback_data for button in row],
            [
                "spam_vote:spam:-1001234567890:55",
                "spam_vote:not_spam:-1001234567890:55",
            ],
        )

    def test_callback_data_roundtrips_to_vote_session_key_and_choice(self):
        data = make_spam_vote_callback_data(SESSION_KEY, "not_spam")

        payload = parse_spam_vote_callback_data(data)

        self.assertEqual(payload.vote_session_key, SESSION_KEY)
        self.assertEqual(payload.choice, "not_spam")
        self.assertEqual(payload.telegram_chat_id, -1001234567890)
        self.assertEqual(payload.telegram_message_id, 55)

    def test_callback_data_rejects_invalid_session_key(self):
        with self.assertRaises(ValueError):
            make_spam_vote_callback_data("bad-key", "spam")

    def test_callback_data_rejects_invalid_choice(self):
        with self.assertRaises(ValueError):
            make_spam_vote_callback_data(SESSION_KEY, "maybe")

    def test_parse_callback_data_rejects_invalid_payload(self):
        with self.assertRaises(ValueError):
            parse_spam_vote_callback_data("spam_vote:maybe:-1001234567890:55")

    async def test_answer_callback_calls_telegram_callback(self):
        callback = FakeCallbackQuery()

        result = await answer_callback(callback, "Done", show_alert=True)

        self.assertTrue(result.succeeded)
        self.assertEqual(result.status, "ok")
        self.assertEqual(callback.answers, [{"text": "Done", "show_alert": True}])

    async def test_answer_callback_maps_provider_failure(self):
        callback = FakeCallbackQuery(error=FakeCallbackError("callback expired"))

        result = await answer_callback(callback, "Done")

        self.assertFalse(result.succeeded)
        self.assertEqual(result.status, "failed_provider_error")
        self.assertIn("callback expired", result.error)

    async def test_vote_answer_helpers_use_expected_alert_modes(self):
        accepted = FakeCallbackQuery()
        changed = FakeCallbackQuery()
        rejected = FakeCallbackQuery()

        await answer_vote_accepted(accepted)
        await answer_vote_changed(changed)
        await answer_vote_rejected(rejected, "Нельзя голосовать за свое сообщение")

        self.assertEqual(
            accepted.answers,
            [{"text": "Голос принят", "show_alert": False}],
        )
        self.assertEqual(
            changed.answers,
            [{"text": "Голос обновлен", "show_alert": False}],
        )
        self.assertEqual(
            rejected.answers,
            [{"text": "Нельзя голосовать за свое сообщение", "show_alert": True}],
        )


if __name__ == "__main__":
    unittest.main()
