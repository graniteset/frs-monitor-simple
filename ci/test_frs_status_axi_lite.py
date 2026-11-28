from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FrsStatusRegisterIntegrationTests(unittest.TestCase):
    def test_axi_lite_map_uses_next_slot_and_checks_overlap(self):
        script = (ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl").read_text()
        self.assertIn("set frs_control_base 0x7c440000", script)
        self.assertIn("set frs_status_base 0x7c450000", script)
        self.assertIn("set frs_status_size 0x1000", script)
        self.assertIn("$mapped_start < ($frs_status_base + $frs_status_size)", script)
        self.assertIn("set_property CONFIG.NUM_MI 11 $cpu_interconnect", script)
        self.assertIn("axi_cpu_interconnect/M10_AXI", script)
        self.assertIn("frs_status/S_AXI", script)
        self.assertIn("get_bd_addr_segs -quiet -of_objects $frs_status_interface", script)
        self.assertIn("SEG_data_frs_status", script)

    def test_status_crosses_domains_as_per_bit_sticky_state_not_counters(self):
        rtl = (ROOT / "fpga/frs_status_axi_lite.sv").read_text()
        self.assertIn("adc_sticky <= adc_sticky | adc_events", rtl)
        self.assertIn("dsp_sticky <= dsp_sticky | dsp_events", rtl)
        self.assertIn("status_sync1 <= status_source", rtl)
        self.assertIn("status_sync2 <= status_sync1", rtl)
        self.assertIn('ASYNC_REG = "TRUE"', rtl)
        self.assertIn("PROTOCOL AXI4LITE, DATA_WIDTH 32, ADDR_WIDTH 12", rtl)
        self.assertIn("s_axi_rdata <= {26'b0, status_sync2}", rtl)
        self.assertIn("s_axi_bresp <= AXI_RESP_SLVERR", rtl)

    def test_bridge_event_order_and_source_clocks_match_status_abi(self):
        bridge = (ROOT / "fpga/frs_ad9361_dma_bridge.sv").read_text()
        tcl = (ROOT / "fpga/plutosky_r2/build_frs_dma_image.tcl").read_text()
        self.assertIn("assign status_adc_events = {pair_mismatch, rx_fifo_overrun}", bridge)
        self.assertIn(
            "assign status_dsp_events = {invalid_channel, band2_overrun,\n"
            "                                band1_overrun, fifo_wr_overflow}",
            bridge,
        )
        self.assertIn("axi_ad9361/l_clk] [get_bd_pins frs_status/adc_clk", tcl)
        self.assertIn("frs_status/s_axi_aclk", tcl)
        self.assertIn("frs_capture_bridge/status_adc_events", tcl)
        self.assertIn("frs_capture_bridge/status_dsp_events", tcl)

    def test_device_tree_and_kernel_build_validate_same_address(self):
        overlay = (ROOT / "fpga/plutosky_r2/linux/frs-audio-iio.dtso").read_text()
        build = (ROOT / "fpga/plutosky_r2/linux/build_frs_kernel.sh").read_text()
        self.assertIn('compatible = "graniteset,frs-audio-iio-v1";', overlay)
        self.assertIn("reg = <0x7c450000 0x1000>;", overlay)
        self.assertIn("/fpga-axi@0/frs-audio-iio@7c450000", build)
        self.assertIn('!= "7c450000 1000"', build)

    def test_linux_iio_driver_exposes_status_read_only(self):
        driver = (ROOT / "fpga/plutosky_r2/linux/frs_audio_iio.c").read_text()
        self.assertIn("platform_get_resource(pdev, IORESOURCE_MEM, 0)", driver)
        self.assertIn("devm_ioremap_resource(&pdev->dev, status_res)", driver)
        self.assertIn("static DEVICE_ATTR_RO(status)", driver)
        self.assertIn('readl(state->status_reg)', driver)
        self.assertIn(".attrs = &frs_audio_attribute_group", driver)


if __name__ == "__main__":
    unittest.main()
