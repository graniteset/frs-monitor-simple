from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from ci.route_evidence import ARTIFACTS, EvidenceError, create_manifest, verify_manifest
from ci.test_vivado_route_gate import PASS_BUS_SKEW, PASS_DRC, PASS_METHODOLOGY, PASS_TIMING


SOURCE_SHA = "a" * 40
VENDOR_SHA = "d" * 64
ADI_SHA = "e" * 64


class RouteEvidenceTests(unittest.TestCase):
    def make_route(self, root: Path) -> tuple[Path, dict]:
        for key, relative in ARTIFACTS.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"evidence for {key}\n".encode())
        started_ns = time.time_ns() - 1_000_000_000
        manifest = create_manifest(
            root,
            run_id="12345",
            run_attempt="2",
            source_sha=SOURCE_SHA,
            test_mode=0,
            build_started_ns=started_ns,
            vendor_input_sha256=VENDOR_SHA,
            adi_input_sha256=ADI_SHA,
        )
        manifest_path = root / "route-evidence.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return manifest_path, manifest

    def verify(self, manifest_path: Path, *, run_id: str = "12345", source_sha: str = SOURCE_SHA,
               test_mode: int = 0, profile: str = "live-rx", build_started_ns: int | None = None,
               vendor_input_sha256: str = VENDOR_SHA, adi_input_sha256: str = ADI_SHA):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return verify_manifest(
            manifest_path,
            run_id=run_id,
            run_attempt="2",
            source_sha=source_sha,
            test_mode=test_mode,
            profile=profile,
            build_started_ns=(manifest["build_started_ns"] if build_started_ns is None else build_started_ns),
            vendor_input_sha256=vendor_input_sha256,
            adi_input_sha256=adi_input_sha256,
            timing=manifest_path.parent / ARTIFACTS["timing"],
            drc=manifest_path.parent / ARTIFACTS["drc"],
            methodology=manifest_path.parent / ARTIFACTS["methodology"],
            constraints=manifest_path.parent / ARTIFACTS["constraints"],
            checkpoint=manifest_path.parent / ARTIFACTS["checkpoint"],
        )

    def test_created_manifest_binds_run_profile_xdc_reports_and_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path, manifest = self.make_route(Path(tmp))
            verified = self.verify(manifest_path)
            self.assertEqual(verified["source_sha"], SOURCE_SHA)
            self.assertEqual(verified["frs_test_mode"], 0)
            self.assertEqual(verified["profile"], "live-rx")
            self.assertEqual(verified["external_inputs"]["vendor_tree_sha256"], VENDOR_SHA)
            self.assertEqual(verified["external_inputs"]["adi_ip_tree_sha256"], ADI_SHA)
            self.assertEqual(
                verified["profile_xdc_sha256"]["early_rx_clock"],
                verified["artifacts"]["early_rx_clock_xdc"]["sha256"],
            )
            self.assertEqual(
                verified["profile_xdc_sha256"]["late_profile_io"],
                verified["artifacts"]["constraints"]["sha256"],
            )
            for key in ARTIFACTS:
                with self.subTest(artifact=key):
                    entry = verified["artifacts"][key]
                    self.assertEqual(entry["sha256"], manifest["artifacts"][key]["sha256"])
                    self.assertGreater(entry["mtime_ns"], 0)

    def test_rejects_different_run_source_mode_profile_or_start_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path, manifest = self.make_route(Path(tmp))
            cases = (
                {"run_id": "54321"},
                {"source_sha": "b" * 40},
                {"test_mode": 1, "profile": "synthetic-iq"},
                {"profile": "synthetic-iq"},
                {"build_started_ns": manifest["build_started_ns"] + 1},
                {"vendor_input_sha256": "0" * 64},
                {"adi_input_sha256": "0" * 64},
            )
            for kwargs in cases:
                with self.subTest(kwargs=kwargs), self.assertRaises(EvidenceError):
                    self.verify(manifest_path, **kwargs)

    def test_rejects_changed_constraint_report_or_final_checkpoint(self) -> None:
        for key in ("constraints", "early_rx_clock_xdc", "candidate_xpr", "cleaned_board_xdc", "timing", "checkpoint"):
            with self.subTest(artifact=key), tempfile.TemporaryDirectory() as tmp:
                manifest_path, _ = self.make_route(Path(tmp))
                artifact = manifest_path.parent / ARTIFACTS[key]
                artifact.write_bytes(artifact.read_bytes() + b"changed after manifest\n")
                with self.assertRaises(EvidenceError):
                    self.verify(manifest_path)

    def test_rejects_artifact_timestamp_that_predates_this_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path, manifest = self.make_route(root)
            checkpoint = root / ARTIFACTS["checkpoint"]
            stale_ns = manifest["build_started_ns"] - 1
            checkpoint.touch()
            import os
            os.utime(checkpoint, ns=(stale_ns, stale_ns))
            refreshed = manifest_path.parent / "route-evidence-stale.json"
            # Re-create with an explicit start time in the future to prove that
            # manifest creation itself rejects any pre-run evidence.
            with self.assertRaisesRegex(EvidenceError, "predates this run"):
                create_manifest(
                    root,
                    run_id="12345",
                    run_attempt="2",
                    source_sha=SOURCE_SHA,
                    test_mode=0,
                    build_started_ns=time.time_ns(),
                    vendor_input_sha256=VENDOR_SHA,
                    adi_input_sha256=ADI_SHA,
                )
            self.assertTrue(manifest_path.is_file())
            self.assertFalse(refreshed.exists())

    def test_strict_gate_rejects_changed_checkpoint_even_when_reports_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for key, relative in ARTIFACTS.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                contents = {
                    "timing": PASS_TIMING,
                    "drc": PASS_DRC,
                    "methodology": PASS_METHODOLOGY,
                    "bus_skew": PASS_BUS_SKEW,
                }.get(key, f"fixture {key}\n")
                path.write_text(contents, encoding="ascii")
            started_ns = time.time_ns() - 1_000_000_000
            manifest = create_manifest(
                root,
                run_id="12345",
                run_attempt="2",
                source_sha=SOURCE_SHA,
                test_mode=0,
                build_started_ns=started_ns,
                vendor_input_sha256=VENDOR_SHA,
                adi_input_sha256=ADI_SHA,
            )
            manifest_path = root / "route-evidence.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            command = [
                sys.executable,
                str(Path(__file__).with_name("check_vivado_route_reports.py")),
                "--timing", str(root / ARTIFACTS["timing"]),
                "--drc", str(root / ARTIFACTS["drc"]),
                "--methodology", str(root / ARTIFACTS["methodology"]),
                "--constraints", str(root / ARTIFACTS["constraints"]),
                "--evidence-manifest", str(manifest_path),
                "--run-id", "12345",
                "--run-attempt", "2",
                "--source-sha", SOURCE_SHA,
                "--test-mode", "0",
                "--profile", "live-rx",
                "--build-started-ns", str(started_ns),
                "--vendor-input-sha256", VENDOR_SHA,
                "--adi-input-sha256", ADI_SHA,
                "--checkpoint", str(root / ARTIFACTS["checkpoint"]),
                "--summary", str(root / "gate.txt"),
            ]
            passed = subprocess.run(command, check=False, capture_output=True, text=True)
            self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
            self.assertIn("PASS", passed.stdout)

            checkpoint = root / ARTIFACTS["checkpoint"]
            checkpoint.write_bytes(checkpoint.read_bytes() + b"replacement")
            rejected = subprocess.run(command, check=False, capture_output=True, text=True)
            self.assertEqual(rejected.returncode, 1)
            self.assertIn("route evidence rejected", rejected.stdout)


if __name__ == "__main__":
    unittest.main()
