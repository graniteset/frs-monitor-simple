from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class FrsBitstreamGatingTests(unittest.TestCase):
    def test_vivado_route_requires_a_protected_branch_and_exact_sha(self) -> None:
        workflow = (ROOT / ".github/workflows/vivado-frs-route.yml").read_text()
        validation = workflow.split("- name: Verify the explicitly selected reviewed branch and commit", 1)[1].split("- uses: actions/checkout", 1)[0]
        self.assertIn('[[ "$GITHUB_REF_TYPE" == "branch" ]]', validation)
        self.assertIn("REF_PROTECTED: ${{ github.ref_protected }}", validation)
        self.assertIn('[[ "$REF_PROTECTED" == "true" ]]', validation)
        self.assertIn('[[ "${CONFIRM_SHA,,}" == "${GITHUB_SHA,,}" ]]', validation)
        self.assertIn("vivado-ooc", workflow)

    def test_ooc_runner_requires_a_protected_branch_and_exact_sha(self) -> None:
        workflow = (ROOT / ".github/workflows/vivado-ooc.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("confirm_sha:", workflow)
        self.assertIn("REF_PROTECTED: ${{ github.ref_protected }}", workflow)
        self.assertIn('[[ "$REF_PROTECTED" == "true" ]]', workflow)
        self.assertIn('[[ "${CONFIRM_SHA,,}" == "${GITHUB_SHA,,}" ]]', workflow)

    def test_public_fpga_ci_runs_all_python_validators_with_dtc_available(self) -> None:
        workflow = (ROOT / ".github/workflows/fpga.yml").read_text()
        self.assertIn("device-tree-compiler", workflow)
        self.assertIn("python3 -m unittest discover -s ci -p 'test_*.py'", workflow)
        self.assertIn("pull_request:", workflow)

    def test_build_routes_repairs_and_saves_checkpoint_without_bitgen(self) -> None:
        script = (ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl").read_text()
        self.assertIn("launch_runs impl_1 -to_step route_design", script)
        self.assertIn("phys_opt_design -aggressive_hold_fix", script)
        self.assertIn("set hold_repair_target_ns 0.300", script)
        self.assertIn("report_bus_skew -warn_on_violation", script)
        self.assertIn("set hold_acceptance_floor_ns 0.150", script)
        self.assertIn("set_clock_uncertainty -hold $hold_repair_target_ns", script)
        self.assertIn("set_clock_uncertainty -hold 0.000", script)
        self.assertLess(
            script.index("set_clock_uncertainty -hold $hold_repair_target_ns"),
            script.index("phys_opt_design -aggressive_hold_fix"),
        )
        self.assertLess(
            script.index("phys_opt_design -aggressive_hold_fix"),
            script.index("set_clock_uncertainty -hold 0.000"),
        )
        self.assertIn("frs_impl_hold_fixed.dcp", script)
        self.assertNotIn("write_bitstream", script)

    def test_hold_repair_targets_exact_low_slack_clocks_and_restores_them(self) -> None:
        for relative in (
            "fpga/plutosky_r2/build_frs_dma_image.tcl",
            "fpga/plutosky_r2/reimplement_frs_candidate.tcl",
        ):
            script = (ROOT / relative).read_text()
            with self.subTest(script=relative):
                self.assertIn(
                    "set hold_repair_clock_names [list rx_clk clk_div_sel_0_s clk_div_sel_1_s]",
                    script,
                )
                self.assertIn("set hold_clock_objects [get_clocks -quiet $hold_clock_name]", script)
                self.assertIn("if {[llength $hold_clock_objects] != 1}", script)
                self.assertIn("lappend hold_repair_clocks [lindex $hold_clock_objects 0]", script)
                target_loop = (
                    "foreach hold_clock $hold_repair_clocks {\n"
                    "  set_clock_uncertainty -hold $hold_repair_target_ns $hold_clock\n}"
                )
                restore_loop = (
                    "foreach hold_clock $hold_repair_clocks {\n"
                    "  set_clock_uncertainty -hold 0.000 $hold_clock\n}"
                )
                self.assertIn(target_loop, script)
                self.assertIn(restore_loop, script)
                self.assertLess(script.index(target_loop), script.index("phys_opt_design -aggressive_hold_fix"))
                self.assertLess(script.index("phys_opt_design -aggressive_hold_fix"), script.index(restore_loop))
                self.assertNotIn("$rx_hold_clock", script)

    def test_failed_route_still_saves_diagnostics_before_refusing_candidate(self) -> None:
        script = (ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl").read_text()
        slack_gate = script.index("if {$setup_slack < 0.0 || $hold_slack < $hold_acceptance_floor_ns}")
        for artifact in (
            "report_timing_summary",
            "report_drc",
            "report_methodology",
            "report_bus_skew",
            "report_utilization",
            "report_cdc -details",
            "report_clock_interaction",
            "report_power",
            "write_checkpoint -force $routed_dcp",
        ):
            with self.subTest(artifact=artifact):
                self.assertLess(script.index(artifact), slack_gate)
        self.assertIn("Diagnostic reports and DCP were saved.", script)

    def test_adc_reset_release_is_synchronized_to_the_rx_clock(self) -> None:
        script = (ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl").read_text()
        self.assertIn("frs_adc_rstgen/slowest_sync_clk", script)
        self.assertIn("frs_adc_rstgen/ext_reset_in", script)
        self.assertIn("set_property CONFIG.CONST_VAL 1 $clocks_locked", script)
        self.assertIn("frs_clocks_locked/dout", script)
        self.assertIn("sys_rstgen/dcm_locked", script)
        self.assertIn("frs_adc_rstgen/peripheral_aresetn adc_resetn", script)
        self.assertIn("sys_rstgen/peripheral_aresetn dsp_resetn", script)
        self.assertNotIn("sys_rstgen/peripheral_aresetn adc_resetn", script)

    def test_ci_report_gate_precedes_bitgen_and_artifact_copy(self) -> None:
        workflow = (ROOT / ".github/workflows/vivado-frs-route.yml").read_text()
        gate = workflow.index("python3 ci/check_vivado_route_reports.py")
        gate_result = workflow.index('echo "Routed timing/DRC gates passed for $profile."', gate)
        gate_failure = workflow.index('echo "Routed timing/DRC gates failed for $profile."', gate)
        failure_continue = workflow.index("continue", gate_failure)
        bitstream_output = workflow.index("FRS_BITSTREAM_OUT=", gate)
        bitgen = workflow.index("-source fpga/plutosky_r2/write_frs_bitstream.tcl", gate)

        # The parser's failure arm must leave the per-profile loop before the
        # second Vivado process is configured or invoked. Since artifact upload
        # uses the per-profile directory, this also ensures a failed gate cannot
        # leave a .bit in the uploaded artifact.
        self.assertLess(gate, gate_result)
        self.assertLess(gate, gate_failure)
        self.assertLess(gate_failure, failure_continue)
        self.assertLess(failure_continue, bitstream_output)
        self.assertLess(bitstream_output, bitgen)
        self.assertNotIn("system_top.bit", workflow[gate:failure_continue])
        self.assertLess(gate, bitgen)
        self.assertIn('"$profile_dir/system_top.bit"', workflow)
        self.assertIn("$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-$GITHUB_SHA", workflow)
        self.assertIn("path: work/vivado-frs-route/${{ github.run_id }}-${{ github.run_attempt }}-${{ github.sha }}/", workflow)

    def test_run_manifest_binds_gate_and_bitgen_to_same_evidence(self) -> None:
        workflow = (ROOT / ".github/workflows/vivado-frs-route.yml").read_text()
        gate = workflow.index("python3 ci/check_vivado_route_reports.py")
        bitgen = workflow.index("-source fpga/plutosky_r2/write_frs_bitstream.tcl")
        for identity in (
            "--evidence-manifest",
            "--run-id",
            "--run-attempt",
            "--source-sha",
            "--test-mode",
            "--profile",
            "--build-started-ns",
            "--vendor-input-sha256",
            "--adi-input-sha256",
            "--checkpoint",
        ):
            with self.subTest(identity=identity):
                self.assertIn(identity, workflow[gate:bitgen])
        tcl = (ROOT / "fpga/plutosky_r2/write_frs_bitstream.tcl").read_text()
        self.assertIn("route_evidence.py", tcl)
        self.assertIn("$evidence_verifier verify", tcl)
        self.assertIn("check_vivado_route_reports.py", tcl)
        self.assertLess(tcl.index("strict routed report gate failed"), tcl.index("open_checkpoint $final_dcp"))
        self.assertLess(tcl.index("open_checkpoint $final_dcp"), tcl.index("write_bitstream -force"))
        self.assertIn("route-evidence.json", workflow)
        self.assertIn("ROUTE_EVIDENCE_SHA256", workflow)
        self.assertIn('FRS_EARLY_CLOCK_XDC="$profile_dir/inputs/clg400_rx_clock_early.xdc"', workflow)
        self.assertIn("profile_xdc_sha256", (ROOT / "ci/route_evidence.py").read_text())

    def test_negative_slack_preserves_diagnostics_but_cannot_reach_bitgen(self) -> None:
        build = (ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl").read_text()
        workflow = (ROOT / ".github/workflows/vivado-frs-route.yml").read_text()
        route_fail = build.index('if {$setup_slack < 0.0 || $hold_slack < $hold_acceptance_floor_ns}')
        self.assertLess(build.index('puts "FRS_ROUTED_DCP=$routed_dcp"'), route_fail)
        self.assertLess(build.index('puts "FRS_CANDIDATE_XPR=$candidate_xpr"'), route_fail)
        self.assertLess(build.index("write_checkpoint -force $routed_dcp"), route_fail)

        nonzero = workflow.index('if (( vivado_status != 0 )); then')
        candidate = workflow.index('candidate_xpr=$(sed -n', nonzero)
        manifest = workflow.index('python3 ci/route_evidence.py create', candidate)
        strict_gate = workflow.index('python3 ci/check_vivado_route_reports.py', manifest)
        refusal = workflow.index('Strict route gate passed, but Vivado returned nonzero; preserve evidence and refuse bitgen.', strict_gate)
        bitgen = workflow.index('FRS_BITSTREAM_OUT=', refusal)
        self.assertLess(nonzero, candidate)
        self.assertLess(candidate, manifest)
        self.assertLess(manifest, strict_gate)
        self.assertLess(strict_gate, refusal)
        self.assertLess(refusal, bitgen)
        self.assertIn('continue', workflow[refusal:bitgen])

    def test_reruns_are_isolated_and_partial_route_outputs_are_archived(self) -> None:
        workflow = (ROOT / ".github/workflows/vivado-frs-route.yml").read_text()
        self.assertIn("$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-$GITHUB_SHA", workflow)
        missing_report = workflow.index('if (( reports_ok == 0 ))')
        continue_on_incomplete = workflow.index("continue", missing_report)
        self.assertLess(workflow.index('find "$reports" -maxdepth 1 -type f'), missing_report)
        self.assertLess(workflow.index('cp -p -- "$routed_dcp"'), missing_report)
        self.assertLess(missing_report, continue_on_incomplete)

    def test_vivado_ci_documents_per_profile_provenance_and_recheck(self) -> None:
        docs = " ".join((ROOT / "fpga/plutosky_r2/VIVADO_CI.md").read_text().split())
        for item in (
            "route-evidence.json",
            "GitHub run ID/attempt",
            "source commit",
            "FRS_TEST_MODE",
            "build-start",
            "SHA-256",
            "filesystem modification timestamp",
            "both active profile XDCs",
            "vendor-project and ADI IP catalog tree SHA-256 values",
            "candidate XPR",
            "repeats both provenance verification and the strict report gate",
            "cannot reach bitgen",
        ):
            with self.subTest(item=item):
                self.assertIn(item, docs)

    def test_bitgen_script_fails_closed_on_negative_setup_or_hold_slack(self) -> None:
        script = (ROOT / "fpga/plutosky_r2/write_frs_bitstream.tcl").read_text()
        gate = script.index("if {$setup_slack < 0.0 || $hold_slack < $hold_acceptance_floor_ns}")
        bitgen = script.index("write_bitstream -force")
        self.assertLess(gate, bitgen)
        self.assertIn("FRS_FINAL_DCP", script)
        self.assertIn("FRS_BITSTREAM_OUT", script)

    def test_reimplementation_route_never_generates_a_bitstream_before_ci_gate(self) -> None:
        script = (ROOT / "fpga/plutosky_r2/reimplement_frs_candidate.tcl").read_text()
        self.assertNotIn("write_bitstream", script)
        gate = script.index("if {$setup_slack < 0.0 || $hold_slack < $hold_acceptance_floor_ns}")
        for report in ("report_timing_summary", "report_drc", "report_methodology", "report_cdc -details"):
            with self.subTest(report=report):
                self.assertLess(script.index(report), gate)
        self.assertIn("Diagnostic reports and DCP were saved.", script)


if __name__ == "__main__":
    unittest.main()
