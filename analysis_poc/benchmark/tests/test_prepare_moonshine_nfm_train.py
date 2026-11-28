import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import soundfile as sf

from analysis_poc.benchmark.prepare_moonshine_nfm_train import prepare
from analysis_poc.voice_eval.voice_eval.simulation import IQSNRCalibration


class MoonshineNfmTrainingManifestTests(unittest.TestCase):
    def test_clean_augmented_pairs_and_validation_are_disjoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "clean").mkdir()
            for index in range(2):
                sf.write(root / "clean" / f"{index}.wav", np.zeros(64_000), 16_000)
            manifest = root / "train.jsonl"
            manifest.write_text("".join(
                json.dumps({"audio": f"clean/{i}.wav", "text": f"words {i}"}) + "\n"
                for i in range(2)
            ))

            def fake_calibrate(audio, *, target_sinad_db, **kwargs):
                return IQSNRCalibration(target_sinad_db, 22.0, target_sinad_db, 1, 5)

            def fake_simulate(audio, **kwargs):
                return SimpleNamespace(recovered_audio=audio)

            output = root / "out"
            with (
                patch(
                    "analysis_poc.benchmark.prepare_moonshine_nfm_train.calibrate_iq_snr_for_output_sinad",
                    side_effect=fake_calibrate,
                ),
                patch(
                    "analysis_poc.benchmark.prepare_moonshine_nfm_train.simulate_frs_link",
                    side_effect=fake_simulate,
                ),
            ):
                summary = prepare(
                    manifest,
                    root,
                    output,
                    train_audio_hours=4 / 3600,
                    internal_validation_hours=4 / 3600,
                    seed=17,
                )

            rows = [json.loads(line) for line in (output / "train_nfm.jsonl").read_text().splitlines()]
            self.assertEqual(len(rows), 3)
            self.assertEqual(Path(rows[0]["audio"]).parts[0], "clean")
            self.assertEqual(Path(rows[1]["audio"]).parts[:2], ("out", "nfm"))
            self.assertEqual(rows[0]["text"], rows[1]["text"])
            self.assertNotIn(rows[2]["audio"], {row["audio"] for row in rows[:2]})
            self.assertEqual(summary["paired_train_examples"], 2)
            self.assertEqual(summary["internal_validation_examples"], 1)
            self.assertEqual(summary["channel_coverage_labels"]["class"], "engineering_coverage_not_field_distribution")


if __name__ == "__main__":
    unittest.main()
