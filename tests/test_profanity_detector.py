import unittest

from src.slices.anti_spam.domain.profanity import assess_deterministic_profanity


class DeterministicProfanityDetectorTests(unittest.TestCase):
    def test_detects_direct_and_obfuscated_core_mat(self):
        direct = assess_deterministic_profanity("нахуй")
        obfuscated = assess_deterministic_profanity("б л я т ь")

        self.assertIsNotNone(direct)
        self.assertFalse(direct.obfuscated)
        self.assertEqual(direct.confidence, 1.0)
        self.assertIsNotNone(obfuscated)
        self.assertTrue(obfuscated.obfuscated)

    def test_avoids_common_benign_substrings(self):
        for text in ("учеба завтра", "курс рубля", "по требованию"):
            with self.subTest(text=text):
                self.assertIsNone(assess_deterministic_profanity(text))


if __name__ == "__main__":
    unittest.main()
