import unittest

from analysis_poc.metrics import (
    cosine_similarity,
    same_different_error_rates,
    word_error_rate,
)


class MetricTests(unittest.TestCase):
    def test_cosine_similarity(self):
        self.assertAlmostEqual(cosine_similarity((1, 0), (2, 0)), 1.0)
        self.assertAlmostEqual(cosine_similarity((1, 0), (0, 1)), 0.0)

    def test_word_error_rate(self):
        self.assertEqual(word_error_rate("Go to base", "go to the base"), 1 / 3)
        self.assertEqual(word_error_rate("", "hello"), 1.0)

    def test_fixed_threshold_reports_both_error_types(self):
        result = same_different_error_rates(
            ((0.9, True), (0.6, True), (0.8, False), (0.1, False)), 0.7)
        self.assertEqual(result["false_accept_rate"], 0.5)
        self.assertEqual(result["false_reject_rate"], 0.5)

    def test_invalid_embeddings_and_scores_fail_closed(self):
        with self.assertRaises(ValueError):
            cosine_similarity((0,), (1,))
        with self.assertRaises(ValueError):
            same_different_error_rates(((1.2, True),), 0.5)


if __name__ == "__main__":
    unittest.main()
