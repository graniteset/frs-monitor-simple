from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from analysis_poc.benchmark.run_tidyvoice_asv import aggregate_metrics, sample_official_trials


class TidyVoiceAsvTests(unittest.TestCase):
    def test_official_trials_are_balanced_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("a.wav", "b.wav", "c.wav", "d.wav"):
                (root / name).touch()
            rows = [
                "a.wav b.wav target",
                "a.wav c.wav nontarget",
                "b.wav d.wav nontarget",
                "c.wav d.wav target",
                "a.wav d.wav target",
            ]
            selected = sample_official_trials(rows, data_root=root, pairs_per_class=2, seed=9)
            repeated = sample_official_trials(rows, data_root=root, pairs_per_class=2, seed=9)
            self.assertEqual(selected, repeated)
            self.assertEqual(sum(item.same_speaker for item in selected), 2)
            self.assertEqual(sum(not item.same_speaker for item in selected), 2)

    def test_rejects_path_escape_and_unknown_label(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.wav").touch()
            with self.assertRaises(ValueError):
                sample_official_trials(
                    ["../outside.wav a.wav target", "a.wav a.wav nontarget"],
                    data_root=root, pairs_per_class=1, seed=1,
                )
            with self.assertRaises(ValueError):
                sample_official_trials(
                    ["a.wav a.wav same", "a.wav a.wav nontarget"],
                    data_root=root, pairs_per_class=1, seed=1,
                )

    def test_aggregate_metrics_returns_only_aggregate_values(self) -> None:
        report = aggregate_metrics([0.9, 0.8, 0.2, 0.1], [True, True, False, False])
        self.assertEqual(report["trial_count"], 4)
        self.assertEqual(report["target_count"], 2)
        self.assertEqual(report["nontarget_count"], 2)
        self.assertEqual(report["eer"], 0.0)
        self.assertEqual(report["roc_auc"], 1.0)


if __name__ == "__main__":
    unittest.main()
