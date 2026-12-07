import json
import unittest
from unittest.mock import AsyncMock, patch

from src.slices.debate_summary import assessment


class AssessmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_grade_is_tied_to_speakers_own_evidence_and_rubric(self):
        messages = [
            {"message_id": 1, "author_id": 10, "text": "Первый"},
            {"message_id": 2, "author_id": 20, "text": "Второй"},
            {"message_id": 3, "author_id": 10, "text": "Третий"},
        ]
        valid = dict(speaker=1, score=3, kind="ordinary", messages=[3], reason="Подсказал способ.")
        targets = {10: "Аня"}
        with patch.object(assessment, "get_chat_completion", new_callable=AsyncMock) as provider:
            provider.return_value = json.dumps([valid])
            self.assertEqual(await assessment.assess_debate(messages, targets), {10: (3, valid["reason"], (3,))})
            provider.return_value = json.dumps([{"speaker": 1, "messages": []}])
            self.assertEqual(await assessment.assess_debate(messages, targets), {})
            for changes in ({"score": 4}, {"kind": "proven_error"}, {"messages": [2]},
                            {"score": True}, {"speaker": 2}, {"reason": ""}):
                with self.subTest(changes=changes):
                    provider.return_value = json.dumps([{**valid, **changes}])
                    with self.assertRaises(assessment.OpenAIProviderError):
                        await assessment.assess_debate(messages, targets)
