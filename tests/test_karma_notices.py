import unittest
from types import SimpleNamespace as NS
from src.handlers.conversation.message_context import reputation_confirmation_text, reputation_target_label

class KarmaNoticeTests(unittest.TestCase):
    def test_labels_and_actual_delta(self):
        self.assertEqual(reputation_target_label(NS(username='person', full_name='Name'), user_id=42), '@person')
        self.assertEqual(reputation_target_label(NS(full_name='Name'), user_id=42), 'Name')
        self.assertEqual(reputation_target_label(user_id=42), '42')
        for delta in (-2, -1, 1, 2, 25):
            result = NS(event=NS(outcome='karma_decremented' if delta < 0 else 'karma_incremented', karma_delta=delta, target_user_id=42), reputation=NS(karma=7))
            self.assertEqual(reputation_confirmation_text(result, '@person'), f'Карма @person изменена на {delta:+d}. Текущая карма: 7.')

    def test_rejections_and_duplicates_are_silent(self):
        for outcome in ('influence_rejected', 'duplicate_event'):
            self.assertIsNone(reputation_confirmation_text(NS(event=NS(outcome=outcome))))


class KarmaAdminLookupTests(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_admin_status_does_not_grant_exemption(self):
        from unittest.mock import AsyncMock, patch
        from src.handlers.conversation import messages
        message = NS(from_user=NS(id=42), reply_to_message=NS(), text='спасибо', chat=NS(id=-100))
        for status in (None, False, True):
            with patch.object(messages, 'try_is_user_admin', AsyncMock(return_value=status)):
                self.assertEqual(await messages._confirmed_karma_admin(message, object()), status is True)
