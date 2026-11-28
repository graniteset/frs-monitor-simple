import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from analysis_poc.benchmark.prepare_moonshine_manifest import prepare


class MoonshineManifestPreparationTests(unittest.TestCase):
    def test_writes_only_train_dev_audio_and_asr_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "dataset"
            audio = dataset / "audios"
            audio.mkdir(parents=True)
            headers = ["client_id", "split", "audio_file", "duration_ms", "transcription", "age"]
            rows = [
                {"client_id": "opaque-1", "split": "train", "audio_file": "a.mp3", "duration_ms": "4000",
                 "transcription": "train words", "age": "adult"},
                {"client_id": "opaque-2", "split": "dev", "audio_file": "b.mp3", "duration_ms": "4000",
                 "transcription": "dev words", "age": "adult"},
                {"client_id": "opaque-3", "split": "test", "audio_file": "c.mp3", "duration_ms": "4000",
                 "transcription": "must not enter", "age": "adult"},
            ]
            with (dataset / "ss-corpus-en.tsv").open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=headers, delimiter="\t")
                writer.writeheader()
                writer.writerows(rows)
            for name in ("a.mp3", "b.mp3", "c.mp3"):
                (audio / name).write_bytes(b"fixture")

            def fake_decode(source, destination):
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b"RIFF" + b"\0" * 48)

            output = root / "prepared"
            with patch(
                "analysis_poc.benchmark.prepare_moonshine_manifest._decode_to_wav",
                side_effect=fake_decode,
            ) as decode:
                summary = prepare(dataset, output)

            self.assertEqual(summary, {"train": {"clips": 1}, "dev": {"clips": 1}})
            self.assertEqual(decode.call_count, 2)
            train = json.loads((output / "train.jsonl").read_text().strip())
            dev = json.loads((output / "dev.jsonl").read_text().strip())
            self.assertEqual(train, {"audio": "train/clip_000001.wav", "text": "train words"})
            self.assertEqual(dev, {"audio": "dev/clip_000001.wav", "text": "dev words"})
            self.assertFalse((output / "test.jsonl").exists())
            self.assertNotIn("client_id", train)
            self.assertNotIn("age", dev)

    def test_refuses_nonempty_output_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "dataset"
            dataset.mkdir()
            output = root / "existing"
            output.mkdir()
            (output / "keep.txt").write_text("preserve")
            with self.assertRaises(FileExistsError):
                prepare(dataset, output)
            self.assertEqual((output / "keep.txt").read_text(), "preserve")


if __name__ == "__main__":
    unittest.main()
