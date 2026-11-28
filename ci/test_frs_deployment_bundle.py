from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_vivado_route_gate import PASS_DRC, PASS_FRS_CONSTRAINTS, TIMING_WITH_DOCUMENTED_EXCEPTIONS
from create_frs_deployment_bundle import (
    BundleError,
    PAGE_ALLOCATOR_FIX_PATCH,
    PAGE_ALLOCATOR_FIX_UPSTREAM_COMMIT,
    REQUIRED_KERNEL_CONFIG,
    verify_dtb,
    verify_linux_manifest,
    verify_route,
    verify_uimage,
)


REPO = Path(__file__).resolve().parents[1]


class DeploymentBundleGateTests(unittest.TestCase):
    @staticmethod
    def _write_route_xdc(
        route: Path, metadata: str, xdc_text: str = "# exact routed constraints fixture\n"
    ) -> None:
        xdc = route / "constraints.xdc"
        xdc.write_text(xdc_text, encoding="ascii")
        (route / "build-metadata.txt").write_text(
            metadata.rstrip("\n")
            + "\nCONSTRAINTS_SHA256="
            + hashlib.sha256(xdc.read_bytes()).hexdigest()
            + "\n",
            encoding="ascii",
        )
        (route / "reports/frs_impl_methodology.rpt").write_text(
            "Report Methodology\nREPORT SUMMARY\n"
            "| Rule | Severity | Description | Checks |\n"
            "| DPIR-1 | Warning | Asynchronous driver check | 0 |\n"
            "| XDCB-5 | Warning | Runtime inefficient way to find pin objects | 0 |\n"
            "| XDCC-4 | Warning | User Clock constraint overwritten with the same name | 0 |\n"
            "| XDCC-8 | Warning | User Clock constraint overwritten on the same source | 0 |\n",
            encoding="ascii",
        )

    @staticmethod
    def _write_route_sums(route: Path) -> None:
        relative_files = (
            "system_top.bit", "reports/frs_impl_timing.rpt",
            "reports/frs_impl_drc.rpt", "build-metadata.txt", "constraints.xdc",
            "reports/frs_impl_methodology.rpt",
        )
        (route / "SHA256SUMS").write_text(
            "".join(
                f"{hashlib.sha256((route / rel).read_bytes()).hexdigest()}  {rel}\n"
                for rel in relative_files
            ),
            encoding="ascii",
        )

    @staticmethod
    def _fake_fdtget(
        directory: Path, *, legacy_packed_tag: bool = False, audio_dma_reference: bool = True,
        unmapped_iic_disabled: bool = True, unmapped_mwipcore_disabled: bool = True,
    ) -> Path:
        executable = directory / "fdtget-fixture"
        executable.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "args = sys.argv[1:]\n"
            "nodes = {\n"
            " '/': ['model'],\n"
            " '/fpga-axi@0/cf-ad9361-lpc@79020000': ['compatible'] + (['graniteset,frs-packed-audio-v1'] if "
            + repr(legacy_packed_tag)
            + " else []),\n"
            " '/fpga-axi@0/dma@7c400000': ['compatible'],\n"
            " '/fpga-axi@0/i2c@41600000': "
            + repr(["status"] if unmapped_iic_disabled else [])
            + ",\n"
            " '/fpga-axi@0/mwipcore@43c00000': "
            + repr(["status"] if unmapped_mwipcore_disabled else [])
            + ",\n"
            " '/fpga-axi@0/frs-audio-iio@7c450000': ['compatible'] + "
            + repr((["dmas", "dma-names"] if audio_dma_reference else []) + ["reg"])
            + ",\n"
            " '/fpga-axi@0/dma@7c440000': ['compatible', 'reg'],\n"
            "}\n"
            "values = {\n"
            " ('/', 'model'): 'Analog Devices PlutoSDR Rev.C (Z7020/AD9363)',\n"
            " ('/fpga-axi@0/cf-ad9361-lpc@79020000', 'compatible'): 'adi,axi-ad9361-6.00.a',\n"
            " ('/fpga-axi@0/dma@7c400000', 'compatible'): 'adi,axi-dmac-1.00.a',\n"
            " ('/fpga-axi@0/i2c@41600000', 'status'): "
            + repr("disabled" if unmapped_iic_disabled else "okay")
            + ",\n"
            " ('/fpga-axi@0/mwipcore@43c00000', 'status'): "
            + repr("disabled" if unmapped_mwipcore_disabled else "okay")
            + ",\n"
            " ('/fpga-axi@0/frs-audio-iio@7c450000', 'compatible'): 'graniteset,frs-audio-iio-v1',\n"
            " ('/fpga-axi@0/frs-audio-iio@7c450000', 'dma-names'): 'rx',\n"
            " ('/fpga-axi@0/frs-audio-iio@7c450000', 'reg'): '7c450000 1000',\n"
            " ('/fpga-axi@0/dma@7c440000', 'compatible'): 'adi,axi-dmac-1.00.a',\n"
            " ('/fpga-axi@0/dma@7c440000', 'reg'): '7c440000 1000',\n"
            "}\n"
            "if args[0] == '-p':\n"
            " print('\\n'.join(nodes.get(args[2], [])))\n"
            "else:\n"
            " key = (args[-2], args[-1])\n"
            " if key not in values: sys.exit(1)\n"
            " print(values[key])\n",
            encoding="utf-8",
        )
        executable.chmod(0o755)
        return executable

    def test_dtb_requires_separate_audio_endpoint_and_preserves_stock_raw_iq(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dtb = root / "dual-iio.dtb"
            dtb.write_bytes(bytes.fromhex("d00dfeed") + b"fixture")
            fdtget = self._fake_fdtget(root)
            verify_dtb(dtb, str(fdtget))

            legacy_fdtget = self._fake_fdtget(root, legacy_packed_tag=True)
            with self.assertRaisesRegex(BundleError, "legacy packed-audio ABI"):
                verify_dtb(dtb, str(legacy_fdtget))

            missing_dma_fdtget = self._fake_fdtget(root, audio_dma_reference=False)
            with self.assertRaisesRegex(BundleError, "lacks its DMA reference"):
                verify_dtb(dtb, str(missing_dma_fdtget))

            enabled_iic_fdtget = self._fake_fdtget(root, unmapped_iic_disabled=False)
            with self.assertRaisesRegex(BundleError, "unmapped PL AXI IIC.*must be disabled"):
                verify_dtb(dtb, str(enabled_iic_fdtget))

            enabled_mwipcore_fdtget = self._fake_fdtget(root, unmapped_mwipcore_disabled=False)
            with self.assertRaisesRegex(BundleError, "unmapped MathWorks PL IP core.*must be disabled"):
                verify_dtb(dtb, str(enabled_mwipcore_fdtget))

    def test_linux_manifest_requires_dual_iio_dmaengine_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uimage = root / "uImage"
            dtb = root / "devicetree.dtb"
            manifest = root / "manifest.json"
            uimage.write_bytes(b"valid fixture kernel")
            dtb.write_bytes(b"valid fixture DTB")
            doc = {
                "status": "PASS",
                "kernel_built": True,
                "kernel_patch_applied": True,
                "kernel_allocator_fix_applied": True,
                "kernel_allocator_fix_upstream_commit": PAGE_ALLOCATOR_FIX_UPSTREAM_COMMIT,
                "kernel_allocator_fix_sha256": hashlib.sha256(PAGE_ALLOCATOR_FIX_PATCH.read_bytes()).hexdigest(),
                "kernel_config_matches_stock": True,
                "uimage_sha256": hashlib.sha256(uimage.read_bytes()).hexdigest(),
                "dtb_sha256": hashlib.sha256(dtb.read_bytes()).hexdigest(),
                "kernel_config_sha256": "a" * 64,
                "kernel_patch_sha256": "b" * 64,
                "source_commit": "c" * 40,
                "required_kernel_config": dict(REQUIRED_KERNEL_CONFIG),
            }
            manifest.write_text(json.dumps(doc), encoding="utf-8")
            self.assertEqual(verify_linux_manifest(manifest, uimage, dtb)["status"], "PASS")

            for missing in ("CONFIG_FRS_AUDIO_IIO", "CONFIG_IIO_BUFFER_DMAENGINE"):
                with self.subTest(missing=missing):
                    doc["required_kernel_config"] = dict(REQUIRED_KERNEL_CONFIG)
                    doc["required_kernel_config"].pop(missing)
                    manifest.write_text(json.dumps(doc), encoding="utf-8")
                    with self.assertRaisesRegex(BundleError, "dual-IIO/DMAengine"):
                        verify_linux_manifest(manifest, uimage, dtb)

            for key, value in (
                ("kernel_allocator_fix_applied", False),
                ("kernel_allocator_fix_upstream_commit", "0" * 40),
                ("kernel_allocator_fix_sha256", "0" * 64),
            ):
                with self.subTest(allocator_fix=key):
                    doc["required_kernel_config"] = dict(REQUIRED_KERNEL_CONFIG)
                    doc[key] = value
                    manifest.write_text(json.dumps(doc), encoding="utf-8")
                    with self.assertRaisesRegex(BundleError, "page-allocator"):
                        verify_linux_manifest(manifest, uimage, dtb)

    def test_rejects_latest_known_hold_failing_candidate(self) -> None:
        # Regression guard: write_bitstream completed, but the routed hold slack
        # is negative. Existence of a .bit file must never imply deployability.
        with tempfile.TemporaryDirectory() as tmp:
            route = Path(tmp)
            (route / "reports").mkdir()
            (route / "system_top.bit").write_bytes(b"synthetic routed image")
            failing_timing = TIMING_WITH_DOCUMENTED_EXCEPTIONS.replace(
                "0.200        0.000                      0                10000",
                "-0.500       -2.000                      4                10000", 1)
            self.assertNotEqual(failing_timing, TIMING_WITH_DOCUMENTED_EXCEPTIONS)
            (route / "reports/frs_impl_timing.rpt").write_text(
                "| Device       : 7z020-clg400\n" + failing_timing)
            (route / "reports/frs_impl_drc.rpt").write_text(PASS_DRC)
            self._write_route_xdc(route, "FRS_TEST_MODE=0\nSOURCE_SHA=" + "a" * 40)
            sums = []
            for relative in (
                "system_top.bit", "reports/frs_impl_timing.rpt",
                "reports/frs_impl_drc.rpt", "build-metadata.txt", "constraints.xdc",
                "reports/frs_impl_methodology.rpt",
            ):
                sums.append(f"{hashlib.sha256((route / relative).read_bytes()).hexdigest()}  {relative}")
            (route / "SHA256SUMS").write_text("\n".join(sums) + "\n")
            with self.assertRaisesRegex(BundleError, "WHS|hold slack"):
                verify_route(route)

    def test_rejects_missing_route_hash_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            route = Path(tmp)
            (route / "system_top.bit").write_bytes(b"bit")
            (route / "reports").mkdir()
            (route / "reports/frs_impl_timing.rpt").write_text("timing")
            (route / "reports/frs_impl_drc.rpt").write_text("drc")
            self._write_route_xdc(route, "FRS_TEST_MODE=0\nSOURCE_SHA=" + "a" * 40)
            with self.assertRaisesRegex(BundleError, "SHA256SUMS"):
                verify_route(route)

    def test_rejects_nonmatching_route_image_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            route = Path(tmp)
            (route / "reports").mkdir()
            (route / "system_top.bit").write_bytes(b"changed image")
            (route / "reports/frs_impl_timing.rpt").write_text("timing")
            (route / "reports/frs_impl_drc.rpt").write_text("drc")
            self._write_route_xdc(route, "FRS_TEST_MODE=0\nSOURCE_SHA=" + "a" * 40)
            metadata_hash = hashlib.sha256((route / "build-metadata.txt").read_bytes()).hexdigest()
            (route / "SHA256SUMS").write_text(
                f"{'0' * 64}  system_top.bit\n"
                f"{hashlib.sha256(b'timing').hexdigest()}  reports/frs_impl_timing.rpt\n"
                f"{hashlib.sha256(b'drc').hexdigest()}  reports/frs_impl_drc.rpt\n"
                f"{metadata_hash}  build-metadata.txt\n"
                f"{hashlib.sha256((route / 'constraints.xdc').read_bytes()).hexdigest()}  constraints.xdc\n"
            )
            with self.assertRaisesRegex(BundleError, "checksum mismatch"):
                verify_route(route)

    def test_route_manifest_must_checksum_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            route = Path(tmp)
            (route / "reports").mkdir()
            for relative, contents in (
                ("system_top.bit", b"bit"),
                ("reports/frs_impl_timing.rpt", b"timing"),
                ("reports/frs_impl_drc.rpt", b"drc"),
            ):
                (route / relative).write_bytes(contents)
            self._write_route_xdc(route, "FRS_TEST_MODE=0\nSOURCE_SHA=" + "a" * 40)
            sums = []
            for relative in (
                "system_top.bit", "reports/frs_impl_timing.rpt",
                "reports/frs_impl_drc.rpt", "constraints.xdc",
                "reports/frs_impl_methodology.rpt",
            ):
                sums.append(f"{hashlib.sha256((route / relative).read_bytes()).hexdigest()}  {relative}")
            (route / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="ascii")
            with self.assertRaisesRegex(BundleError, "does not cover build-metadata.txt"):
                verify_route(route)

    def test_route_requires_exact_checksummed_constraints_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            route = Path(tmp)
            (route / "reports").mkdir()
            for relative, contents in (
                ("system_top.bit", b"bit"),
                ("reports/frs_impl_timing.rpt", b"timing"),
                ("reports/frs_impl_drc.rpt", b"drc"),
            ):
                (route / relative).write_bytes(contents)
            self._write_route_xdc(route, "FRS_TEST_MODE=0\nSOURCE_SHA=" + "a" * 40)
            metadata_path = route / "build-metadata.txt"

            def write_sums(*, include_constraints: bool = True) -> None:
                relative_files = (
                    "system_top.bit", "reports/frs_impl_timing.rpt",
                    "reports/frs_impl_drc.rpt", "build-metadata.txt",
                    "reports/frs_impl_methodology.rpt",
                )
                if include_constraints:
                    relative_files += ("constraints.xdc",)
                (route / "SHA256SUMS").write_text(
                    "".join(
                        f"{hashlib.sha256((route / rel).read_bytes()).hexdigest()}  {rel}\n"
                        for rel in relative_files
                    ),
                    encoding="ascii",
                )

            write_sums()
            with self.assertRaisesRegex(BundleError, "does not cover constraints.xdc"):
                (route / "SHA256SUMS").write_text(
                    "".join(
                        f"{hashlib.sha256((route / rel).read_bytes()).hexdigest()}  {rel}\n"
                        for rel in (
                            "system_top.bit", "reports/frs_impl_timing.rpt",
                            "reports/frs_impl_drc.rpt", "build-metadata.txt",
                        )
                    ),
                    encoding="ascii",
                )
                verify_route(route)

            metadata_path.write_text("FRS_TEST_MODE=0\nSOURCE_SHA=" + "a" * 40 + "\n", encoding="ascii")
            write_sums()
            with self.assertRaisesRegex(BundleError, "missing a full constraints SHA-256"):
                verify_route(route)

            metadata_path.write_text(
                "FRS_TEST_MODE=0\nSOURCE_SHA=" + "a" * 40 + "\nCONSTRAINTS_SHA256=" + "0" * 64 + "\n",
                encoding="ascii",
            )
            write_sums()
            with self.assertRaisesRegex(BundleError, "constraints SHA-256 does not match"):
                verify_route(route)

    def test_route_validates_clocked_output_exception_against_packaged_xdc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            route = Path(tmp)
            (route / "reports").mkdir()
            (route / "system_top.bit").write_bytes(b"bit")
            (route / "reports/frs_impl_timing.rpt").write_text(
                "| Device : 7z020-clg400\n" + TIMING_WITH_DOCUMENTED_EXCEPTIONS,
                encoding="ascii",
            )
            (route / "reports/frs_impl_drc.rpt").write_text(PASS_DRC, encoding="ascii")
            metadata = "FRS_TEST_MODE=0\nSOURCE_SHA=" + "a" * 40
            self._write_route_xdc(route, metadata, PASS_FRS_CONSTRAINTS)
            self._write_route_sums(route)

            # The reviewed generated feedback-clock exception is accepted when
            # the precise XDC in the route artifact describes it.
            _, _, _, fields = verify_route(route)
            self.assertEqual(
                fields["CONSTRAINTS_SHA256"],
                hashlib.sha256((route / "constraints.xdc").read_bytes()).hexdigest(),
            )

            # Re-hash a syntactically valid but semantically different XDC so
            # provenance checks pass; the timing gate itself must then reject
            # the unverified clocked-output exception.
            wrong_xdc = PASS_FRS_CONSTRAINTS.replace("-invert ", "")
            self._write_route_xdc(route, metadata, wrong_xdc)
            self._write_route_sums(route)
            with self.assertRaisesRegex(BundleError, "not verified as the generated inverted tx_fb_clk"):
                verify_route(route)

    def test_rejects_linux_manifest_that_only_built_dtb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uimage = root / "uImage"
            dtb = root / "devicetree.dtb"
            manifest = root / "manifest.json"
            uimage.write_bytes(b"kernel")
            dtb.write_bytes(b"dtb")
            manifest.write_text('{"status":"DTB_ONLY","kernel_built":false}')
            with self.assertRaisesRegex(BundleError, "completed kernel build"):
                verify_linux_manifest(manifest, uimage, dtb)

    def test_rejects_experimental_linux_config_drift_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uimage = root / "uImage"
            dtb = root / "devicetree.dtb"
            manifest = root / "manifest.json"
            uimage.write_bytes(b"kernel")
            dtb.write_bytes(b"dtb")
            manifest.write_text(
                '{"status":"EXPERIMENTAL_CONFIG_DRIFT","kernel_built":true,'
                '"kernel_patch_applied":true}'
            )
            with self.assertRaisesRegex(BundleError, "completed kernel build"):
                verify_linux_manifest(manifest, uimage, dtb)

    def test_rejects_non_uimage_kernel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel = Path(tmp) / "uImage"
            kernel.write_bytes(b"not an ARM uImage".ljust(80, b"\0"))
            with self.assertRaisesRegex(BundleError, "uImage"):
                verify_uimage(kernel)


if __name__ == "__main__":
    unittest.main()
