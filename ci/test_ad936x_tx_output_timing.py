from __future__ import annotations

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
XDC = ROOT / "fpga/plutosky_r2/clg400_ad936x_provisional_io_timing.xdc"
RX_OVERLAY = ROOT / "fpga/plutosky_r2/linux/frs-rx-only.dtso"
VENDOR = ROOT / "work/vendor_plutosky_r2/src/hdl"
VENDOR_AD_DATA_IN = VENDOR / "library/xilinx/common/ad_data_in.v"
VENDOR_UP_DELAY = VENDOR / "library/common/up_delay_cntrl.v"
VENDOR_LVDS_IF = VENDOR / "library/axi_ad9361/xilinx/axi_ad9361_lvds_if.v"
VENDOR_RX = VENDOR / "library/axi_ad9361/axi_ad9361_rx.v"
BUILD_TCL = ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl"


def staged_linux_sources() -> list[Path]:
    configured = os.environ.get("FRS_ADI_LINUX_SOURCE")
    candidates = [Path(configured)] if configured else []
    candidates.extend(sorted((ROOT / "work").glob("frs-linux-image-*/source/src/linux")))
    return [path for path in candidates if path.is_dir()]


def staged_dtbs() -> tuple[list[Path], list[Path]]:
    """Return the base DTB and explicitly-selected or newest FRS kernel DTB."""
    base: list[Path] = []
    configured_base = os.environ.get("FRS_BASE_DTB")
    if configured_base:
        base.append(Path(configured_base))
    default_base = ROOT / "work/backups/plutosky_sd_2026-09-26/devicetree.dtb"
    if default_base.is_file():
        base.append(default_base)

    frs: list[Path] = []
    configured_frs = os.environ.get("FRS_PROFILE_DTB")
    if configured_frs:
        frs.append(Path(configured_frs))
    else:
        # Keep historical disposable builds/bundles from being mistaken for
        # the active profile after the overlay changes. Packaging has separate
        # artifact-validation tests; here validate only the newest kernel DTB.
        candidates = sorted((ROOT / "work").glob("frs-linux-image-*/devicetree.dtb"))
        if candidates:
            frs.append(candidates[-1])
    return (
        list(dict.fromkeys(path for path in base if path.is_file())),
        list(dict.fromkeys(path for path in frs if path.is_file())),
    )


