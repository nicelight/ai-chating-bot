import json
import unittest
from unittest.mock import AsyncMock, patch
from src.slices.daily_quiz.application import question_generator as g
from src.infrastructure.openai_api import OpenAIProviderError
from src.infrastructure.telegram.quiz import create_quiz_keyboard, quiz_session_key, parse_quiz_callback_data
from src.slices.daily_quiz.domain import DailyQuizQuestion

class CompactQuizTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_payloads(self):
        base = dict(question='Что следует?', options=['Первое', 'Второе'], correct_option_index=1, knowledge_text='Причина. Следствие.')
        for n in (2, 3):
            data = dict(base, options=['Первое', 'Второе', 'Третье'][:n], correct_option_index=n-1)
            with patch.object(g, 'get_chat_completion', AsyncMock(return_value=json.dumps(data))):
                self.assertEqual(len((await g.generate_daily_quiz_question()).options), n)
        invalid = [dict(options=['A'] * n) for n in (0, 1, 4, 5, 6)]
        invalid += [dict(correct_option_index=v) for v in (True, '1', 1.2, -1, 2)]
        invalid += [dict(options=v) for v in ('AB', {}, ['A', ' a '], ['A', ''])] + [dict(question='x'*301), dict(options=['x'*81, 'B']), dict(knowledge_text='Один. Два. Три.'), dict(knowledge_text=None)]
        for change in invalid:
            with self.subTest(change=change), patch.object(g, 'get_chat_completion', AsyncMock(return_value=json.dumps(dict(base, **change)))):
                with self.assertRaises(OpenAIProviderError):
                    await g.generate_daily_quiz_question()

    def test_legacy_and_new_keyboards(self):
        key = quiz_session_key(-123, 42)
        for n in (2, 3, 4, 5):
            q = DailyQuizQuestion('Q', tuple(str(i) for i in range(n)), n-1, 'Explanation')
            buttons = create_quiz_keyboard(key, len(q.options)).inline_keyboard[0]
            self.assertEqual(len(buttons), n)
            self.assertEqual(parse_quiz_callback_data(buttons[-1].callback_data).choice_index, n-1)
