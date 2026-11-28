import tempfile
import unittest
from pathlib import Path

import numpy as np

from analysis_poc.benchmark.run_speech_benchmark import (
    Clip,
    _clean_enroll_pairs,
    _corpus_speakers,
    _eer_threshold,
    _pairs,
)
from analysis_poc.metrics import same_different_error_rates


class BenchmarkSelectionTests(unittest.TestCase):
    def test_full_corpus_speaker_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for speaker, chapter in (("100", "1001"), ("200", "2001")):
                directory = root / speaker / chapter
                directory.mkdir(parents=True)
                (directory / f"{speaker}-{chapter}-0001.flac").touch()
            self.assertEqual(_corpus_speakers(root), {"100", "200"})

    def test_pairs_use_cross_chapter_positives_and_balanced_classes(self):
        clips = []
        embeddings = {}
        for speaker_index, speaker in enumerate(("a", "b", "c", "d")):
            for clip_index in range(2):
                key = f"{speaker}{clip_index}"
                clips.append(Clip(
                    key=key,
                    speaker=speaker,
                    chapter=f"chapter-{clip_index}",
                    samples=np.zeros(16_000, dtype=np.float32),
                    transcript="",
                ))
                vector = np.zeros(4, dtype=np.float64)
                vector[speaker_index] = 1.0
                vector[clip_index] += 0.1
                embeddings[key] = vector.tolist()

        first = _pairs(clips, embeddings, seed=19)
        second = _pairs(clips, embeddings, seed=19)
        self.assertEqual(first, second)
        self.assertEqual(sum(is_same for _, is_same in first), 4)
        self.assertEqual(sum(not is_same for _, is_same in first), 4)

    def test_threshold_calibration_stays_in_valid_cosine_range_at_boundary(self):
        threshold, _ = _eer_threshold([(-1.0, True), (-1.0, False)])
        self.assertGreaterEqual(threshold, -1.0)
        self.assertLessEqual(threshold, 1.0)
        self.assertEqual(same_different_error_rates([(-1.0, True), (-1.0, False)], threshold)["same_pairs"], 1)

    def test_clean_enrollment_uses_distinct_degraded_query_clips(self):
        clips = []
        clean = {}
        impaired = {}
        for speaker, axis in (("a", 0), ("b", 1)):
            for clip_index in range(3):
                key = f"{speaker}{clip_index}"
                clips.append(Clip(
                    key=key,
                    speaker=speaker,
                    chapter=f"chapter-{clip_index}",
                    samples=np.zeros(16_000, dtype=np.float32),
                    transcript="",
                ))
                vector = np.zeros(3, dtype=np.float64)
                vector[axis] = 1.0
                clean[key] = vector.tolist()
                # Keep a speaker direction while perturbing the degraded query.
                vector[(axis + clip_index + 1) % 3] = 0.1
                impaired[key] = vector.tolist()

        trials = _clean_enroll_pairs(clips, clean, impaired, seed=7)
        self.assertEqual(sum(is_same for _, is_same in trials), 4)
        self.assertEqual(sum(not is_same for _, is_same in trials), 4)


if __name__ == "__main__":
    unittest.main()
