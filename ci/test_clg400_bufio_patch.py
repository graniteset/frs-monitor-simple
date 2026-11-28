from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
PATCH_TCL = REPO / "fpga/plutosky_r2/apply_clg400_bufio_capture.tcl"


class Clg400BufioPatchTests(unittest.TestCase):
    def make_adi_fixture(self, root: Path) -> tuple[Path, bytes, bytes]:
        catalog = root / "work" / "adi-source"
        clock = catalog / "xilinx/common/ad_data_clk.v"
        lvds = catalog / "axi_ad9361/xilinx/axi_ad9361_lvds_if.v"
        pnmon = catalog / "axi_ad9361/axi_ad9361_rx_pnmon.v"
        cordic = catalog / "common/ad_dds_sine_cordic.v"
        clock.parent.mkdir(parents=True)
        lvds.parent.mkdir(parents=True)
        pnmon.parent.mkdir(parents=True, exist_ok=True)
        cordic.parent.mkdir(parents=True)
        clock.write_text(
            """module ad_data_clk (
  input clk_in_p,
  input clk_in_n,
  output              clk);
  generate
  if (SINGLE_ENDED == 1) begin
  IBUFG i_rx_clk_ibuf (
    .I (clk_in_p),
    .O (clk_ibuf_s));
  end else begin
  IBUFGDS i_rx_clk_ibuf (
    .I (clk_in_p),
    .IB (clk_in_n),
    .O (clk_ibuf_s));
  end
  endgenerate

  BUFG i_clk_gbuf (
    .I (clk_ibuf_s),
    .O (clk));
endmodule
""",
            encoding="utf-8",
        )
        lvds.write_text(
            """module axi_ad9361_lvds_if;
  wire                locked_s;
  ad_data_in i_rx_data (
    .rx_clk (l_clk),
    .data (rx_data));
  ad_data_in i_rx_frame (
    .rx_clk (l_clk),
    .data (rx_frame));
  ad_data_clk i_clk (
    .clk (l_clk));
  end else begin
    assign l_clk = clk;
  end
endmodule
""",
            encoding="utf-8",
        )
        pnmon.write_text(
            """module axi_ad9361_rx_pnmon;
  wire    [11:0]  adc_pn0_data_i_s;
  wire    [23:0]  adc_pn1_data_pn_s;
  always @(posedge adc_clk) begin
    if (adc_valid == 1'b1) begin
      adc_pn1_data_d <= adc_data_i;
    end
    if (adc_pn1_valid_s == 1'b1) begin
      adc_pn1_data_in <= {adc_pn1_data_d, adc_data_i};
    end
  end
endmodule
""",
            encoding="utf-8",
        )
        cordic.write_text(
            """module ad_dds_sine_cordic #(parameter CORDIC_DW = 16, PHASE_DW = 16) ();
  wire [CORDIC_DW-1:0] y_s       [0:CORDIC_DW-1];
  // x and y are cos(angle) and sin(angle)
  always @(posedge clk) begin
    sine <= y_s[PHASE_DW-1];
    cosine <= x_s[PHASE_DW-1];
  end
endmodule
""",
            encoding="utf-8",
        )
        return (
            catalog,
            clock.read_bytes(),
            lvds.read_bytes(),
            pnmon.read_bytes(),
            cordic.read_bytes(),
        )

    def run_patch(self, catalog: Path, work_root: Path) -> Path:
        # Tcl paths in our temporary directories contain no quote characters.
        script = (
            f"source {{{PATCH_TCL}}}\n"
            f"if {{[catch {{frs_make_clg400_bufio_catalog {{{catalog}}} {{{work_root}}}}} path]}} {{puts stderr $path; exit 1}}\n"
            "puts $path\n"
        )
        result = subprocess.run(
            ["tclsh"], input=script, text=True, capture_output=True, check=False
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return Path(result.stdout.strip().splitlines()[-1])

    def test_creates_bufio_overlay_and_preserves_staged_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = root / "work"
            catalog, original_clock, original_lvds, original_pnmon, original_cordic = self.make_adi_fixture(root)
            overlay = self.run_patch(catalog, work)

            patched_clock = (overlay / "xilinx/common/ad_data_clk.v").read_text()
            patched_lvds = (overlay / "axi_ad9361/xilinx/axi_ad9361_lvds_if.v").read_text()
            self.assertIn("BUFIO i_rx_clk_bufio", patched_clock)
            self.assertIn("output              clk_io", patched_clock)
            self.assertNotIn("IBUFGDS i_rx_clk_ibuf", patched_clock)
            self.assertEqual(patched_lvds.count(".rx_clk (l_clk_io)"), 2)
            self.assertIn(".clk_io (l_clk_io)", patched_lvds)
            self.assertIn("assign l_clk_io = clk", patched_lvds)
            patched_pnmon = (overlay / "axi_ad9361/axi_ad9361_rx_pnmon.v").read_text()
            self.assertIn("DONT_TOUCH = \"TRUE\"", patched_pnmon)
            self.assertIn("LUT1 #(.INIT(2'b10)) i_pnmon_hold_delay_bit10", patched_pnmon)
            self.assertIn("adc_pn1_data_d <= adc_data_i_hold_s", patched_pnmon)
            self.assertNotIn("adc_pn1_data_d <= adc_data_i;", patched_pnmon)
            patched_cordic = (overlay / "common/ad_dds_sine_cordic.v").read_text()
            self.assertIn("LUT1 #(.INIT(2'b10)) i_sine_hold_delay_bit5", patched_cordic)
            self.assertIn("DONT_TOUCH = \"TRUE\"", patched_cordic)
            self.assertIn("sine <= sine_hold_s", patched_cordic)
            self.assertIn("assign sine_hold_s[4:0] = y_s[PHASE_DW-1][4:0]", patched_cordic)
            self.assertEqual((catalog / "xilinx/common/ad_data_clk.v").read_bytes(), original_clock)
            self.assertEqual(
                (catalog / "axi_ad9361/xilinx/axi_ad9361_lvds_if.v").read_bytes(),
                original_lvds,
            )
            self.assertEqual(
                (catalog / "axi_ad9361/axi_ad9361_rx_pnmon.v").read_bytes(),
                original_pnmon,
            )
            self.assertEqual(
                (catalog / "common/ad_dds_sine_cordic.v").read_bytes(),
                original_cordic,
            )

    def test_rejects_unexpected_adi_source_layout_without_mutating_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = root / "work"
            catalog = work / "adi-source"
            catalog.mkdir(parents=True)
            result = subprocess.run(
                ["tclsh"],
                input=(
                    f"source {{{PATCH_TCL}}}\n"
                    f"if {{[catch {{frs_make_clg400_bufio_catalog {{{catalog}}} {{{work}}}}} message]}} {{puts stderr $message; exit 1}}\n"
                ),
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Required ADI source is missing", result.stderr)
            self.assertFalse(list(work.glob("adi_ip_bufio_*")))


if __name__ == "__main__":
    unittest.main()
