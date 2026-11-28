#!/usr/bin/env python3
"""Prevent blanket asynchronous groups from overriding scoped CDC timing."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
PROFILE_XDC = ROOT / "fpga/plutosky_r2/clg400_ad936x_provisional_io_timing.xdc"


class FrsCdcConstraintTests(unittest.TestCase):
    def test_profile_does_not_blanket_group_independent_clocks(self):
        text = PROFILE_XDC.read_text()
        commands = re.sub(r"(?m)#.*$", "", text)
        self.assertNotRegex(commands, r"(?m)^\s*set_clock_groups\b")
        self.assertIn("Vivado TIMING-24", text)

    def test_profile_does_not_false_path_whole_clock_domains(self):
        text = PROFILE_XDC.read_text()
        commands = re.sub(r"(?m)#.*$", "", text)
        self.assertNotRegex(commands, r"(?s)set_false_path[^\n;]*-from\s+\[get_clocks")
        self.assertNotRegex(commands, r"(?s)set_false_path[^\n;]*-to\s+\[get_clocks")


if __name__ == "__main__":
    unittest.main()
