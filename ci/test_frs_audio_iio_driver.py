#!/usr/bin/env python3
"""Focused source-level checks for the separate FRS audio IIO endpoint."""

from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "fpga/plutosky_r2/linux/frs_audio_iio.c"
PATCH = ROOT / "fpga/plutosky_r2/linux/0002-frs-audio-iio-endpoint.patch"


class FrsAudioIioDriverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_text(encoding="utf-8")
        cls.patch = PATCH.read_text(encoding="utf-8")

    def test_distinct_device_and_abi(self):
        self.assertIn('"graniteset,frs-audio-iio-v1"', self.source)
        self.assertIn('indio_dev->name = "frs-audio";', self.source)
        self.assertIn(".type = IIO_GENERIC_DATA", self.source)
        self.assertIn(".extend_name = \"frs_record_pair\"", self.source)
        self.assertIn(".realbits = 64", self.source)
        self.assertIn(".storagebits = 64", self.source)
        self.assertIn(".endianness = IIO_LE", self.source)

    def test_dma_is_separate_and_receive_only(self):
        self.assertIn('devm_iio_dmaengine_buffer_alloc(&pdev->dev, "rx"', self.source)
        self.assertIn("iio_dmaengine_buffer_submit_block(queue, block, DMA_DEV_TO_MEM)", self.source)
        self.assertIn(".abort = iio_dmaengine_buffer_abort", self.source)
        self.assertNotIn("axiadc_write", self.source)
        self.assertNotIn("ADI_REG_DMA_STATUS", self.source)

    def test_device_mode_intersects_dmaengine_hardware_buffer_mode(self):
        # Linux 5.15's iio_dmaengine_buffer access functions expose only
        # INDIO_BUFFER_HARDWARE. IIO intersects that with indio_dev->modes
        # when enabling the buffer, so the device must advertise this mode.
        mode_assignments = re.findall(
            r"indio_dev->modes\s*(?:\|=|=)\s*([^;]+);", self.source
        )
        device_modes = {
            token.strip()
            for assignment in mode_assignments
            for token in assignment.split("|")
        }
        self.assertIn("INDIO_DIRECT_MODE", device_modes)
        self.assertIn("INDIO_BUFFER_HARDWARE", device_modes)

    def test_remove_path_is_resource_managed(self):
        self.assertIn("devm_iio_device_alloc", self.source)
        self.assertIn("devm_iio_device_register", self.source)
        self.assertIn("iio_dmaengine_buffer_abort", self.source)

    def test_patch_embeds_same_driver_and_build_integration(self):
        marker = "+++ b/drivers/iio/adc/frs_audio_iio.c\n"
        self.assertIn("config FRS_AUDIO_IIO", self.patch)
        self.assertIn("obj-$(CONFIG_FRS_AUDIO_IIO) += frs_audio_iio.o", self.patch)
        self.assertIn(marker, self.patch)
        hunk = self.patch.split(marker, 1)[1]
        hunk = hunk.split("\ndiff --git", 1)[0]
        source_lines = []
        for line in hunk.splitlines():
            if line.startswith("@@"):
                continue
            if line.startswith("+"):
                source_lines.append(line[1:])
        embedded_source = "\n".join(source_lines) + "\n"
        self.assertEqual(embedded_source, self.source)

    def test_patch_applies_to_fresh_matching_kernel_fixture(self):
        """Exercise git-apply semantics, including the new-file hunk length."""
        with tempfile.TemporaryDirectory(prefix="frs-iio-patch-apply-") as temporary:
            fixture = Path(temporary)
            adc = fixture / "drivers/iio/adc"
            adc.mkdir(parents=True)
            (adc / "Kconfig").write_text(
                "\t  To compile this driver as a module, choose M here: the\n"
                "\t  module will be called cf_axi_adc.\n"
                "\n"
                "config AD9081\n"
                "\ttristate \"Analog Devices AD9081 and similar Mixed Signal Front End (MxFE)\"\n"
                "\tdepends on SPI\n",
                encoding="utf-8",
            )
            (adc / "Makefile").write_text(
                "\n"
                "cf_axi_adc-y := cf_axi_adc_core.o\n"
                "obj-$(CONFIG_CF_AXI_ADC) += cf_axi_adc.o\n"
                "\n"
                "ad9208_drv-y := ad9208.o \\\n"
                "\tad9208/ad9208_adc_api.o \\\n",
                encoding="utf-8",
            )

            subprocess.run(
                ["git", "apply", "--no-index", str(PATCH)],
                cwd=fixture,
                check=True,
                capture_output=True,
                text=True,
            )

            applied_driver = adc / "frs_audio_iio.c"
            self.assertEqual(applied_driver.read_bytes(), SOURCE.read_bytes())


if __name__ == "__main__":
    unittest.main()
