from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "fpga/plutosky_r2/linux/build_frs_kernel.sh"


class FrsKernelBuildTests(unittest.TestCase):
    def test_build_script_is_valid_bash(self) -> None:
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)

    def test_frs_overlay_disables_both_unmapped_axi_peripherals(self) -> None:
        overlay = ROOT / "fpga/plutosky_r2/linux/frs-disable-unmapped-axi-peripherals.dtso"
        script = SCRIPT.read_text()
        self.assertIn('frs-disable-unmapped-axi-peripherals.dtso', script)
        self.assertIn('for unmapped_node in /fpga-axi@0/i2c@41600000 /fpga-axi@0/mwipcore@43c00000', script)
        self.assertIn('must be disabled.', script)

        dtc = os.environ.get("DTC") or shutil.which("dtc")
        fdtoverlay = os.environ.get("FDTOVERLAY") or shutil.which("fdtoverlay")
        fdtget = os.environ.get("FDTGET") or shutil.which("fdtget")
        if not (dtc and fdtoverlay and fdtget):
            self.skipTest("dtc, fdtoverlay, and fdtget are required for the DT overlay integration test")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            base_dts = tmp_path / "base.dts"
            base_dtb = tmp_path / "base.dtb"
            overlay_dtb = tmp_path / "unmapped.dtbo"
            merged_dtb = tmp_path / "merged.dtb"
            base_dts.write_text(
                '/dts-v1/;\n/ { #address-cells = <1>; #size-cells = <1>; '
                'fpga-axi@0 { compatible = "simple-bus"; #address-cells = <1>; '
                '#size-cells = <1>; ranges; i2c@41600000 { reg = <0x41600000 0x10000>; '
                'compatible = "xlnx,axi-iic-1.02.a"; }; '
                'mwipcore@43c00000 { reg = <0x43c00000 0xffff>; '
                'compatible = "mathworks,mwipcore-axi4lite-v1.00"; }; '
                'dma@7c400000 { reg = <0x7c400000 0x1000>; status = "okay"; }; }; };\n',
                encoding="utf-8",
            )
            base_before = base_dts.read_bytes()
            subprocess.run([dtc, "-@", "-I", "dts", "-O", "dtb", "-o", str(base_dtb), str(base_dts)], check=True)
            subprocess.run([dtc, "-@", "-I", "dts", "-O", "dtb", "-o", str(overlay_dtb), str(overlay)], check=True)
            subprocess.run([fdtoverlay, "-i", str(base_dtb), "-o", str(merged_dtb), str(overlay_dtb)], check=True)
            self.assertEqual(base_dts.read_bytes(), base_before, "overlay must not modify its base input")
            disabled_statuses = {}
            for node in ("/fpga-axi@0/i2c@41600000", "/fpga-axi@0/mwipcore@43c00000"):
                disabled_statuses[node] = subprocess.run(
                    [fdtget, "-t", "s", str(merged_dtb), node, "status"],
                    text=True, capture_output=True, check=True,
                ).stdout.strip()
            dma_status = subprocess.run(
                [fdtget, "-t", "s", str(merged_dtb), "/fpga-axi@0/dma@7c400000", "status"],
                text=True, capture_output=True, check=True,
            ).stdout.strip()
            self.assertEqual(disabled_statuses, {
                "/fpga-axi@0/i2c@41600000": "disabled",
                "/fpga-axi@0/mwipcore@43c00000": "disabled",
            })
            self.assertEqual(dma_status, "okay", "the raw-IQ DMA node must remain untouched")

    def test_frs_dma_topology_preserves_vendor_raw_iq_path(self) -> None:
        tcl = (ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl").read_text()
        self.assertIn('axi_ad9361_adc_dma/fifo_wr', tcl)
        self.assertIn('frs_capture_bridge/fifo_wr', tcl)
        self.assertIn('frs_audio_dma/fifo_wr', tcl)
        self.assertIn('frs_audio_dma/m_dest_axi', tcl)
        self.assertIn('frs_audio_dma/s_axi', tcl)
        self.assertIn('sys_ps7/S_AXI_HP0', tcl)
        self.assertIn('0x7c440000', tcl)
        self.assertIn('sys_concat_intc/In14', tcl)
        self.assertIn('disconnect_bd_intf_net $old_net $cpack_if $dma_if', tcl)
        self.assertIn('create_bd_cell -type module -reference frs_fifo_wr_hold_delay frs_raw_iq_hold_delay', tcl)
        self.assertIn('connect_bd_intf_net $cpack_if $hold_in', tcl)
        self.assertIn('connect_bd_intf_net $hold_out $dma_if', tcl)
        self.assertIn('"Vendor raw-IQ FIFO source-to-delay route"', tcl)
        self.assertIn('{util_ad9361_adc_pack/packed_fifo_wr frs_raw_iq_hold_delay/fifo_wr_in}', tcl)
        self.assertIn('"Vendor raw-IQ FIFO delay-to-DMAC route"', tcl)
        self.assertIn('{frs_raw_iq_hold_delay/fifo_wr_out axi_ad9361_adc_dma/fifo_wr}', tcl)
        self.assertIn('"Vendor raw-IQ FIFO source-to-delay route after FRS integration"', tcl)
        self.assertIn('"Vendor raw-IQ FIFO delay-to-DMAC route after FRS integration"', tcl)
        self.assertNotIn('disconnect_bd_net $old_clk_net', tcl)

    def test_invalid_toolchain_fails_before_creating_build_output(self) -> None:
        dtc = shutil.which("dtc")
        if not dtc:
            self.skipTest("dtc is required to create the valid base DTB fixture")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing_builds = {
                path.name for path in (ROOT / "work").glob("frs-linux-image-*")
            }
            vendor = root / "vendor"
            (vendor / ".git").mkdir(parents=True)
            (vendor / "src/linux").mkdir(parents=True)
            (vendor / "src/linux/Makefile").touch()
            boot = root / "boot"
            boot.mkdir()
            (boot / "uImage").touch()
            base_dts = root / "base.dts"
            base_dtb = boot / "devicetree.dtb"
            base_dts.write_text(
                '/dts-v1/; / { amba { slcr@f8000000 { clkc@100 '
                '{ phandle = <2>; #clock-cells = <1>; }; }; }; };\n',
                encoding="utf-8",
            )
            subprocess.run(
                [dtc, "-I", "dts", "-O", "dtb", "-o", str(base_dtb), str(base_dts)],
                check=True,
            )
            env = os.environ.copy()
            env.update(
                FRS_VENDOR_ROOT=str(vendor),
                FRS_BOOT_FILES=str(boot),
                FRS_TOOLCHAIN="typo",
                DTC="/bin/true",
                FDTOVERLAY="/bin/true",
                FDTGET="/bin/true",
            )

            result = subprocess.run(
                ["bash", str(SCRIPT)],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("FRS_TOOLCHAIN must be auto, gcc, or llvm", result.stderr)
            self.assertEqual(
                {path.name for path in (ROOT / "work").glob("frs-linux-image-*")},
                existing_builds,
            )

    def test_rejects_base_clock_phandle_drift_before_creating_build_output(self) -> None:
        dtc = os.environ.get("DTC") or shutil.which("dtc")
        fdtoverlay = os.environ.get("FDTOVERLAY") or shutil.which("fdtoverlay")
        fdtget = os.environ.get("FDTGET") or shutil.which("fdtget")
        if not (dtc and fdtoverlay and fdtget):
            self.skipTest("dtc, fdtoverlay, and fdtget are required for the DT ABI guard test")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vendor = root / "vendor"
            (vendor / ".git").mkdir(parents=True)
            (vendor / "src/linux").mkdir(parents=True)
            (vendor / "src/linux/Makefile").touch()
            boot = root / "boot"
            boot.mkdir()
            (boot / "uImage").write_bytes(b"placeholder")
            base_dts = root / "wrong-clock-phandle.dts"
            base_dtb = boot / "devicetree.dtb"
            base_dts.write_text(
                '/dts-v1/; / { amba { slcr@f8000000 { clkc@100 '
                '{ phandle = <3>; #clock-cells = <1>; }; }; }; };\n',
                encoding="utf-8",
            )
            subprocess.run(
                [dtc, "-I", "dts", "-O", "dtb", "-o", str(base_dtb), str(base_dts)],
                check=True,
            )
            existing_builds = {
                path.name for path in (ROOT / "work").glob("frs-linux-image-*")
            }
            env = os.environ.copy()
            env.update(
                FRS_VENDOR_ROOT=str(vendor),
                FRS_BOOT_FILES=str(boot),
                FRS_TOOLCHAIN="gcc",
                CROSS_COMPILE=str(root / "missing-toolchain-prefix-"),
                FRS_DTB_ONLY="1",
                DTC=dtc,
                FDTOVERLAY=fdtoverlay,
                FDTGET=fdtget,
            )

            result = subprocess.run(
                ["bash", str(SCRIPT)],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("Refusing base DTB", result.stderr)
            self.assertIn("expected /amba/slcr@f8000000/clkc@100 phandle 0x2", result.stderr)
            self.assertEqual(
                {path.name for path in (ROOT / "work").glob("frs-linux-image-*")},
                existing_builds,
            )

    def test_toolchain_selection_and_image_validation_are_explicit(self) -> None:
        script = SCRIPT.read_text()
        self.assertIn('requested_toolchain=${FRS_TOOLCHAIN:-auto}', script)
        self.assertIn('FRS_ALLOW_LLVM_CONFIG_DRIFT:-0', script)
        checker = (ROOT / "ci/check_frs_kernel_config_drift.py").read_text()
        self.assertIn('"CONFIG_STACKPROTECTOR_PER_TASK"', checker)
        self.assertIn('ci/check_frs_kernel_config_drift.py', script)
        self.assertIn('ci/prepare_adi_linux_source.py', script)
        self.assertIn('"linux_source_provenance": json.loads(', script)
        self.assertIn('"linux_source_commit"', script)
        self.assertIn('FRS_LINUX_SOURCE_CACHE', script)
        self.assertIn('linux_src_rel=${linux_src#"$repo_root"/}', script)
        self.assertIn('apply --check --no-index --directory="$linux_src_rel"', script)
        self.assertIn("0002-frs-audio-iio-endpoint.patch", script)
        self.assertIn("0003-linux-5.15.94-page-allocator-free-race.patch", script)
        self.assertIn('"kernel_allocator_fix_applied": True', script)
        self.assertIn('"kernel_allocator_fix_sha256": digest(allocator_fix)', script)
        self.assertNotIn('"$script_dir/0001-cf-axi-adc-frs-payload-iio.patch"', script)
        self.assertIn("CONFIG_FRS_AUDIO_IIO=y", script)
        self.assertIn("cf-ad9361-lpc@79020000", script)
        self.assertIn("base_clock_phandle", script)
        self.assertIn("base_clock_cells", script)
        self.assertIn("Refusing DTB that relabels the stock raw-IQ endpoint", script)
        self.assertIn("dma@7c440000", script)
        self.assertIn('!= "0 3a 4"', script)
        self.assertIn('!= "2 10"', script)
        self.assertIn('"$audio_dma_ref" != "$audio_dma_phandle 0"', script)
        self.assertIn('"$raw_dma_ref" != "$raw_dma_phandle 0"', script)
        self.assertIn('grep -aFq "$driver_marker" "$kernel_out/vmlinux"', script)
        self.assertIn('CONFIG_CF_AXI_ADC', script)
        self.assertIn('llvm_target=${FRS_LLVM_TARGET:-arm-linux-gnueabihf-}', script)
        self.assertIn('make_toolchain_args=(CROSS_COMPILE="$cross_compile")', script)
        self.assertIn('make_toolchain_args=(LLVM=1 CROSS_COMPILE="$llvm_target")', script)
        self.assertIn('dumpimage -l "$build_root/uImage"', script)
        self.assertIn('"toolchain": toolchain if kernel_built else "none"', script)
        self.assertIn('"EXPERIMENTAL_CONFIG_DRIFT" if config_drift', script)
        self.assertIn("[[ $first_line == '#!'* ]]", script)

    def test_page_allocator_upstream_fix_is_applied_and_verified_fail_closed(self) -> None:
        script = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("0003-linux-5.15.94-page-allocator-free-race.patch", script)
        self.assertIn("ci/check_frs_page_alloc_fix.py", script)
        self.assertIn('apply --check --no-index --directory="$linux_src_rel"', script)

        verifier = ROOT / "ci/check_frs_page_alloc_fix.py"
        fixed_source = """void __free_pages(struct page *page, unsigned int order)
{
\t/* get PageHead before we drop reference */
\tint head = PageHead(page);

\tif (put_page_testzero(page))
\t\tfree_the_page(page, order);
\telse if (!head)
\t\twhile (order-- > 0)
\t\t\tfree_the_page(page + (1 << order), order);
}
EXPORT_SYMBOL(__free_pages);
"""
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "page_alloc.c"
            source.write_text(fixed_source, encoding="utf-8")
            accepted = subprocess.run(
                ["python3", str(verifier), str(source)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)

            source.write_text(fixed_source.replace("int head = PageHead(page);\n", ""), encoding="utf-8")
            rejected_old = subprocess.run(
                ["python3", str(verifier), str(source)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(rejected_old.returncode, 1)
            self.assertIn("exactly once", rejected_old.stderr)

            source.write_text(
                fixed_source.replace("int head = PageHead(page);", "int head = PageHead(page);\n\tint duplicate = PageHead(page);"),
                encoding="utf-8",
            )
            rejected_duplicate = subprocess.run(
                ["python3", str(verifier), str(source)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(rejected_duplicate.returncode, 1)
            self.assertIn("expected one PageHead call", rejected_duplicate.stderr)

    def test_config_drift_checker_only_allows_compiler_delta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stock = Path(tmp) / "stock.config"
            built = Path(tmp) / "built.config"
            stock.write_text(
                "CONFIG_STACKPROTECTOR_PER_TASK=y\nCONFIG_STACKPROTECTOR_STRONG=y\n",
                encoding="utf-8",
            )
            built.write_text(
                "# CONFIG_STACKPROTECTOR_PER_TASK is not set\n"
                "CONFIG_STACKPROTECTOR_STRONG=y\nCONFIG_CC_IS_CLANG=y\n",
                encoding="utf-8",
            )
            checker = ROOT / "ci/check_frs_kernel_config_drift.py"

            allowed = subprocess.run(
                ["python3", str(checker), str(stock), str(built)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
            self.assertIn("CONFIG_STACKPROTECTOR_PER_TASK", allowed.stdout)

            built.write_text(
                "CONFIG_STACKPROTECTOR_STRONG=y\nCONFIG_FRS_AUDIO_IIO=y\n",
                encoding="utf-8",
            )
            expected_frs_delta = subprocess.run(
                ["python3", str(checker), str(stock), str(built)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(expected_frs_delta.returncode, 0, expected_frs_delta.stderr)
            self.assertIn("CONFIG_FRS_AUDIO_IIO", expected_frs_delta.stdout)

            built.write_text(
                "# CONFIG_STACKPROTECTOR_PER_TASK is not set\n"
                "CONFIG_STACKPROTECTOR_STRONG=y\nCONFIG_UNRELATED_FEATURE=y\n",
                encoding="utf-8",
            )
            rejected = subprocess.run(
                ["python3", str(checker), str(stock), str(built)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(rejected.returncode, 1)
            self.assertIn("CONFIG_UNRELATED_FEATURE", rejected.stderr)


if __name__ == "__main__":
    unittest.main()
