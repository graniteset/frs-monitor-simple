"""Guard the XPM FIFO wrapper against reset-status CDC paths."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
FIFO_RTL = ROOT / "fpga/frs_async_fifo.sv"


def xpm_branch() -> str:
    source = FIFO_RTL.read_text()
    source = re.sub(r"(?s)/\*.*?\*/|//[^\n]*", "", source)
    match = re.search(
        r"generate\s+if\s*\(USE_XPM_FIFO\s*!=\s*0\)\s*begin\s*:\s*g_xpm_fifo"
        r"(.*?)\bend\s+else\s+begin\s*:\s*g_portable_fifo",
        source,
        re.S,
    )
    if not match:
        raise AssertionError("could not isolate XPM FIFO generate branch")
    return match.group(1)


def port_expression(branch: str, port: str) -> str:
    match = re.search(rf"\.{port}\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)", branch)
    if not match:
        raise AssertionError(f"could not find .{port}(...) in XPM branch")
    return re.sub(r"\s+", "", match.group(1))


class FifoResetIsolationTests(unittest.TestCase):
    def test_xpm_reset_uses_wr_clocked_pipeline(self):
        branch = xpm_branch()
        self.assertRegex(branch, r'\(\*\s*ASYNC_REG\s*=\s*"TRUE"\s*\*\)\s*reg\s+fifo_reset_sync1\s*=\s*1\'b1\s*;')
        self.assertRegex(branch, r'\(\*\s*ASYNC_REG\s*=\s*"TRUE"\s*\*\)\s*reg\s+fifo_reset_sync2\s*=\s*1\'b1\s*;')
        self.assertRegex(branch, r"always\s*@\s*\(posedge\s+wr_clk\)\s*begin\s*fifo_reset_sync1\s*<=\s*!wr_resetn\s*;\s*fifo_reset_sync2\s*<=\s*fifo_reset_sync1\s*;\s*end")
        self.assertRegex(branch, r"wire\s+fifo_reset\s*=\s*fifo_reset_sync2\s*;")
        self.assertEqual(port_expression(branch, "rst"), "fifo_reset")
        # The XPM reset signal is only declared and connected to .rst; it is
        # not used to gate either asynchronous interface.
        self.assertEqual(len(re.findall(r"\bfifo_reset\b", branch)), 2)
        reset_pipeline_blocks = [
            sensitivity.strip()
            for sensitivity, body in re.findall(
                r"always\s*@\s*\(([^)]*)\)\s*begin(.*?)\bend\b",
                branch,
                re.S,
            )
            if re.search(r"\bfifo_reset_sync[12]\s*<=", body)
        ]
        self.assertEqual(reset_pipeline_blocks, ["posedge wr_clk"])

    def test_write_side_is_local_to_write_clock_domain(self):
        branch = xpm_branch()
        wr_en = port_expression(branch, "wr_en")
        full = re.search(r"assign\s+full\s*=\s*([^;]+);", branch)
        self.assertIsNotNone(full)
        self.assertIn("wr_resetn", wr_en)
        self.assertIn("xpm_wr_busy", wr_en)
        self.assertIn("xpm_full", wr_en)
        self.assertNotIn("rd_resetn", wr_en)
        self.assertNotIn("fifo_reset", wr_en)
        self.assertIn("wr_resetn", full.group(1))
        self.assertNotIn("rd_resetn", full.group(1))
        self.assertNotIn("fifo_reset", full.group(1))
        self.assertRegex(branch, r"always\s*@\s*\(posedge\s+wr_clk\s+or\s+negedge\s+wr_resetn\)")

    def test_read_side_is_local_to_read_clock_domain(self):
        branch = xpm_branch()
        rd_en = port_expression(branch, "rd_en")
        empty = re.search(r"assign\s+empty\s*=\s*([^;]+);", branch)
        self.assertIsNotNone(empty)
        self.assertIn("rd_resetn", rd_en)
        self.assertIn("xpm_rd_busy", rd_en)
        self.assertIn("xpm_empty", rd_en)
        self.assertNotIn("wr_resetn", rd_en)
        self.assertNotIn("fifo_reset", rd_en)
        self.assertIn("rd_resetn", empty.group(1))
        self.assertNotIn("wr_resetn", empty.group(1))
        self.assertNotIn("fifo_reset", empty.group(1))


if __name__ == "__main__":
    unittest.main()
