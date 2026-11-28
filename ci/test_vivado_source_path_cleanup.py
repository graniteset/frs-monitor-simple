from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


BUILD_SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "fpga/plutosky_r2/build_frs_dma_image.tcl"
)


class VivadoSourcePathCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.script = BUILD_SCRIPT.read_text(encoding="utf-8")

    def test_stale_timing_constraint_is_removed_before_current_one_is_added(self) -> None:
        helper = (BUILD_SCRIPT.parent / "configure_clg400_profile_xdcs.tcl").read_text(encoding="utf-8")
        self.assertIn('string match "${work_root}/*" $project_dir', helper)
        self.assertIn("lappend basenames clg400_ad936x_provisional_io_timing.xdc", helper)
        self.assertIn("if {[llength $stale]} { remove_files $stale }", helper)
        self.assertIn("# remove_files only removes these owned XDC references", helper)
        self.assertIn("add_files -fileset constrs_1 -norecurse $xdc", helper)
        self.assertIn('set timing_xdc [file join $script_dir clg400_ad936x_provisional_io_timing.xdc]', self.script)

    def test_generated_clock_assertions_read_synthesis_consumed_gen_tree(self) -> None:
        self.assertIn(
            "frs_clg400_frs.gen sources_1 bd system ipshared", self.script
        )
        self.assertIn("system_axi_ad9361_0 system_axi_ad9361_0.xml", self.script)
        self.assertIn('set metadata_reference "../../ipshared/$source_relative"', self.script)
        self.assertNotIn("frs_clg400_frs.ip_user_files bd system ipshared", self.script)
        self.assertIn("Generated AXI_AD9361 sources do not use the required BUFIO RX capture clock", self.script)

    def test_profile_xdcs_are_implementation_only_and_configured_before_runs(self) -> None:
        helper = (BUILD_SCRIPT.parent / "configure_clg400_profile_xdcs.tcl").read_text(encoding="utf-8")
        self.assertIn("set_property USED_IN_SYNTHESIS false $installed", helper)
        self.assertIn("set_property USED_IN_IMPLEMENTATION true $installed", helper)
        self.assertIn("set_property PROCESSING_ORDER $order $installed", helper)
        self.assertIn("list $early_xdc EARLY $timing_xdc LATE", helper)
        scripts = (
            self.script,
            (BUILD_SCRIPT.parent / "apply_provisional_io_timing.tcl").read_text(encoding="utf-8"),
            (BUILD_SCRIPT.parent / "reimplement_frs_candidate.tcl").read_text(encoding="utf-8"),
            (BUILD_SCRIPT.parent / "route_vendor_baseline.tcl").read_text(encoding="utf-8"),
        )
        for script in scripts:
            with self.subTest(script=script[:80]):
                self.assertIn("source [file join $script_dir configure_clg400_profile_xdcs.tcl]", script)
                self.assertIn("frs_configure_clg400_profile_xdcs", script)
                install = script.index("frs_configure_clg400_profile_xdcs")
                later_run_positions = [
                    pos for marker in ("launch_runs synth_1", "reset_run synth_1", "reset_run impl_1")
                    if (pos := script.find(marker, install)) >= 0
                ]
                self.assertTrue(later_run_positions, "profile XDCs must be installed before synthesis/implementation")
                self.assertLess(install, min(later_run_positions))

    def test_clock_only_early_xdc_and_late_io_xdc_are_split(self) -> None:
        early = (BUILD_SCRIPT.parent / "clg400_rx_clock_early.xdc").read_text(encoding="utf-8")
        late = (BUILD_SCRIPT.parent / "clg400_ad936x_provisional_io_timing.xdc").read_text(encoding="utf-8")
        active_early = [line.strip() for line in early.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        self.assertEqual(
            active_early,
            ["create_clock -name rx_clk -period 39.063 [get_ports rx_clk_in_p]"],
        )
        self.assertNotIn("create_clock -name rx_clk", late)
        executable_lines = [
            line.strip() for line in late.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        self.assertFalse(
            any(line.startswith("set_clock_groups") for line in executable_lines),
            "a broad clock group overrides scoped vendor/XPM CDC max-delay constraints",
        )
        self.assertIn("Do not add a blanket clock", late)
        self.assertIn("path-specific datapath-only CDC constraints active", late)
        self.assertFalse(any(line.startswith("set_false_path") for line in executable_lines))
        self.assertIn("set_input_delay", late)
        self.assertIn("create_generated_clock -name tx_fb_clk", late)

    def test_legacy_rx_clock_cleanup_is_confined_to_disposable_project_copy(self) -> None:
        helper = (BUILD_SCRIPT.parent / "remove_legacy_rx_clock.tcl").read_text(encoding="utf-8")
        self.assertIn('string match "${project_dir}/*" $path', helper)
        self.assertIn("Expected exactly one legacy 4.000 ns rx_clk line and no cleanup marker", helper)
        self.assertIn(r"4\.000", helper)
        self.assertIn("39.063 ns rx_clk is defined by the clock-only EARLY profile XDC", helper)
        self.assertIn("if {$legacy_matches == 0 && $marker_matches == 1}", helper)
        self.assertIn("if {$legacy_matches != 1 || $marker_matches != 0}", helper)
        for script_name in (
            "build_frs_dma_image.tcl",
            "apply_provisional_io_timing.tcl",
            "reimplement_frs_candidate.tcl",
            "route_vendor_baseline.tcl",
        ):
            with self.subTest(script=script_name):
                script = (BUILD_SCRIPT.parent / script_name).read_text(encoding="utf-8")
                self.assertIn("remove_legacy_rx_clock.tcl", script)
                self.assertIn("frs_remove_legacy_rx_clock", script)
                self.assertLess(script.index("frs_remove_legacy_rx_clock"), script.index("frs_configure_clg400_profile_xdcs"))

    def test_rx_clock_cleanup_is_idempotent_and_rejects_ambiguous_inputs(self) -> None:
        tclsh = shutil.which("tclsh")
        if tclsh is None:
            self.skipTest("tclsh is unavailable")
        helper_path = BUILD_SCRIPT.parent / "remove_legacy_rx_clock.tcl"
        legacy = "create_clock -period 4.000 -name rx_clk [get_ports rx_clk_in_p]"
        marker = "# FRS CLG400 profile: 39.063 ns rx_clk is defined by the clock-only EARLY profile XDC."

        def run_helper(source: str, calls: int = 1) -> tuple[subprocess.CompletedProcess[str], str]:
            with tempfile.TemporaryDirectory(prefix="frs-rx-clock-test-") as temporary:
                project = Path(temporary)
                board_xdc = project / "projects/fmcomms2/zc702/system_constr.xdc"
                board_xdc.parent.mkdir(parents=True)
                board_xdc.write_text(source, encoding="utf-8")
                tcl = [
                    f"set test_xdc {{{board_xdc}}}",
                    f"set test_project {{{project}}}",
                    "proc get_files {args} { global test_xdc; return [list $test_xdc] }",
                    "proc get_property {property object} { return $object }",
                    f"source {{{helper_path}}}",
                ]
                tcl.extend(
                    "if {[catch {frs_remove_legacy_rx_clock $test_project} error]} { puts stderr $error; exit 3 }"
                    for _ in range(calls)
                )
                result = subprocess.run(
                    [tclsh], input="\n".join(tcl) + "\n", text=True,
                    capture_output=True, check=False,
                )
                return result, board_xdc.read_text(encoding="utf-8")

        result, cleaned = run_helper(f"header\n{legacy}\n", calls=2)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(cleaned.count(marker), 1)
        self.assertNotIn(legacy, cleaned)
        self.assertIn("FRS_LEGACY_RX_CLOCK_ALREADY_CLEAN=", result.stdout)

        invalid_sources = {
            "unknown": "header\n",
            "duplicate legacy": f"{legacy}\n{legacy}\n",
            "mixed": f"{legacy}\n{marker}\n",
            "duplicate marker": f"{marker}\n{marker}\n",
        }
        for label, source in invalid_sources.items():
            with self.subTest(input=label):
                result, _ = run_helper(source)
                self.assertNotEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
