from __future__ import annotations

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
ROUTE_REPORTS = (
    "frs_cdc_details.rpt",
    "frs_clock_interaction.rpt",
    "frs_impl_bus_skew.rpt",
)


class VivadoRouteDiagnosticsTests(unittest.TestCase):
    def test_normal_route_and_reroute_generate_detailed_cdc_reports(self) -> None:
        scripts = (
            ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl",
            ROOT / "fpga/plutosky_r2/reimplement_frs_candidate.tcl",
        )
        for script_path in scripts:
            with self.subTest(script=script_path.name):
                script = script_path.read_text(encoding="utf-8")
                self.assertIn("report_cdc -details", script)
                self.assertIn("report_clock_interaction", script)
                for report in ROUTE_REPORTS:
                    self.assertIn(report, script)

    def test_ci_requires_and_preserves_diagnostic_reports(self) -> None:
        workflow = (ROOT / ".github/workflows/vivado-frs-route.yml").read_text(
            encoding="utf-8"
        )
        report_check = next(
            line for line in workflow.splitlines()
            if "for report in frs_impl_timing.rpt" in line
        )
        for report in ROUTE_REPORTS:
            self.assertIn(report, report_check)

        # CI copies every report that exists, plus the routed DCP, before the
        # incomplete-report branch. Partial failures remain useful diagnostics.
        report_copy = workflow.index('find "$reports" -maxdepth 1 -type f')
        dcp_copy = workflow.index('cp -p -- "$routed_dcp" "$profile_dir/frs_impl_hold_fixed.dcp"')
        incomplete = workflow.index('if (( reports_ok == 0 ))')
        continue_on_incomplete = workflow.index("continue", incomplete)
        self.assertLess(report_copy, incomplete)
        self.assertLess(dcp_copy, incomplete)
        self.assertLess(incomplete, continue_on_incomplete)
        self.assertIn("reports/* > SHA256SUMS", workflow)


if __name__ == "__main__":
    unittest.main()
