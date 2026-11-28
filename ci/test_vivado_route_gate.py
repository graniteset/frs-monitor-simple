from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ci.check_vivado_route_reports import (
    check_bus_skew,
    check_drc,
    check_methodology,
    check_output_delay_exceptions,
    check_timing,
)


PASS_TIMING = """\
Design Timing Summary
    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
    -------      -------  ---------------------  -------------------      -------      -------  ---------------------  -------------------     --------     --------  ----------------------  --------------------
      0.100        0.000                      0                 10000        0.200        0.000                      0                10000        0.200        0.000                       0                 10000
All user specified timing constraints are met.
1. checking no_clock (0)
2. checking unconstrained_internal_endpoints (0)
3. checking no_input_delay (0)
4. checking no_output_delay (0)
5. checking partial_input_delay (0)
6. checking partial_output_delay (0)

4. checking no_output_delay (0)
-------------------------------
 There are 0 ports with no output delay specified. (HIGH)

 There are 0 ports with no output delay but with a timing clock defined on it or propagating through it (LOW)

 There are 0 ports with no output delay but user has a false path constraint
"""

TIMING_WITH_DOCUMENTED_EXCEPTIONS = PASS_TIMING.replace(
    "no_output_delay (0)", "no_output_delay (3)"
).replace(
    "There are 0 ports with no output delay specified. (HIGH)",
    "There are 2 ports with no output delay specified. (HIGH)\n\nenable\ntxnrx",
).replace(
    "There are 0 ports with no output delay but with a timing clock defined on it or propagating through it (LOW)",
    "There is 1 port with no output delay but with a timing clock defined on it or propagating through it (LOW)\n\ntx_clk_out_p",
).replace(
    "All user specified timing constraints are met.",
    "All user specified timing constraints are met.\n\n"
    "| Clock Summary\n| -------------\n"
    "Clock              Waveform(ns)         Period(ns)      Frequency(MHz)\n"
    "-----              ------------         ----------      --------------\n"
    "rx_clk             {0.000 19.531}       39.063          25.600\n"
    "  tx_fb_clk        {19.531 39.063}      39.063          25.600\n\n"
    "| Intra Clock Table",
)

PASS_CONSTRAINTS = """\
# expected source-synchronous AD9363 feedback clock
create_generated_clock -name tx_fb_clk -source [get_ports rx_clk_in_p] \\
  -divide_by 1 -invert [get_ports tx_clk_out_p]
"""

PASS_FRS_CONSTRAINTS = """\
# This intentionally replaces the inherited maximum-rate 250 MHz clock.
create_clock -name rx_clk -period 39.063 [get_ports rx_clk_in_p]
""" + PASS_CONSTRAINTS

PASS_DRC = """\
Report DRC
1. REPORT SUMMARY
| Rule | Severity | Description | Checks |
|------|----------|-------------|--------|
| LUTAR-1 | Warning | harmless warning | 1 |
"""

PASS_METHODOLOGY = """\
Report Methodology
1. REPORT SUMMARY
| Rule | Severity | Description | Checks |
|------|----------|-------------|--------|
| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |
"""

PASS_BUS_SKEW = """\
Bus Skew Report
Table of Contents
-----------------
1. Bus Skew Report Summary
2. Bus Skew Report Per Constraint

1. Bus Skew Report Summary
--------------------------
Id  Position  From  To  Corner  Requirement(ns)  Actual(ns)  Slack(ns)
--  --------  ----  --  ------  ---------------  ----------  ---------
1   133       source cells   destination cells
                                              Slow  10.000  0.682  9.318

2. Bus Skew Report Per Constraint
---------------------------------
"""


