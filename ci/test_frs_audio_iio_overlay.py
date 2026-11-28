#!/usr/bin/env python3
"""Compile/apply the dedicated FRS IIO overlay against the verified stock DTB."""

import argparse
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "fpga/plutosky_r2/linux/frs-audio-iio.dtso"
EXPECTED_CLOCK_PHANDLE = "2"
EXPECTED_CLOCK_CELLS = "1"


def run(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-dtb", required=True, type=Path)
    parser.add_argument("--dtc", default="dtc")
    parser.add_argument("--fdtoverlay", default="fdtoverlay")
    parser.add_argument("--fdtget", default="fdtget")
    args = parser.parse_args()

    if not args.base_dtb.is_file():
        parser.error(f"base DTB does not exist: {args.base_dtb}")

    clock_controller = "/amba/slcr@f8000000/clkc@100"
    clock_phandle = run(args.fdtget, "-t", "x", str(args.base_dtb), clock_controller, "phandle").lower()
    clock_cells = run(args.fdtget, "-t", "x", str(args.base_dtb), clock_controller, "#clock-cells").lower()
    if clock_phandle != EXPECTED_CLOCK_PHANDLE or clock_cells != EXPECTED_CLOCK_CELLS:
        raise SystemExit(
            "clock provider changed: expected phandle "
            f"0x{EXPECTED_CLOCK_PHANDLE}/#clock-cells={EXPECTED_CLOCK_CELLS}, got "
            f"0x{clock_phandle}/#clock-cells={clock_cells}; review overlay clocks property"
        )

    with tempfile.TemporaryDirectory(prefix="frs-audio-iio-dt-") as temp:
        temp = Path(temp)
        overlay_dtb = temp / "frs-audio-iio.dtbo"
        merged_dtb = temp / "merged.dtb"
        run(args.dtc, "-@", "-I", "dts", "-O", "dtb", "-o", str(overlay_dtb), str(OVERLAY))
        run(
            args.fdtoverlay,
            "-i",
            str(args.base_dtb),
            "-o",
            str(merged_dtb),
            str(overlay_dtb),
        )

        def prop(path, name, fmt="s"):
            return run(args.fdtget, "-t", fmt, str(merged_dtb), path, name)

        audio_iio_path = "/fpga-axi@0/frs-audio-iio@7c450000"
        if prop(audio_iio_path, "compatible") != "graniteset,frs-audio-iio-v1":
            raise SystemExit("FRS IIO compatible missing after overlay merge")
        if prop(audio_iio_path, "dma-names") != "rx":
            raise SystemExit("FRS IIO RX DMA name missing after overlay merge")
        audio_dma_path = "/fpga-axi@0/dma@7c440000"
        audio_dma_phandle = prop(audio_dma_path, "phandle", "x")
        if prop(audio_iio_path, "dmas", "x") != f"{audio_dma_phandle} 0":
            raise SystemExit("FRS IIO DMA phandle does not resolve to dma@7c440000 channel 0")
        if prop(audio_iio_path, "reg", "x").split() != ["7c450000", "1000"]:
            raise SystemExit("FRS status MMIO resource differs from Vivado map")
        if prop("/fpga-axi@0/dma@7c440000", "compatible") != "adi,axi-dmac-1.00.a":
            raise SystemExit("second AXI-DMAC compatible missing after overlay merge")
        if prop("/fpga-axi@0/dma@7c440000", "reg", "x").split() != ["7c440000", "1000"]:
            raise SystemExit("second AXI-DMAC register range changed unexpectedly")
        if prop(audio_dma_path, "interrupts", "x") != "0 3a 4":
            raise SystemExit("second AXI-DMAC must use PS interrupt 58, level-high")
        if prop(audio_dma_path, "clocks", "x") != "2 10":
            raise SystemExit("second AXI-DMAC must use clock provider phandle 0x2, clock 16")
        if prop("/fpga-axi@0/cf-ad9361-lpc@79020000", "compatible") != "adi,axi-ad9361-6.00.a":
            raise SystemExit("stock raw-IQ ADC endpoint was changed by FRS overlay")
        try:
            run(
                args.fdtget,
                "-t",
                "s",
                str(merged_dtb),
                "/fpga-axi@0/cf-ad9361-lpc@79020000",
                "graniteset,frs-packed-audio-v1",
            )
        except subprocess.CalledProcessError:
            pass
        else:
            raise SystemExit("stock raw-IQ endpoint was marked as FRS audio")

    print("FRS audio IIO overlay compiles and merges; stock cf_axi_adc remains raw-IQ.")


if __name__ == "__main__":
    main()
