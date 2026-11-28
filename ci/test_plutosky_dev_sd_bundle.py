from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ci"))

from create_plutosky_dev_sd_bundle import (  # noqa: E402
    BundleError,
    make_uenv,
    sanitize_xilinx_bitstream,
    verify_linux_build,
    verify_route as verify_dev_route,
)
from create_frs_deployment_bundle import (  # noqa: E402
    PAGE_ALLOCATOR_FIX_PATCH,
    PAGE_ALLOCATOR_FIX_UPSTREAM_COMMIT,
    REQUIRED_KERNEL_CONFIG,
)
from install_plutosky_dev_sd_bundle import InstallError, install, read_bundle  # noqa: E402


class PlutoSkyDevSdBundleTests(unittest.TestCase):
    @staticmethod
    def _route_fixture(root: Path, *, test_mode: str = "0") -> tuple[Path, Path, Path, Path, Path]:
        route = root / "live-rx"
        reports = route / "reports"
        reports.mkdir(parents=True)
        bit = route / "system_top.bit"
        timing = reports / "frs_impl_timing.rpt"
        drc = reports / "frs_impl_drc.rpt"
        constraints = root / "constraints.xdc"
        route_constraints = route / "constraints.xdc"
        metadata = route / "build-metadata.txt"
        bit.write_bytes(b"routed bitstream fixture")
        timing.write_text(
            "| Device : 7z020-clg400\n"
            "Design Timing Summary\n"
            "WNS(ns) TNS(ns) TNS Failing Endpoints TNS Total Endpoints "
            "WHS(ns) THS(ns) THS Failing Endpoints THS Total Endpoints\n"
            "0.250 0.000 0 100 0.050 0.000 0 100 0.000 0 0 0\n",
            encoding="ascii",
        )
        drc.write_text("No critical DRC findings\n", encoding="ascii")
        (route / "reports/frs_impl_methodology.rpt").write_text(
            "Report Methodology\nREPORT SUMMARY\n"
            "| Rule | Severity | Description | Checks |\n"
            "| DPIR-1 | Warning | Asynchronous driver check | 0 |\n"
            "| XDCB-5 | Warning | Runtime inefficient way to find pin objects | 0 |\n"
            "| XDCC-4 | Warning | User Clock constraint overwritten with the same name | 0 |\n"
            "| XDCC-8 | Warning | User Clock constraint overwritten on the same source | 0 |\n",
            encoding="ascii",
        )
        constraints.write_text("# reviewed fixture constraints\n", encoding="ascii")
        route_constraints.write_bytes(constraints.read_bytes())
        constraints_sha256 = hashlib.sha256(route_constraints.read_bytes()).hexdigest()
        metadata.write_text(
            f"FRS_TEST_MODE={test_mode}\nSOURCE_SHA={'a' * 40}\n"
            f"CONSTRAINTS_SHA256={constraints_sha256}\n",
            encoding="ascii",
        )
        relative_files = (
            "system_top.bit", "reports/frs_impl_timing.rpt",
            "reports/frs_impl_drc.rpt", "build-metadata.txt", "constraints.xdc",
            "reports/frs_impl_methodology.rpt",
        )
        (route / "SHA256SUMS").write_text(
            "".join(
                f"{hashlib.sha256((route / relative).read_bytes()).hexdigest()}  {relative}\n"
                for relative in relative_files
            ),
            encoding="ascii",
        )
        return route, bit, timing, drc, constraints

    def _linux_build_fixture(self, build: Path, *, config: dict | None = None) -> Path:
        build.mkdir()
        uimage = build / "uImage"
        dtb = build / "devicetree.dtb"
        zimage = build / "zImage"
        uimage.write_bytes(b"uImage fixture")
        dtb.write_bytes(bytes.fromhex("d00dfeed") + b"DTB fixture")
        zimage.write_bytes(b"zImage fixture")
        manifest = {
            "status": "PASS",
            "kernel_built": True,
            "kernel_patch_applied": True,
            "kernel_allocator_fix_applied": True,
            "kernel_allocator_fix_upstream_commit": PAGE_ALLOCATOR_FIX_UPSTREAM_COMMIT,
            "kernel_allocator_fix_sha256": hashlib.sha256(PAGE_ALLOCATOR_FIX_PATCH.read_bytes()).hexdigest(),
            "kernel_config_matches_stock": True,
            "required_kernel_config": dict(REQUIRED_KERNEL_CONFIG if config is None else config),
            "uimage_sha256": hashlib.sha256(uimage.read_bytes()).hexdigest(),
            "dtb_sha256": hashlib.sha256(dtb.read_bytes()).hexdigest(),
            "zimage_sha256": hashlib.sha256(zimage.read_bytes()).hexdigest(),
        }
        (build / "frs-linux-build-manifest.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )
        return dtb

    def test_sd_bundle_kernel_gate_rejects_stale_allocator_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            build = Path(temporary) / "linux-build"
            self._linux_build_fixture(build)
            manifest_path = build / "frs-linux-build-manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            for field, bad in (
                ("kernel_allocator_fix_applied", False),
                ("kernel_allocator_fix_upstream_commit", "0" * 40),
                ("kernel_allocator_fix_sha256", "0" * 64),
            ):
                with self.subTest(field=field):
                    manifest[field] = bad
                    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                    with self.assertRaisesRegex(BundleError, "page-allocator"):
                        verify_linux_build(build, fdtget="unused")

    def test_linux_bundle_requires_separate_dual_iio_kernel_config(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            for missing in ("CONFIG_FRS_AUDIO_IIO", "CONFIG_IIO_BUFFER_DMAENGINE"):
                with self.subTest(missing=missing):
                    build = Path(temporary) / missing
                    old_config = dict(REQUIRED_KERNEL_CONFIG)
                    old_config.pop(missing)
                    self._linux_build_fixture(build, config=old_config)
                    with self.assertRaisesRegex(BundleError, "dual-IIO/DMAengine"):
                        verify_linux_build(build, fdtget="unused")

    def test_linux_bundle_routes_validated_dtb_through_dual_iio_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            build = Path(temporary) / "linux-build"
            dtb = self._linux_build_fixture(build)
            with patch("create_plutosky_dev_sd_bundle.verify_dual_iio_dtb") as verify_dtb:
                result = verify_linux_build(build, fdtget="fdtget-fixture")
            self.assertEqual(result[1], dtb.resolve())
            verify_dtb.assert_called_once_with(dtb.resolve(), "fdtget-fixture")

    def test_linux_bundle_rejects_missing_or_mismatched_zimage_hash(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            build = root / "linux-build"
            self._linux_build_fixture(build)
            manifest_path = build / "frs-linux-build-manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

            manifest.pop("zimage_sha256")
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(BundleError, "zImage SHA-256"):
                verify_linux_build(build, fdtget="unused")

            manifest["zimage_sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(BundleError, "zImage SHA-256"):
                verify_linux_build(build, fdtget="unused")

    def test_dev_sd_route_is_checksumming_bound_and_live_profile_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            route, bit, timing, drc, constraints = self._route_fixture(root)
            route_checks = (
                patch("create_frs_deployment_bundle.check_timing", return_value=[]),
                patch("create_frs_deployment_bundle.check_drc", return_value=[]),
                patch("create_plutosky_dev_sd_bundle.check_timing", return_value=[]),
                patch("create_plutosky_dev_sd_bundle.check_drc", return_value=[]),
            )
            with route_checks[0], route_checks[1], route_checks[2], route_checks[3]:
                result = verify_dev_route(bit, timing, drc, constraints)
            self.assertEqual(result["frs_test_mode"], "0")
            self.assertEqual(result["source_sha"], "a" * 40)
            self.assertEqual(result["constraints_sha256"], hashlib.sha256(constraints.read_bytes()).hexdigest())

            # Even a correctly hashed synthetic profile must not become the
            # default development-card image.
            synthetic = root / "synthetic"
            synthetic.mkdir()
            _, bit, timing, drc, constraints = self._route_fixture(synthetic, test_mode="1")
            with route_checks[0], route_checks[1], route_checks[2], route_checks[3]:
                with self.assertRaisesRegex(BundleError, "not the LIVE-RX profile"):
                    verify_dev_route(bit, timing, drc, constraints)

    def test_dev_sd_route_rejects_constraints_that_differ_from_routed_xdc(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            route, bit, timing, drc, constraints = self._route_fixture(root)
            constraints.write_text("# altered after routing\n", encoding="ascii")
            route_checks = (
                patch("create_frs_deployment_bundle.check_timing", return_value=[]),
                patch("create_frs_deployment_bundle.check_drc", return_value=[]),
                patch("create_plutosky_dev_sd_bundle.check_timing", return_value=[]),
                patch("create_plutosky_dev_sd_bundle.check_drc", return_value=[]),
            )
            with route_checks[0], route_checks[1], route_checks[2], route_checks[3]:
                with self.assertRaisesRegex(BundleError, "do not match the XDC"):
                    verify_dev_route(bit, timing, drc, constraints)

    def test_route_workflow_hashes_and_uses_the_archived_xdc(self) -> None:
        workflow = (ROOT / ".github/workflows/vivado-frs-route.yml").read_text(encoding="utf-8")
        build_tcl = (ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl").read_text(encoding="utf-8")
        self.assertIn('"$profile_dir/constraints.xdc"', workflow)
        self.assertIn('FRS_TIMING_XDC="$profile_dir/constraints.xdc"', workflow)
        self.assertIn('--constraints "$profile_dir/constraints.xdc"', workflow)
        self.assertIn("CONSTRAINTS_SHA256=%s", workflow)
        self.assertIn(
            "sha256sum system_top.bit frs_impl_hold_fixed.dcp constraints.xdc "
            "route-evidence.json build-metadata.txt inputs/* reports/* > SHA256SUMS",
            workflow,
        )
        self.assertIn('FRS_EARLY_CLOCK_XDC="$profile_dir/inputs/clg400_rx_clock_early.xdc"', workflow)
        self.assertIn('cp -- fpga/plutosky_r2/clg400_rx_clock_early.xdc', workflow)
        self.assertIn("::env(FRS_TIMING_XDC)", build_tcl)
        self.assertIn("set timing_xdc [file normalize $::env(FRS_TIMING_XDC)]", build_tcl)
        profile_xdc_tcl = (ROOT / "fpga/plutosky_r2/configure_clg400_profile_xdcs.tcl").read_text(encoding="utf-8")
        self.assertIn("FRS_EARLY_CLOCK_XDC", profile_xdc_tcl)

    def test_dev_sd_route_rejects_tampered_build_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            route, bit, timing, drc, constraints = self._route_fixture(root)
            (route / "build-metadata.txt").write_text(
                f"FRS_TEST_MODE=1\nSOURCE_SHA={'a' * 40}\n", encoding="ascii"
            )
            route_checks = (
                patch("create_frs_deployment_bundle.check_timing", return_value=[]),
                patch("create_frs_deployment_bundle.check_drc", return_value=[]),
                patch("create_plutosky_dev_sd_bundle.check_timing", return_value=[]),
                patch("create_plutosky_dev_sd_bundle.check_drc", return_value=[]),
            )
            with route_checks[0], route_checks[1], route_checks[2], route_checks[3]:
                with self.assertRaisesRegex(BundleError, "checksum mismatch for build-metadata.txt"):
                    verify_dev_route(bit, timing, drc, constraints)

    @staticmethod
    def _bit_fixture(design_name: bytes, part: bytes = b"7z020clg400\x00") -> bytes:
        def string_field(tag: bytes, value: bytes) -> bytes:
            return tag + len(value).to_bytes(2, "big") + value

        payload = b"\xff" * 32 + b"\x00\x00\x00\xbb\x11\x22\x00\x44" + b"\xff" * 32
        return (
            b"\x00\x09"
            + b"\x0f\xf0\x0f\xf0\x0f\xf0\x0f\xf0\x00"
            + b"\x00\x01a"
            + len(design_name).to_bytes(2, "big")
            + design_name
            + string_field(b"b", part)
            + string_field(b"c", b"2026/09/30\x00")
            + string_field(b"d", b"14:33:40\x00")
            + b"e"
            + len(payload).to_bytes(4, "big")
            + payload
        )

    def test_bit_header_rewrite_keeps_payload_and_terminates_design_name(self) -> None:
        original_payload = b"\xff" * 32 + b"\x00\x00\x00\xbb\x11\x22\x00\x44" + b"\xff" * 32
        long_name = b"system_top;UserID=0XFFFFFFFF;Version=2026.1;SW_HDR_SHA256="
        long_name = long_name + b"a" * (152 - len(long_name)) + b"\x00"
        self.assertEqual(len(long_name), 153)
        original = self._bit_fixture(long_name)

        safe = sanitize_xilinx_bitstream(original)

        self.assertLess(len(safe), len(original))
        self.assertIn(b"\x00\x07frs_rx\x00", safe)
        self.assertTrue(safe.endswith(original_payload))
        self.assertEqual(safe[-len(original_payload):], original_payload)

    def test_bit_header_rejects_truncated_long_design_field(self) -> None:
        original = bytearray(self._bit_fixture(b"vivado-design"))
        # Initial prefix (11 bytes), ignored tag length (2), tag 'a' (1).
        original[14:16] = b"\xff\xff"
        with self.assertRaisesRegex(BundleError, "truncated design-name"):
            sanitize_xilinx_bitstream(bytes(original))

    def test_bit_header_rejects_unsafe_other_string_fields(self) -> None:
        original = self._bit_fixture(b"vivado-design", part=b"x" * 80 + b"\x00")
        with self.assertRaisesRegex(BundleError, "not safely NUL-terminated"):
            sanitize_xilinx_bitstream(original)

    def test_uenv_defaults_to_frs_and_keeps_stock_recovery_command(self) -> None:
        stock = (
            "bootdelay=0\n"
            "bootcmd=run sdboot\n"
            "sdboot=if mmcinfo; then run uenvboot; fi\n"
            "kernel_image=uImage\n"
            "# keep this comment\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            stock_path = Path(temporary) / "uEnv.txt"
            stock_path.write_text(stock, encoding="ascii")
            generated = make_uenv(stock_path)

        self.assertIn("bootdelay=3", generated)
        self.assertIn("preboot imports this file before its autoboot countdown", generated)
        self.assertIn("bootcmd=run frsfit", generated)
        self.assertIn("sdboot=if mmcinfo; then run uenvboot; fi", generated)
        self.assertIn("frs_fit_file=/frs/frs.itb", generated)
        self.assertIn("bootm ${fit_load_address}#config-0", generated)
        self.assertIn("stockboot=echo Booting unchanged stock Linux", generated)
        self.assertIn("Power-cycle first if FRS has loaded the PL", generated)
        self.assertNotRegex(generated, r"(?m)^uenvcmd=")
        builder = (ROOT / "ci/create_plutosky_dev_sd_bundle.py").read_text(encoding="utf-8")
        recovery_doc = (ROOT / "fpga/plutosky_r2/DEV_SD_CARD.md").read_text(encoding="utf-8")
        self.assertIn("it does not reload or restore the FPGA fabric", builder)
        self.assertIn("fully power-cycle first", builder)
        self.assertIn("PS-only or warm reset may not reconfigure it", builder)
        self.assertIn("fully\npower-cycle the board first", recovery_doc)
        self.assertIn("`run stockboot` loads the stock Linux kernel", recovery_doc)

    def test_uenv_rejects_ambiguous_bootdelay(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            stock_path = Path(temporary) / "uEnv.txt"
            stock_path.write_text("bootcmd=run sdboot\n", encoding="ascii")
            with self.assertRaises(BundleError):
                make_uenv(stock_path)
            stock_path.write_text("bootdelay=1\nbootdelay=2\n", encoding="ascii")
            with self.assertRaises(BundleError):
                make_uenv(stock_path)

    @staticmethod
    def _write_test_bundle(bundle: Path) -> list[tuple[str, Path, str]]:
        bundle.mkdir()
        (bundle / "uEnv.txt").write_bytes(b"new boot environment\n")
        (bundle / "frs.itb").write_bytes(b"synthetic fit fixture\n")
        (bundle / "frs").mkdir()
        (bundle / "frs/development-manifest.json").write_text(
            json.dumps({"deployment_ready": True, "hardware_validation_performed": True}),
            encoding="utf-8",
        )
        rows = []
        for source in sorted(path for path in bundle.rglob("*") if path.is_file()):
            name = source.relative_to(bundle).as_posix()
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            rows.append(f"{digest}  {name}\n")
        (bundle / "SHA256SUMS").write_text("".join(rows), encoding="ascii")
        return read_bundle(bundle)

    def test_installer_refuses_unvalidated_frs_manifest_unless_explicitly_opted_in(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bundle = root / "bundle"
            self._write_test_bundle(bundle)
            manifest_path = bundle / "frs/development-manifest.json"
            manifest_path.write_text(
                json.dumps({"deployment_ready": False, "hardware_validation_performed": False}),
                encoding="utf-8",
            )
            files = sorted(path for path in bundle.rglob("*") if path.is_file() and path.name != "SHA256SUMS")
            (bundle / "SHA256SUMS").write_text(
                "".join(
                    f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(bundle).as_posix()}\n"
                    for path in files
                ),
                encoding="ascii",
            )
            rows = read_bundle(bundle)
            mount = root / "card"
            mount.mkdir()
            with self.assertRaisesRegex(InstallError, "not marked deployment_ready"):
                install(bundle, mount, rows, backup_and_overwrite=False, dry_run=False)
            self.assertEqual(list(mount.iterdir()), [])

            install(bundle, mount, rows, backup_and_overwrite=False, dry_run=True,
                    allow_unvalidated_development=True)

    def test_installer_preserves_unrelated_files_and_refuses_overwrite_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bundle = root / "bundle"
            rows = self._write_test_bundle(bundle)
            mount = root / "card"
            (mount / "DCIM").mkdir(parents=True)
            (mount / "DCIM/keep.jpg").write_bytes(b"user photo")
            (mount / "uEnv.txt").write_bytes(b"old boot environment")

            with self.assertRaises(InstallError):
                install(bundle, mount, rows, backup_and_overwrite=False, dry_run=False)
            self.assertEqual((mount / "uEnv.txt").read_bytes(), b"old boot environment")
            self.assertEqual((mount / "DCIM/keep.jpg").read_bytes(), b"user photo")

    def test_explicit_update_backs_up_conflicts_and_verifies_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bundle = root / "bundle"
            rows = self._write_test_bundle(bundle)
            mount = root / "card"
            mount.mkdir()
            (mount / "uEnv.txt").write_bytes(b"old boot environment")
            (mount / "unrelated.txt").write_bytes(b"keep")

            install(bundle, mount, rows, backup_and_overwrite=True, dry_run=False)

            self.assertEqual((mount / "uEnv.txt").read_bytes(), b"new boot environment\n")
            self.assertEqual((mount / "unrelated.txt").read_bytes(), b"keep")
            backups = list((mount / ".frs-dev-card-backups").rglob("uEnv.txt"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), b"old boot environment")
            for name, _, expected in rows:
                self.assertEqual(
                    hashlib.sha256((mount / name).read_bytes()).hexdigest(), expected
                )


if __name__ == "__main__":
    unittest.main()
