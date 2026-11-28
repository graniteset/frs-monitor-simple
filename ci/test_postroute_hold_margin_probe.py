from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PostrouteHoldMarginProbeTests(unittest.TestCase):
    def test_probe_accepts_only_validated_exact_clock_names(self) -> None:
        script = (ROOT / "fpga/plutosky_r2/postroute_hold_margin_probe.tcl").read_text()
        self.assertIn("set requested_clock_names {rx_clk clk_div_sel_0_s clk_div_sel_1_s}", script)
        self.assertIn("split $::env(FRS_HOLD_CLOCKS) ,", script)
        self.assertIn(r"regexp {^[A-Za-z][A-Za-z0-9_]*$} $clock_name", script)
        self.assertIn("dict exists $seen_clock_names $clock_name", script)
        self.assertIn("get_clocks -quiet $clock_name", script)
        self.assertIn("[get_property NAME $clock_obj] ne $clock_name", script)
        self.assertIn('puts "FRS_PROBE_REPAIR_CLOCKS=$requested_clock_names"', script)

    def test_probe_restores_constraints_before_final_reports_and_never_bitgens(self) -> None:
        script = (ROOT / "fpga/plutosky_r2/postroute_hold_margin_probe.tcl").read_text()
        target = "set_clock_uncertainty -hold $target_ns $repair_clocks"
        repair = "phys_opt_design -aggressive_hold_fix"
        restore = "set_clock_uncertainty -hold 0.000 $repair_clocks"
        report = "report_timing_summary -check_timing_verbose"
        self.assertLess(script.index(target), script.index(repair))
        self.assertLess(script.index(repair), script.index(restore))
        self.assertLess(script.index(restore), script.index(report))
        self.assertIn("write_checkpoint -force", script)
        self.assertNotIn("write_bitstream", script)


if __name__ == "__main__":
    unittest.main()