class Ad936xTxOutputTimingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.xdc = XDC.read_text(encoding="utf-8")

    def output_delay_commands(self, variable: str) -> list[str]:
        commands = []
        for line in self.xdc.splitlines():
            if line.lstrip().startswith("set_output_delay") and re.search(
                rf"\${variable}\s*$", line
            ):
                commands.append(line.strip())
        return commands

    def assert_both_edges_are_constrained(self, variable: str) -> None:
        commands = self.output_delay_commands(variable)
        self.assertEqual(len(commands), 4, commands)
        for kind in ("-max", "-min"):
            matching = [command for command in commands if kind in command]
            self.assertEqual(len(matching), 2, matching)
            falling = [command for command in matching if "-clock_fall" in command]
            rising = [command for command in matching if "-clock_fall" not in command]
            self.assertEqual(len(falling), 1, matching)
            self.assertEqual(len(rising), 1, matching)
            self.assertIn("-add_delay", rising[0])

    def test_ddr_tx_payload_retains_falling_and_adds_rising_edge(self) -> None:
        self.assert_both_edges_are_constrained("tx_data_ports")

    def test_tx_frame_is_constrained_separately_for_both_edges(self) -> None:
        self.assert_both_edges_are_constrained("tx_frame_ports")

    def test_rising_edge_mapping_is_marked_provisional_and_source_based(self) -> None:
        comments = self.xdc.lower()
        self.assertIn("provisional interpretation", comments)
        self.assertIn("an-1441", comments)
        self.assertIn("ad9363", comments)
        self.assertIn("tx_frame is the burst marker", comments)

    def test_ensm_controls_are_not_given_payload_delays_or_false_pathed(self) -> None:
        output_section = self.xdc.split("set tx_data_ports", maxsplit=1)[1]
        self.assertNotRegex(output_section, r"set_output_delay[^\n]*\b(enable|txnrx)\b")
        self.assertNotIn("set_false_path", output_section)
        self.assertIn("Do not apply these payload/frame limits to ENABLE or", output_section)
        self.assertIn("TXNRX; their timing depends on ENSM mode", output_section)

    def test_rx_input_timing_covers_both_ddr_edges(self) -> None:
        for variable in ("rx_data_ports", "rx_frame_ports"):
            with self.subTest(port_group=variable):
                commands = [
                    line.strip() for line in self.xdc.splitlines()
                    if line.lstrip().startswith("set_input_delay")
                    and re.search(rf"\${variable}\s*$", line)
                ]
                self.assertEqual(len(commands), 4, commands)
                for kind in ("-max", "-min"):
                    matching = [command for command in commands if kind in command]
                    self.assertEqual(len(matching), 2, matching)
                    self.assertEqual(sum("-clock_fall" in c for c in matching), 1)
                    falling = next(c for c in matching if "-clock_fall" in c)
                    self.assertIn("-add_delay", falling)

    def test_rx_phase_and_delay_envelope_matches_profile_assumptions(self) -> None:
        # The fixed 0/4 RX radio setting is provisional pending on-board PRBS.
        values = {
            "assumed_board_skew_ns": 0.250,
            "ad936x_delay_lsb_ns": 0.300,
            "fpga_idelay_tap_ns": 0.078,
            "rx_fpga_init_taps": 23,
            "rx_profile_delta_min_lsb": 3,
            "rx_profile_delta_max_lsb": 5,
        }
        for name, expected in values.items():
            match = re.search(rf"^set {name} (-?[0-9.]+)$", self.xdc, re.MULTILINE)
            self.assertIsNotNone(match, f"missing XDC scalar {name}")
            self.assertAlmostEqual(float(match.group(1)), expected)

        phase_min = values["rx_profile_delta_min_lsb"] * values["ad936x_delay_lsb_ns"]
        phase_max = values["rx_profile_delta_max_lsb"] * values["ad936x_delay_lsb_ns"]
        pl_delay = values["rx_fpga_init_taps"] * values["fpga_idelay_tap_ns"]
        skew = values["assumed_board_skew_ns"]
        self.assertAlmostEqual(phase_min, 0.900)
        self.assertAlmostEqual(phase_max, 1.500)
        self.assertAlmostEqual(pl_delay, 1.794)
        self.assertAlmostEqual(0.000 + phase_min + pl_delay - skew, 2.444)
        self.assertAlmostEqual(1.500 + phase_max + pl_delay + skew, 5.044)
        self.assertAlmostEqual(1.000 + phase_max + pl_delay + skew, 4.544)

        self.assertIn(
            "set rx_chip_phase_min_ns [expr {$rx_profile_delta_min_lsb * $ad936x_delay_lsb_ns}]",
            self.xdc,
        )
        self.assertIn(
            "set rx_chip_phase_max_ns [expr {$rx_profile_delta_max_lsb * $ad936x_delay_lsb_ns}]",
            self.xdc,
        )
        for variable in ("rx_data_min_ns", "rx_data_max_ns", "rx_frame_min_ns", "rx_frame_max_ns"):
            self.assertIn(f"set {variable} [expr {{", self.xdc)
            line = next(line for line in self.xdc.splitlines() if line.startswith(f"set {variable} "))
            self.assertIn("$rx_chip_phase_", line)
            self.assertIn("$rx_fpga_init_ns", line)

        self.assertNotIn("set rx_data_delay_reg", self.xdc)
        self.assertIn("profile-bound provisional model, not signoff", self.xdc)
        self.assertIn("SKIP_ALL", self.xdc)
        self.assertIn("register 0x006 readback", self.xdc)
        self.assertIn("later software write to the radio", self.xdc)
        self.assertIn("adi,digital-interface-tune-skip-mode = <2>", RX_OVERLAY.read_text(encoding="utf-8"))
        self.assertIn("adi,rx-data-clock-delay = <0>", RX_OVERLAY.read_text(encoding="utf-8"))
        self.assertIn("adi,rx-data-delay = <4>", RX_OVERLAY.read_text(encoding="utf-8"))

    def test_tx_phase_matches_stock_profile_registers(self) -> None:
        self.assertIn("TX_DATA_DELAY=9 exceeds FB_CLK_DELAY=7 by 2 LSBs", self.xdc)
        self.assertIn("set tx_phase_ns [expr {(9 - 7) * $ad936x_delay_lsb_ns}]", self.xdc)

    def test_vendor_rx_frame_uses_same_pl_idelay_path_as_data(self) -> None:
        required = (VENDOR_AD_DATA_IN, VENDOR_UP_DELAY, VENDOR_LVDS_IF, VENDOR_RX, BUILD_TCL)
        missing = [path for path in required if not path.is_file()]
        if missing:
            self.skipTest(f"pinned vendor HDL checkout is unavailable: {missing[0]}")
        data_in = VENDOR_AD_DATA_IN.read_text(encoding="utf-8")
        up_delay = VENDOR_UP_DELAY.read_text(encoding="utf-8")
        lvds = VENDOR_LVDS_IF.read_text(encoding="utf-8")
        rx = VENDOR_RX.read_text(encoding="utf-8")
        build = BUILD_TCL.read_text(encoding="utf-8")

        self.assertIn('.IDELAY_VALUE (0)', data_in)
        self.assertIn('.IDELAY_TYPE (IDELAY_TYPE)', data_in)
        self.assertIn('.CNTVALUEIN (up_dwdata)', data_in)
        self.assertIn('.INIT_DELAY (INIT_DELAY)', rx)
        self.assertIn('assign up_dinitdata_s[(n*DRP_WIDTH) +: DRP_WIDTH] = INIT_DELAY;', up_delay)
        self.assertIn('ADC_INIT_DELAY 23', build)

        data_start = lvds.index('ad_data_in #(', lvds.index('// receive data interface'))
        frame_marker = lvds.index('// receive frame interface')
        frame_start = lvds.index('ad_data_in #(', frame_marker)
        frame_end = lvds.index('// transmit data interface', frame_start)
        data_inst = lvds[data_start:frame_marker]
        frame_inst = lvds[frame_start:frame_end]
        self.assertIn('i_rx_data', data_inst)
        self.assertIn('.up_dwdata (up_adc_dwdata[((i*5)+4):(i*5)])', data_inst)
        self.assertIn('i_rx_frame', frame_inst)
        self.assertIn('.up_dwdata (up_adc_dwdata[34:30])', frame_inst)

    def test_pinned_linux_source_confirms_rx_tune_envelope_if_staged(self) -> None:
        sources = staged_linux_sources()
        if not sources:
            self.skipTest("pinned ADI Linux source is not staged; XDC/DT fixture checks still run")
        source = sources[-1]
        conv = (source / "drivers/iio/adc/ad9361_conv.c").read_text(encoding="utf-8")
        header = (source / "drivers/iio/adc/ad9361.h").read_text(encoding="utf-8")

        tune_start = conv.index("static int ad9361_dig_tune_delay(")
        rx_start = conv.index("static int ad9361_dig_tune_rx(", tune_start)
        tune = conv[tune_start:rx_start]
        self.assertIn("for (i = 0; i < 2; i++)", tune)
        self.assertIn("for (j = 0; j < 16; j++)", tune)
        self.assertIn("ad9361_set_intf_delay(phy, tx, i ? 15 : 0,", tune)
        self.assertIn("i ? 15 - j : j", tune)
        self.assertIn("ad9361_set_intf_delay(phy, tx, s1 + c1 / 2, 0, true)", tune)
        self.assertIn("ad9361_set_intf_delay(phy, tx, 0, s0 + c0 / 2, true)", tune)

        self.assertIn("if (flags & DO_IDELAY)", conv[rx_start:conv.index("static int ad9361_dig_tune_tx(", rx_start)])
        mode_start = conv.index("int ad9361_dig_tune(")
        post_start = conv.index("static int ad9361_post_setup(", mode_start)
        tune_mode = conv[mode_start:post_start]
        self.assertIn("ad9361_dig_tune_rx(phy, max_freq, flags)", tune_mode)
        self.assertIn("data.skip_mode == TUNE_RX_TX", tune_mode)
        self.assertIn("SKIP_ALL", tune_mode)
        self.assertIn("TUNE_RX_TX,\n\tSKIP_TX,\n\tSKIP_ALL", header)
        post_end = conv.index("\nint ad9361_register_axi_converter", post_start)
        post = conv[post_start:post_end]
        self.assertIn("flags = 0;", post)
        self.assertIn("ad9361_dig_tune(phy, 61440000", post)

    def test_staged_dtbs_match_the_stock_derived_profile_if_present(self) -> None:
        base_dtbs, frs_dtbs = staged_dtbs()
        if not base_dtbs and not frs_dtbs:
            self.skipTest("no local staged/backup DTB; normal CI uses the checked fixture")
        fdtget = shutil.which("fdtget")
        if fdtget is None:
            self.skipTest("fdtget is unavailable; normal CI composes its fixture with dtc/fdtoverlay")

        radio = "/amba/spi@e0006000/ad9361-phy@0"

        def prop(dtb: Path, name: str) -> str:
            result = subprocess.run(
                [fdtget, "-t", "i", str(dtb), radio, name],
                text=True, capture_output=True, check=False,
            )
            if result.returncode:
                return "MISSING"
            return result.stdout.strip()

        for dtb in base_dtbs:
            with self.subTest(base_dtb=dtb):
                self.assertEqual(prop(dtb, "adi,rx-data-delay"), "4")
                self.assertEqual(prop(dtb, "adi,rx-data-clock-delay"), "MISSING")
                self.assertEqual(prop(dtb, "adi,tx-fb-clock-delay"), "7")
                self.assertEqual(prop(dtb, "adi,tx-data-delay"), "9")

        for dtb in frs_dtbs:
            with self.subTest(frs_dtb=dtb):
                self.assertEqual(prop(dtb, "adi,rx-data-delay"), "4")
                self.assertEqual(prop(dtb, "adi,rx-data-clock-delay"), "0")
                self.assertEqual(prop(dtb, "adi,tx-fb-clock-delay"), "7")
                self.assertEqual(prop(dtb, "adi,tx-data-delay"), "9")
                self.assertEqual(prop(dtb, "adi,digital-interface-tune-skip-mode"), "2")


if __name__ == "__main__":
    unittest.main()
