#!/usr/bin/env python3
"""Keep receiver documentation aligned with the current dual-IIO design/gates."""

from __future__ import annotations

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CurrentDocumentationTests(unittest.TestCase):
    def test_frs_audio_example_never_decodes_raw_iq(self) -> None:
        board_readme = (ROOT / "fpga/plutosky_r2/README.md").read_text()
        self.assertNotRegex(
            board_readme,
            re.compile(
                r"-source\s+frs-iio[\s\S]{0,180}?"
                r"-iio-device\s+cf-ad9361-lpc",
                re.MULTILINE,
            ),
            "the FRS decoder must not be pointed at the stock raw-IQ device",
        )
        self.assertRegex(
            board_readme,
            re.compile(
                r"-source\s+frs-iio[\s\S]{0,180}?"
                r"-iio-device\s+frs-audio\s+-iio-elements\s+data0",
                re.MULTILINE,
            ),
        )

    def test_raw_iq_and_dual_iio_modes_are_distinguished(self) -> None:
        board_readme = (ROOT / "fpga/plutosky_r2/README.md").read_text()
        self.assertIn("`-source iq-iio`", board_readme)
        self.assertIn("`-source frs-dual-iio`", board_readme)
        self.assertIn("`cf-ad9361-lpc` for IQ", board_readme)
        self.assertIn("`frs-audio/data0` for audio", board_readme)

    def test_on_board_fft_evidence_is_limited_to_stock_raw_iq_path(self) -> None:
        web_readme = (ROOT / "web_go/README.md").read_text()
        plan = (ROOT / "FPGA_BOARD_E2E_PLAN.md").read_text()
        for name, text in {"Go README": web_readme, "E2E plan": plan}.items():
            normalized = re.sub(r"\s+", " ", text).lower()
            self.assertIn("-source iq-iio", normalized, name)
            self.assertIn("361 fft waterfall rows", normalized, name)
            self.assertIn("20 rows/s", normalized, name)
            self.assertIn("real ad936x raw iq", normalized, name)
            self.assertRegex(normalized, r"does not validate (the )?custom frs audio dma", name)
            self.assertIn("frs-dual-iio", normalized, name)
        self.assertNotIn(
            "fft endpoint has not yet been exercised against live iq on the arm board",
            re.sub(r"\s+", " ", plan).lower(),
        )

    def test_latest_local_route_status_is_consistently_not_deployable(self) -> None:
        plan = (ROOT / "FPGA_BOARD_E2E_PLAN.md").read_text()
        latest = plan.split("## Current execution evidence (2026-10-02)", 1)[1]
        latest = latest.split("\n## Next steps", 1)[0]
        latest = re.sub(r"\s+", " ", latest)
        for value in ("`+0.913 ns`", "`+0.029 ns`", "`+0.150 ns`", "TNS/THS `0`"):
            self.assertIn(value, latest)
        self.assertIn("uncommitted worktree", latest)
        self.assertIn("not yet bound to a clean commit/run-evidence manifest", latest)
        self.assertIn("no accepted/deployable route artifact or bitstream", latest.lower())
        self.assertIn("TIMING-54 (7 critical findings)", latest)
        self.assertNotIn("both profiles pass", latest.lower())

        board_readme = (ROOT / "fpga/plutosky_r2/README.md").read_text()
        bundle = (ROOT / "fpga/plutosky_r2/DEPLOYMENT_BUNDLE.md").read_text()
        linux = (ROOT / "fpga/plutosky_r2/linux/README.md").read_text()
        for name, text in {
            "board README": board_readme,
            "deployment bundle": bundle,
            "Linux README": linux,
        }.items():
            normalized = re.sub(r"\s+", " ", text).lower()
            self.assertIn("+0.913 ns", normalized, name)
            self.assertIn("+0.029 ns", normalized, name)
            self.assertIn("+0.150 ns", normalized, name)
            self.assertRegex(normalized, r"local[, ]+uncommitted", name)
            self.assertIn("not bound to a clean commit/run-evidence manifest", normalized, name)
            self.assertIn("accepted/deployable route artifact or bitstream", normalized, name)

    def test_fixed_rx_phase_is_documented_as_unvalidated_experiment(self) -> None:
        overlay = (ROOT / "fpga/plutosky_r2/linux/frs-rx-only.dtso").read_text()
        self.assertIn("adi,digital-interface-tune-skip-mode = <2>;", overlay)
        self.assertIn("adi,rx-data-clock-delay = <0>;", overlay)
        self.assertIn("adi,rx-data-delay = <4>;", overlay)

        docs = {
            "E2E plan": (ROOT / "FPGA_BOARD_E2E_PLAN.md").read_text(),
            "board README": (ROOT / "fpga/plutosky_r2/README.md").read_text(),
            "Linux README": (ROOT / "fpga/plutosky_r2/linux/README.md").read_text(),
        }
        for name, text in docs.items():
            normalized = re.sub(r"\s+", " ", text.replace("`", "")).lower()
            if name == "Linux README":
                self.assertIn("adi,rx-data-clock-delay = <0>", normalized, name)
                self.assertIn("adi,rx-data-delay = <4>", normalized, name)
            else:
                self.assertIn("0/4", normalized, name)
            self.assertIn("skip_all", normalized, name)
            self.assertIn("3..5 lsb", normalized, name)
            self.assertIn("+0.913 ns", normalized, name)
            self.assertIn("+0.029 ns", normalized, name)
            self.assertIn("+0.150 ns", normalized, name)
            self.assertIn("accepted/deployable route artifact or bitstream", normalized, name)
            self.assertIn("hardware default", normalized, name)
            self.assertIn("prbs", normalized, name)
            self.assertIn("readback", normalized, name)
            self.assertIn("real-iq", normalized, name)

    def test_static_doc_check_runs_in_push_pr_ci(self) -> None:
        workflow = (ROOT / ".github/workflows/fpga.yml").read_text()
        self.assertIn("on:\n  push:\n  pull_request:", workflow)
        self.assertIn("python3 -m unittest discover -s ci -p 'test_*.py'", workflow)


if __name__ == "__main__":
    unittest.main()
