import unittest

from analysis_poc.benchmark.run_speech_benchmark import _normalize_text


class BenchmarkTextNormalizationTests(unittest.TestCase):
    def test_editorial_annotations_are_not_scored_as_words(self):
        self.assertEqual(
            _normalize_text("Well, [disfluency] I heard <noise> it."),
            ["well", "i", "heard", "it"],
        )

    def test_ordinary_words_and_contractions_are_preserved(self):
        self.assertEqual(_normalize_text("I'm heading back!"), ["i'm", "heading", "back"])


if __name__ == "__main__":
    unittest.main()