class VivadoRouteGateTests(unittest.TestCase):
    def write(self, root: Path, name: str, text: str) -> Path:
        path = root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_accepts_positive_slack_zero_violations_and_constrained_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(check_timing(self.write(root, "timing.rpt", PASS_TIMING)), [])

    def test_bus_skew_report_requires_every_configured_crossing_to_pass(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(check_bus_skew(self.write(root, "bus-skew.rpt", PASS_BUS_SKEW)), [])
            failing = PASS_BUS_SKEW.replace("10.000  0.682  9.318", "10.000  10.200  -0.200")
            errors = check_bus_skew(self.write(root, "bus-skew-fail.rpt", failing))
            self.assertTrue(any("violates its constraint" in error for error in errors), errors)
            self.assertTrue(check_bus_skew(self.write(root, "bus-skew-empty.rpt", "Bus Skew Report\n")))

    def test_accepts_only_the_documented_control_and_generated_feedback_clock_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            timing = self.write(root, "timing.rpt", TIMING_WITH_DOCUMENTED_EXCEPTIONS)
            constraints = self.write(root, "timing.xdc", PASS_CONSTRAINTS)
            self.assertEqual(check_timing(timing, constraints), [])
            errors, notes = check_output_delay_exceptions(timing.read_text(), constraints)
            self.assertEqual(errors, [])
            self.assertTrue(any("enable and txnrx" in note and "tx_fb_clk" in note for note in notes), notes)

    def test_rejects_any_additional_unconstrained_output(self) -> None:
        broken = TIMING_WITH_DOCUMENTED_EXCEPTIONS.replace(
            "enable\ntxnrx", "enable\ntxnrx\nfrs_audio_out"
        ).replace("no_output_delay (3)", "no_output_delay (4)")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            errors = check_timing(
                self.write(root, "timing.rpt", broken),
                self.write(root, "timing.xdc", PASS_CONSTRAINTS),
            )
        self.assertTrue(any("frs_audio_out" in error for error in errors), errors)

    def test_rejects_another_unconstrained_output_with_a_clock(self) -> None:
        broken = TIMING_WITH_DOCUMENTED_EXCEPTIONS.replace(
            "tx_clk_out_p", "mystery_clock_out"
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            errors = check_timing(
                self.write(root, "timing.rpt", broken),
                self.write(root, "timing.xdc", PASS_CONSTRAINTS),
            )
        self.assertTrue(any("mystery_clock_out" in error for error in errors), errors)

    def test_rejects_feedback_clock_exception_without_matching_generated_clock_constraint(self) -> None:
        wrong_xdc = PASS_CONSTRAINTS.replace("-invert [get_ports tx_clk_out_p]", "[get_ports tx_clk_out_p]")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            errors = check_timing(
                self.write(root, "timing.rpt", TIMING_WITH_DOCUMENTED_EXCEPTIONS),
                self.write(root, "timing.xdc", wrong_xdc),
            )
        self.assertTrue(any("not verified as the generated inverted tx_fb_clk" in error for error in errors), errors)

    def test_rejects_feedback_clock_exception_if_report_does_not_show_rx_inverted_waveform(self) -> None:
        wrong_timing = TIMING_WITH_DOCUMENTED_EXCEPTIONS.replace(
            "{19.531 39.063}      39.063", "{0.000 19.531}       39.063"
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            errors = check_timing(
                self.write(root, "timing.rpt", wrong_timing),
                self.write(root, "timing.xdc", PASS_CONSTRAINTS),
            )
        self.assertTrue(any("not verified as the generated inverted tx_fb_clk" in error for error in errors), errors)

    def test_rejects_unconstrained_outputs_exempted_by_false_path(self) -> None:
        broken = TIMING_WITH_DOCUMENTED_EXCEPTIONS.replace(
            "There are 0 ports with no output delay but user has a false path constraint",
            "There is 1 port with no output delay but user has a false path constraint\n\nunsafe_output",
        ).replace("no_output_delay (3)", "no_output_delay (4)")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            errors = check_timing(
                self.write(root, "timing.rpt", broken),
                self.write(root, "timing.xdc", PASS_CONSTRAINTS),
            )
        self.assertTrue(any("false-path" in error for error in errors), errors)

    def test_rejects_negative_hold_and_unconstrained_output(self) -> None:
        broken = PASS_TIMING.replace("0.200        0.000", "-0.010       -0.010", 1)
        broken = broken.replace("no_output_delay (0)", "no_output_delay (3)")
        with tempfile.TemporaryDirectory() as temp:
            errors = check_timing(self.write(Path(temp), "timing.rpt", broken))
        self.assertTrue(any("hold slack" in error for error in errors), errors)
        self.assertTrue(any("no_output_delay count mismatch" in error for error in errors), errors)

    def test_rejects_insufficient_but_positive_hold_margin(self) -> None:
        marginal = PASS_TIMING.replace("0.200        0.000", "0.149        0.000", 1)
        with tempfile.TemporaryDirectory() as temp:
            errors = check_timing(self.write(Path(temp), "timing.rpt", marginal))
        self.assertTrue(any("required 0.150 ns margin" in error for error in errors), errors)

    def test_rejects_critical_drc_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(
                Path(temp),
                "drc.rpt",
                PASS_DRC.replace(
                    "| LUTAR-1 | Warning | harmless warning | 1 |",
                    "| RULE-1 | Critical Warning | must be reviewed | 1 |",
                ),
            )
            self.assertTrue(check_drc(path))

    def test_rejects_missing_or_unparseable_summary(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            errors = check_timing(self.write(Path(temp), "timing.rpt", "no timing data"))
        self.assertTrue(errors)

    def test_accepts_only_non_actionable_methodology_lookup_warning(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(Path(temp), "methodology.rpt", PASS_METHODOLOGY)
            errors, notes = check_methodology(path)
            self.assertEqual(errors, [])
            self.assertTrue(any("XDCB-5" in note for note in notes), notes)

    def test_allows_only_documented_clock_override_and_dsp_packing_warnings(self) -> None:
        report = PASS_METHODOLOGY.replace(
            "| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |",
            "| DPIR-1 | Warning | Asynchronous driver check | 486 |\n"
            "| XDCC-4 | Warning | User Clock constraint overwritten with the same name | 1 |\n"
            "| XDCC-8 | Warning | User Clock constraint overwritten on the same source | 1 |\n"
            "| XDCB-5 | Warning | Runtime inefficient way to find pin objects | 7 |",
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = self.write(root, "methodology.rpt", report)
            constraints = self.write(root, "profile.xdc", PASS_FRS_CONSTRAINTS)
            errors, notes = check_methodology(path, constraints)
        self.assertEqual(errors, [])
        self.assertEqual(sum("allowed XDCC-" in note for note in notes), 2, notes)
        self.assertTrue(any("allowed DPIR-1 (486)" in note for note in notes), notes)

    def test_rejects_clock_override_without_matching_profile_constraint(self) -> None:
        report = PASS_METHODOLOGY.replace(
            "| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |",
            "| XDCC-4 | Warning | User Clock constraint overwritten with the same name | 1 |\n"
            "| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |",
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = self.write(root, "methodology.rpt", report)
            constraints = self.write(root, "profile.xdc", PASS_CONSTRAINTS)
            errors, _ = check_methodology(path, constraints)
        self.assertTrue(any("clock override is not verified" in error for error in errors), errors)

    def test_rejects_timing_54_critical_methodology_findings(self) -> None:
        report = PASS_METHODOLOGY.replace(
            "| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |",
            "| TIMING-54 | Critical Warning | scoped cross-clock datapath-only exception | 7 |\n"
            "| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |",
        )
        with tempfile.TemporaryDirectory() as temp:
            errors, _ = check_methodology(self.write(Path(temp), "methodology.rpt", report))
        self.assertTrue(any("methodology critical warning TIMING-54: 7" in error for error in errors), errors)

    def test_rejects_missing_output_delay_methodology_warnings(self) -> None:
        report = PASS_METHODOLOGY.replace(
            "| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |",
            "| TIMING-18 | Warning | missing input or output delay | 16 |\n"
            "| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |",
        )
        with tempfile.TemporaryDirectory() as temp:
            errors, _ = check_methodology(self.write(Path(temp), "methodology.rpt", report))
        self.assertTrue(any("actionable methodology warning TIMING-18: 16" in error for error in errors), errors)

    def test_rejects_other_actionable_methodology_warnings(self) -> None:
        report = PASS_METHODOLOGY.replace(
            "| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |",
            "| CKBF-1 | Warning | BUFR to BUFGCTRL clock topology | 2 |\n"
            "| XDCB-5 | Warning | runtime inefficient way to find pin objects | 7 |",
        )
        with tempfile.TemporaryDirectory() as temp:
            errors, _ = check_methodology(self.write(Path(temp), "methodology.rpt", report))
        self.assertTrue(any("actionable methodology warning CKBF-1: 2" in error for error in errors), errors)

    def test_rejects_missing_or_unparseable_methodology_report(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = self.write(Path(temp), "methodology.rpt", "no rule table")
            errors, _ = check_methodology(path)
        self.assertTrue(any("methodology report is missing" in error for error in errors), errors)


if __name__ == "__main__":
    unittest.main()
