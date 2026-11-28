import csv
import tempfile
import unittest
from pathlib import Path

from analysis_poc.benchmark.common_voice_asr import select_items


class CommonVoiceSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "audios").mkdir()
        with (self.root / "ss-corpus-en.tsv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=[
                "client_id", "audio_file", "duration_ms", "transcription", "split",
            ], delimiter="\t")
            writer.writeheader()
            for index in range(4):
                name = f"sample-{index}.mp3"
                (self.root / "audios" / name).write_bytes(b"test")
                writer.writerow({
                    "client_id": f"sensitive-label-{index}",
                    "audio_file": name,
                    "duration_ms": 4_000,
                    "transcription": f"sample words {index}",
                    "split": "dev" if index < 3 else "test",
                })

    def tearDown(self):
        self.temp.cleanup()

    def test_selection_is_seeded_and_returns_no_contributor_id(self):
        first = select_items(self.root, split="dev", limit=2, seed=8)
        repeated = select_items(self.root, split="dev", limit=2, seed=8)
        self.assertEqual(first, repeated)
        self.assertEqual(len(first), 2)
        self.assertFalse(any(hasattr(item, "client_id") for item in first))
        self.assertTrue(all(item.key.startswith("cv_") for item in first))

    def test_split_and_duration_bounds_are_enforced(self):
        selected = select_items(self.root, split="test", limit=1, seed=1)
        self.assertEqual(len(selected), 1)
        with self.assertRaises(ValueError):
            select_items(self.root, split="unassigned", limit=1, seed=1)
        with self.assertRaises(ValueError):
            select_items(self.root, split="dev", limit=1, seed=1, min_duration_s=5)

    def test_unavailable_audio_is_rejected(self):
        (self.root / "audios" / "sample-0.mp3").unlink()
        with self.assertRaises(FileNotFoundError):
            select_items(self.root, split="dev", limit=3, seed=1)


if __name__ == "__main__":
    unittest.main()
