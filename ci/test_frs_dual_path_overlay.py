#!/usr/bin/env python3
"""Compose every FRS DT overlay and prove stock raw-IQ remains available."""

import argparse
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
LINUX = ROOT / "fpga/plutosky_r2/linux"
OVERLAYS = (
    LINUX / "frs-rx-only.dtso",
    LINUX / "frs-disable-unmapped-axi-peripherals.dtso",
    LINUX / "frs-audio-iio.dtso",
)


def run(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-dtb", type=Path, help="optional verified stock DTB; CI uses a minimal fixture if omitted")
    parser.add_argument("--dtc", default="dtc")
    parser.add_argument("--fdtoverlay", default="fdtoverlay")
    parser.add_argument("--fdtget", default="fdtget")
    args = parser.parse_args()
    if args.base_dtb is not None and not args.base_dtb.is_file():
        parser.error(f"base DTB does not exist: {args.base_dtb}")

    with tempfile.TemporaryDirectory(prefix="frs-dual-dt-") as tmp:
        temp = Path(tmp)
        base_dtb = args.base_dtb
        if base_dtb is None:
            # CI fixture for the DT structure the overlays target. A manual
            # run may pass the verified board DTB for stronger identity checks.
            base_dts = temp / "plutosky-base.dts"
            base_dtb = temp / "plutosky-base.dtb"
            base_dts.write_text('''/dts-v1/;
/ {
  #address-cells = <1>; #size-cells = <1>;
  amba {
    #address-cells = <1>; #size-cells = <1>; ranges;
    slcr@f8000000 {
      #address-cells = <1>; #size-cells = <1>; ranges;
      clkc@100 { compatible = "xlnx,ps7-clkc"; reg = <0xf8000100 0x100>; phandle = <2>; #clock-cells = <1>; };
    };
    spi@e0006000 {
      #address-cells = <1>; #size-cells = <0>;
      ad9361-phy@0 {
        compatible = "adi,ad9361"; reg = <0>;
        /* Values from the captured PlutoSky stock DTB used by this profile. */
        adi,rx-data-delay = <4>;
        adi,tx-fb-clock-delay = <7>;
        adi,tx-data-delay = <9>;
      };
    };
  };
  fpga-axi@0 {
    compatible = "simple-bus"; #address-cells = <1>; #size-cells = <1>; ranges;
    cf-ad9361-lpc@79020000 { compatible = "adi,axi-ad9361-6.00.a"; reg = <0x79020000 0x1000>; dmas = <15 0>; dma-names = "rx"; };
    cf-ad9361-dds-core-lpc@79024000 { compatible = "adi,axi-dac-1.00.a"; reg = <0x79024000 0x1000>; };
    dma@7c400000 { compatible = "adi,axi-dmac-1.00.a"; reg = <0x7c400000 0x1000>; phandle = <15>; interrupts = <0 57 4>; };
    dma@7c420000 { compatible = "adi,axi-dmac-1.00.a"; reg = <0x7c420000 0x1000>; interrupts = <0 56 4>; };
    i2c@41600000 { compatible = "xlnx,axi-iic-1.02.a"; reg = <0x41600000 0x10000>; };
    mwipcore@43c00000 { compatible = "mathworks,mwipcore-axi4lite-v1.00"; reg = <0x43c00000 0xffff>; };
  };
};
''', encoding="utf-8")
            run(args.dtc, "-I", "dts", "-O", "dtb", "-o", str(base_dtb), str(base_dts))
        clock_controller = "/amba/slcr@f8000000/clkc@100"
        base_clock_phandle = run(
            args.fdtget, "-t", "x", str(base_dtb), clock_controller, "phandle"
        )
        base_clock_cells = run(
            args.fdtget, "-t", "x", str(base_dtb), clock_controller, "#clock-cells"
        )
        if base_clock_phandle.lower() != "2" or base_clock_cells.lower() != "1":
            raise SystemExit(
                "base DT clock ABI changed: expected clock controller phandle 0x2 "
                f"with #clock-cells=1, got phandle 0x{base_clock_phandle}, "
                f"#clock-cells={base_clock_cells}"
            )
        overlay_paths = []
        for index, source in enumerate(OVERLAYS):
            output = temp / f"overlay-{index}.dtbo"
            run(args.dtc, "-@", "-I", "dts", "-O", "dtb", "-o", str(output), str(source))
            overlay_paths.append(output)
        merged = temp / "frs-dual.dtb"
        run(args.fdtoverlay, "-i", str(base_dtb), "-o", str(merged), *(str(p) for p in overlay_paths))

        def prop(path, name, fmt="s"):
            return run(args.fdtget, "-t", fmt, str(merged), path, name)

        def has_prop(path, name):
            return subprocess.run(
                [args.fdtget, "-t", "s", str(merged), path, name],
                text=True, capture_output=True, check=False,
            ).returncode == 0

        raw_adc = "/fpga-axi@0/cf-ad9361-lpc@79020000"
        raw_dma = "/fpga-axi@0/dma@7c400000"
        audio_dma = "/fpga-axi@0/dma@7c440000"
        audio_iio = "/fpga-axi@0/frs-audio-iio@7c450000"
        if prop(raw_adc, "compatible") != "adi,axi-ad9361-6.00.a":
            raise SystemExit("stock cf-ad9361-lpc compatibility changed")
        if has_prop(raw_adc, "graniteset,frs-packed-audio-v1"):
            raise SystemExit("stock raw-IQ endpoint was relabeled as packed audio")
        if prop(raw_dma, "compatible") != "adi,axi-dmac-1.00.a":
            raise SystemExit("stock raw-IQ RX DMA is missing")
        if prop(raw_dma, "reg", "x").split() != ["7c400000", "1000"]:
            raise SystemExit("stock raw-IQ RX DMA address changed")
        if has_prop(raw_dma, "status") and prop(raw_dma, "status") == "disabled":
            raise SystemExit("stock raw-IQ RX DMA is disabled")
        raw_dma_phandle = prop(raw_dma, "phandle", "x")
        if prop(raw_adc, "dmas", "x") != f"{raw_dma_phandle} 0":
            raise SystemExit("stock cf-ad9361-lpc no longer references raw-IQ dma@7c400000 channel 0")
        if prop(audio_dma, "compatible") != "adi,axi-dmac-1.00.a":
            raise SystemExit("separate FRS audio DMA provider missing")
        if prop(audio_dma, "reg", "x").split() != ["7c440000", "1000"]:
            raise SystemExit("FRS audio DMA address differs from Vivado plan")
        audio_dma_phandle = prop(audio_dma, "phandle", "x")
        if prop(audio_iio, "compatible") != "graniteset,frs-audio-iio-v1":
            raise SystemExit("separate FRS audio IIO consumer missing")
        if prop(audio_iio, "dma-names") != "rx":
            raise SystemExit("FRS audio DMA channel name mismatch")
        if prop(audio_iio, "dmas", "x") != f"{audio_dma_phandle} 0":
            raise SystemExit("FRS audio IIO does not reference dma@7c440000 channel 0")
        if prop(audio_dma, "interrupts", "x") != "0 3a 4":
            raise SystemExit("FRS audio DMA must use PS interrupt 58, level-high")
        if prop(audio_dma, "clocks", "x") != "2 10":
            raise SystemExit("FRS audio DMA must use clock provider phandle 0x2, clock 16")
        if prop(audio_iio, "reg", "x").split() != ["7c450000", "1000"]:
            raise SystemExit("FRS audio IIO status resource differs from the Vivado AXI-Lite map")
        if prop("/fpga-axi@0/i2c@41600000", "status") != "disabled":
            raise SystemExit("FRS DT must disable the nonexistent PL AXI IIC")
        if prop("/fpga-axi@0/mwipcore@43c00000", "status") != "disabled":
            raise SystemExit("FRS DT must disable the unmapped MathWorks PL IP core")
        if prop("/fpga-axi@0/dma@7c420000", "status") != "disabled":
            raise SystemExit("receive-only FRS DT unexpectedly enables TX DMA")

        radio = "/amba/spi@e0006000/ad9361-phy@0"
        if prop(radio, "adi,digital-interface-tune-skip-mode", "x") != "2":
            raise SystemExit("FRS experiment must pin the radio phase and skip all digital tuning")
        if prop(radio, "adi,rx-data-delay", "x") != "4":
            raise SystemExit("FRS experiment must pin the Pluto-derived RX data delay to 4")
        if prop(radio, "adi,rx-data-clock-delay", "x") != "0":
            raise SystemExit("FRS experiment must pin RX clock delay to zero")
        if prop(radio, "adi,tx-fb-clock-delay", "x") != "7":
            raise SystemExit("FRS profile TX FB-clock delay no longer matches the stock DT")
        if prop(radio, "adi,tx-data-delay", "x") != "9":
            raise SystemExit("FRS profile TX data delay no longer matches the stock DT")

    print("Composed FRS DT preserves raw-IQ and maps audio DMA plus sticky-status MMIO.")


if __name__ == "__main__":
    main()
