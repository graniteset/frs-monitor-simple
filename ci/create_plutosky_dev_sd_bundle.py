#!/usr/bin/env python3
"""Build a checksum-manifested PlutoSky FRS development SD bundle.

This creates a directory tree for an already partitioned FAT32 card. It never
mounts, formats, partitions, or writes a block device. The unchanged vendor
BOOT.bin and stock Linux files remain the recovery path; the SD U-Boot command
boots an FRS FIT by default and loads the FPGA before Linux.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from check_vivado_route_reports import check_drc, check_methodology, check_timing
from create_frs_deployment_bundle import (
    BundleError as LinuxBundleError,
    REQUIRED_KERNEL_CONFIG,
    verify_dtb as verify_dual_iio_dtb,
    verify_page_allocator_fix_manifest,
    verify_route as verify_checksummed_route,
)


ROOT = Path(__file__).resolve().parents[1]
ITS_TEMPLATE = ROOT / "fpga/plutosky_r2/linux/frs_sd_boot.its.in"
UBOOT_SAFE_DESIGN_NAME = b"frs_rx\x00"


class BundleError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def require_file(path: Path, label: str) -> Path:
    path = path.resolve()
    if not path.is_file() or path.stat().st_size == 0:
        raise BundleError(f"missing or empty {label}: {path}")
    return path


def command_output(args: list[str]) -> str:
    result = subprocess.run(args, check=True, text=True, capture_output=True)
    return result.stdout.strip()


def sanitize_xilinx_bitstream(bitstream: bytes) -> bytes:
    """Shorten the Vivado design-name metadata for the PlutoSky U-Boot parser.

    This vendor U-Boot's fpga_loadbitstream() copies the design-name field into
    an 80-byte stack buffer without bounds checking or appending a NUL. Recent
    Vivado headers put long build metadata in that field. Keep the complete
    FPGA configuration payload byte-for-byte identical while replacing only
    the human-readable field with a short NUL-terminated label.
    """
    def fail(message: str) -> BundleError:
        return BundleError(f"invalid Xilinx .bit file: {message}")

    if len(bitstream) < 2:
        raise fail("truncated initial header")
    initial_length = int.from_bytes(bitstream[:2], "big")
    cursor = 2 + initial_length
    if cursor + 3 > len(bitstream):
        raise fail("truncated design-name tag")
    # The U-Boot parser consumes but ignores this two-byte field length.
    cursor += 2
    if bitstream[cursor] != ord("a"):
        raise fail("design-name tag is not 'a'")
    design_length_offset = cursor + 1
    design_length = int.from_bytes(bitstream[design_length_offset:design_length_offset + 2], "big")
    design_start = design_length_offset + 2
    design_end = design_start + design_length
    if design_end > len(bitstream):
        raise fail("truncated design-name field")
    original_design_name = bitstream[design_start:design_end]
    if design_length == 0 or b"\x00" in original_design_name[:-1]:
        raise fail("design-name field is empty or contains an embedded NUL")

    cursor = design_end
    for expected_tag in (ord("b"), ord("c"), ord("d")):
        if cursor + 3 > len(bitstream) or bitstream[cursor] != expected_tag:
            raise fail(f"missing string-field tag {chr(expected_tag)!r}")
        field_length = int.from_bytes(bitstream[cursor + 1:cursor + 3], "big")
        field_start = cursor + 3
        field_end = field_start + field_length
        if field_end > len(bitstream):
            raise fail(f"truncated {chr(expected_tag)!r} string field")
        if field_length == 0 or field_length > 80 or bitstream[field_end - 1] != 0:
            raise fail(f"{chr(expected_tag)!r} string field is not safely NUL-terminated")
        cursor = field_end

    if cursor + 5 > len(bitstream) or bitstream[cursor] != ord("e"):
        raise fail("missing FPGA data tag 'e'")
    payload_length = int.from_bytes(bitstream[cursor + 1:cursor + 5], "big")
    payload_start = cursor + 5
    if payload_length != len(bitstream) - payload_start:
        raise fail("FPGA payload length does not match file size")
    payload = bitstream[payload_start:]
    if b"\x00\x00\x00\xbb\x11\x22\x00\x44" not in payload[:1024]:
        raise fail("FPGA payload lacks the expected early Zynq configuration sync sequence")

    replacement = (
        bitstream[:design_length_offset]
        + len(UBOOT_SAFE_DESIGN_NAME).to_bytes(2, "big")
        + UBOOT_SAFE_DESIGN_NAME
        + bitstream[design_end:]
    )
    if replacement[-len(payload):] != payload:
        raise fail("internal error: FPGA payload changed during metadata rewrite")
    return replacement


def write_checksums(root: Path) -> None:
    entries = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name != "SHA256SUMS":
            entries.append(f"{sha256(path)}  {path.relative_to(root).as_posix()}\n")
    (root / "SHA256SUMS").write_text("".join(entries), encoding="ascii")


def verify_linux_build(build_dir: Path, fdtget: str | None = None) -> tuple[Path, Path, Path, dict]:
    manifest_path = require_file(build_dir / "frs-linux-build-manifest.json", "Linux manifest")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BundleError(f"invalid Linux build manifest: {exc}") from exc
    if (manifest.get("status") != "PASS" or manifest.get("kernel_built") is not True
            or manifest.get("kernel_patch_applied") is not True
            or manifest.get("kernel_config_matches_stock") is not True):
        raise BundleError("Linux build did not pass the stock-config FRS kernel gate")
    try:
        verify_page_allocator_fix_manifest(manifest)
    except LinuxBundleError as exc:
        raise BundleError(str(exc)) from exc
    if manifest.get("required_kernel_config") != REQUIRED_KERNEL_CONFIG:
        raise BundleError("Linux build manifest lacks the required dual-IIO/DMAengine kernel config")

    uimage = require_file(build_dir / "uImage", "FRS uImage")
    dtb = require_file(build_dir / "devicetree.dtb", "FRS device tree")
    zimage_candidates = (
        build_dir / "zImage",
        build_dir / "kernel-out/arch/arm/boot/zImage",
    )
    zimage = next((p.resolve() for p in zimage_candidates if p.is_file() and p.stat().st_size), None)
    if zimage is None:
        raise BundleError("FRS zImage missing; rebuild the Linux image before bundling")
    if manifest.get("uimage_sha256") != sha256(uimage):
        raise BundleError("FRS uImage SHA-256 does not match its Linux manifest")
    if manifest.get("dtb_sha256") != sha256(dtb):
        raise BundleError("FRS DTB SHA-256 does not match its Linux manifest")
    if manifest.get("zimage_sha256") != sha256(zimage):
        raise BundleError("FRS zImage SHA-256 does not match its Linux manifest")
    fdtget = fdtget or shutil.which("fdtget")
    if not fdtget:
        raise BundleError("fdtget is required to validate the FRS device-tree ABI")
    try:
        verify_dual_iio_dtb(dtb, fdtget)
    except LinuxBundleError as exc:
        raise BundleError(f"FRS device-tree dual-IIO ABI check failed: {exc}") from exc
    return uimage, dtb, zimage, manifest


def verify_route(bit: Path, timing: Path, drc: Path, constraints: Path) -> dict:
    bit = require_file(bit, "routed FPGA bitstream")
    timing = require_file(timing, "routed timing report")
    drc = require_file(drc, "routed DRC report")
    methodology = require_file(bit.parent / "reports/frs_impl_methodology.rpt", "routed methodology report")
    constraints = require_file(constraints, "timing constraints")
    route_dir = bit.parent
    expected_timing = (route_dir / "reports/frs_impl_timing.rpt").resolve()
    expected_drc = (route_dir / "reports/frs_impl_drc.rpt").resolve()
    if bit.name != "system_top.bit" or timing != expected_timing or drc != expected_drc:
        raise BundleError(
            "route bitstream and reports must come from one extracted LIVE-RX profile directory"
        )
    try:
        _, _, _, route_metadata = verify_checksummed_route(route_dir)
    except LinuxBundleError as exc:
        raise BundleError(f"route artifact provenance/checksum gate failed: {exc}") from exc

    if route_metadata["CONSTRAINTS_SHA256"].lower() != sha256(constraints):
        raise BundleError(
            "supplied timing constraints do not match the XDC hashed by routed build metadata"
        )

    timing_text = timing.read_text(errors="replace")
    if not re.search(r"(?m)^\|\s*Device\s*:\s*7z020-clg400\s*$", timing_text):
        raise BundleError("timing report does not identify the 7z020-clg400 target")

    failures = check_timing(timing, constraints) + check_drc(drc)
    method_failures, _ = check_methodology(methodology, constraints)
    failures.extend(method_failures)
    start = timing_text.find("Design Timing Summary")
    summary = timing_text[start:] if start >= 0 else ""
    header = re.search(
        r"WNS\(ns\)\s+TNS\(ns\)\s+TNS Failing Endpoints\s+TNS Total Endpoints\s+"
        r"WHS\(ns\)\s+THS\(ns\)\s+THS Failing Endpoints\s+THS Total Endpoints",
        summary,
    )
    slacks = None
    if header:
        for line in summary[header.end():].splitlines():
            nums = re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", line)
            if len(nums) >= 8:
                slacks = (float(nums[0]), float(nums[4]))
                break
    if slacks is None:
        failures.append("could not parse routed setup/hold slack")
    elif slacks[0] <= 0 or slacks[1] <= 0:
        failures.append(f"both WNS and WHS must be positive; got {slacks}")
    if failures:
        raise BundleError("Vivado route rejected:\n  - " + "\n  - ".join(failures))
    return {
        "bit_sha256": sha256(bit),
        "timing_report_sha256": sha256(timing),
        "drc_report_sha256": sha256(drc),
        "methodology_report_sha256": sha256(methodology),
        "constraints_sha256": sha256(constraints),
        "source_sha": route_metadata["SOURCE_SHA"],
        "frs_test_mode": route_metadata["FRS_TEST_MODE"],
        "wns_ns": slacks[0],
        "whs_ns": slacks[1],
        "timing_gate": "PASS",
    }


def make_uenv(stock_uenv: Path) -> str:
    text = stock_uenv.read_text(encoding="ascii", errors="strict")
    matches = list(re.finditer(r"(?m)^bootdelay=[^\r\n]*$", text))
    if len(matches) != 1:
        raise BundleError(f"expected one bootdelay entry in {stock_uenv}; found {len(matches)}")
    text = text[:matches[0].start()] + (
        "# Zynq U-Boot preboot imports uEnv on SD boot before the autoboot countdown.\n"
        "bootdelay=3"
    ) + text[matches[0].end():]
    bootcmd_matches = list(re.finditer(r"(?m)^bootcmd=[^\r\n]*$", text))
    if len(bootcmd_matches) != 1:
        raise BundleError(f"expected one bootcmd entry in {stock_uenv}; found {len(bootcmd_matches)}")
    text = text[:bootcmd_matches[0].start()] + (
        "bootcmd=run frsfit"
    ) + text[bootcmd_matches[0].end():]
    if re.search(r"(?m)^(?:frs_fit_file|frsfit|frsfit_help)=", text):
        raise BundleError("stock uEnv already has FRS development variables")
    text = text.rstrip() + """

# Zynq U-Boot preboot imports this file before its autoboot countdown on SD boot.
# FRS is the default; run stockboot at the prompt to select recovery.
# stockboot selects Linux only. Power-cycle first if FRS has loaded the PL;
# a PS-only/warm reset may not restore the stock PL from BOOT.bin.
frs_fit_file=/frs/frs.itb
frsfit_help=echo At U-Boot prompt run: run frsfit
frsfit=load mmc 0 ${fit_load_address} ${frs_fit_file} && setenv bootargs console=ttyPS0,115200 maxcpus=${maxcpus} rootfstype=ramfs root=/dev/ram0 rw earlyprintk clk_ignore_unused uboot=${uboot-version} && bootm ${fit_load_address}#config-0
stockboot=echo Booting unchanged stock Linux from SD ... && load mmc 0 ${fit_load_address} ${kernel_image} && load mmc 0 ${devicetree_load_address} ${devicetree_image} && load mmc 0 ${ramdisk_load_address} ${ramdisk_image} && bootm ${fit_load_address} ${ramdisk_load_address} ${devicetree_load_address}
"""
    return text


def git_provenance(root: Path) -> dict:
    try:
        commit = command_output(["git", "-C", str(root), "rev-parse", "HEAD"])
        status = command_output(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"])
        diff = subprocess.run(
            ["git", "-C", str(root), "diff", "--binary", "HEAD"],
            check=True,
            capture_output=True,
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        return {"git_commit": None, "working_tree_clean": False, "error": str(exc)}
    return {
        "git_commit": commit,
        "working_tree_clean": not bool(status),
        "dirty_paths": [line[3:] for line in status.splitlines()],
        "tracked_diff_sha256": hashlib.sha256(diff).hexdigest(),
    }


def build(args: argparse.Namespace) -> dict:
    stock = args.stock_files.resolve()
    linux_dir = args.linux_build.resolve()
    output = args.output.resolve()
    if output.exists():
        raise BundleError(f"refusing to overwrite existing output: {output}")
    stock_files = {
        name: require_file(stock / name, f"stock boot file {name}")
        for name in ("BOOT.bin", "uImage", "devicetree.dtb", "uramdisk.image.gz", "uEnv.txt")
    }
    linux_uimage, linux_dtb, zimage, linux_manifest = verify_linux_build(linux_dir)
    route = verify_route(args.bit, args.timing, args.drc, args.constraints)
    bit = args.bit.resolve()
    server = require_file(args.server, "ARM web server")
    elf = server.read_bytes()
    if (len(elf) < 20 or elf[:4] != b"\x7fELF" or elf[4] != 1 or elf[5] != 1
            or int.from_bytes(elf[18:20], "little") != 40):
        raise BundleError("web server must be a 32-bit little-endian ARM executable")
    dumpimage, mkimage, gzip = (shutil.which(name) for name in ("dumpimage", "mkimage", "gzip"))
    if not dumpimage or not mkimage or not gzip:
        raise BundleError("dumpimage, mkimage, and gzip from uboot-tools are required")

    output.mkdir(parents=True)
    frs_dir = output / "frs"
    report_dir = frs_dir / "reports"
    recovery_dir = output / "recovery"
    report_dir.mkdir(parents=True)
    recovery_dir.mkdir()
    for name in ("BOOT.bin", "uImage", "devicetree.dtb", "uramdisk.image.gz"):
        shutil.copy2(stock_files[name], output / name)
    shutil.copy2(stock_files["uEnv.txt"], recovery_dir / "uEnv-stock.txt")
    (output / "uEnv.txt").write_text(make_uenv(stock_files["uEnv.txt"]), encoding="ascii")
    (recovery_dir / "README.txt").write_text(
        "Normal autoboot selects FRS from /frs/frs.itb. The stockboot command "
        "selects stock Linux only; it does not reload the PL. If the FRS FIT has "
        "already programmed the FPGA, fully power-cycle first (or use a reset "
        "verified to assert Zynq power-on/configuration reset) so BOOT.bin reloads "
        "stock PL; a PS-only/warm reset may not. Then interrupt FRS autoboot and "
        "run 'run stockboot'.\n",
        encoding="ascii",
    )
    shutil.copy2(linux_uimage, frs_dir / "uImage")
    shutil.copy2(linux_dtb, frs_dir / "devicetree.dtb")
    shutil.copy2(zimage, frs_dir / "zImage")
    shutil.copy2(bit, frs_dir / "system_top.bit")
    fit_bit = frs_dir / "system_top_uboot_safe.bit"
    fit_bit.write_bytes(sanitize_xilinx_bitstream(bit.read_bytes()))
    shutil.copy2(server, frs_dir / "frs-web-armv7")
    shutil.copy2(linux_dir / "frs-linux-build-manifest.json", frs_dir / "frs-linux-build-manifest.json")
    shutil.copy2(args.timing.resolve(), report_dir / "route-timing.rpt")
    shutil.copy2(args.drc.resolve(), report_dir / "route-drc.rpt")
    shutil.copy2(bit.parent / "reports/frs_impl_methodology.rpt", report_dir / "route-methodology.rpt")
    shutil.copy2(args.constraints.resolve(), report_dir / "route-constraints.xdc")

    with tempfile.TemporaryDirectory(prefix="plutosky-frs-fit-") as temporary:
        work = Path(temporary)
        ramdisk = work / "stock-initramfs.cpio.gz"
        subprocess.run(
            [dumpimage, "-T", "ramdisk", "-p", "0", "-o", str(ramdisk), str(stock_files["uramdisk.image.gz"])],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        subprocess.run([gzip, "-t", str(ramdisk)], check=True)
        staged = {
            "fpga.bit": fit_bit,
            "kernel.zImage": zimage,
            "frs.dtb": linux_dtb,
            "initramfs.cpio.gz": ramdisk,
        }
        for name, source in staged.items():
            target = work / name
            if source != target:
                shutil.copyfile(source, target)
        paths = {name: str(work / name) for name in staged}
        if any(not re.fullmatch(r"[A-Za-z0-9_./+-]+", value) for value in paths.values()):
            raise BundleError("FIT inputs have unsupported characters in their filesystem path")
        its = ITS_TEMPLATE.read_text(encoding="ascii")
        for token, value in {
            "@@FPGA_BIT@@": paths["fpga.bit"],
            "@@KERNEL_ZIMAGE@@": paths["kernel.zImage"],
            "@@FRS_DTB@@": paths["frs.dtb"],
            "@@RAMDISK_GZIP@@": paths["initramfs.cpio.gz"],
        }.items():
            its = its.replace(token, value)
        if "@@" in its:
            raise BundleError("unresolved token remains in FIT source")
        its_path = work / "frs-sd-boot.its"
        its_path.write_text(its, encoding="ascii")
        fit_path = frs_dir / "frs.itb"
        subprocess.run([mkimage, "-f", str(its_path), str(fit_path)], check=True)
        listing = command_output([dumpimage, "-l", str(fit_path)])
        for required in ("config-0", "frs-kernel", "frs-fdt", "frs-ramdisk", "frs-fpga", "FPGA Image"):
            if required not in listing:
                raise BundleError(f"generated FIT listing is missing {required!r}")
        (frs_dir / "fit-image-listing.txt").write_text(listing + "\n", encoding="utf-8")

    (output / "DEV_CARD_README.txt").write_text(
        """PlutoSky R2 / Zynq-7020 FRS development SD

Default autoboot selects the FRS FIT. This vendor U-Boot preboot imports the
SD uEnv before the autoboot countdown when booting from SD; bootdelay=3 gives
the serial console a short interrupt window. To boot both stock PL and Linux,
fully power-cycle the board (or use a reset verified to assert Zynq
POR/configuration reset), interrupt autoboot before FRS FIT loads, and run:
  run stockboot
If FRS FIT boot fails and returns to U-Boot, stock boot is not attempted
automatically; run: run stockboot. At a prompt after uEnv is imported, FRS
can be retried manually with: run frsfit

The FIT includes the routed FRS FPGA bitstream, matching FRS kernel and device
tree, and the stock initramfs. U-Boot programs the FPGA as part of FIT boot,
before Linux probes the AD936x/IIO devices. Do not hot-reconfigure the PL from
Linux. `run stockboot` loads the stock Linux kernel, DTB, and initramfs only;
it does not reload or restore the FPGA fabric. If FRS has already programmed
the PL, fully power-cycle first (or use a reset verified to assert Zynq
power-on/configuration reset) so unchanged `BOOT.bin` reloads stock PL; a
PS-only or warm reset may not reconfigure it. Then interrupt the next FRS
autoboot and run `run stockboot`. If FIT loading fails
before programming the PL, `run stockboot` at the prompt is sufficient. The
original SD card remains a separate recovery copy.

For compatibility with the vendor's unchecked 80-byte U-Boot `.bit` parser,
the FIT uses `frs/system_top_uboot_safe.bit`, with only Vivado's long design
label shortened to a NUL-terminated `frs_rx`. The FPGA configuration payload
is byte-for-byte unchanged; the original routed `.bit` is also retained.

The Vivado timing/DRC gate and FIT structure passed offline validation, but
the FIT FPGA-load path and FRS Linux have not yet been validated together on
this hardware. The custom Linux userspace/initramfs is not rebuilt; the stock
uramdisk is deliberately retained. The web server is staged but not
auto-started. See the project web_go/README.md for server options.

Keep the serial console attached during initial testing. This RX development
image is not a hardware interlock against RF transmission; do not connect or
key a transmitter during bring-up.

All files installed by the development bundle are covered by SHA256SUMS.
The installer preserves unrelated existing files on the card.
""",
        encoding="utf-8",
    )

    checkout = git_provenance(ROOT)
    manifest = {
        "format": "plutosky-r2-frs-development-sd-v1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "target": "OpenSourceSDRLab PlutoSky R2 / XC7Z020 CLG400 / AD9363",
        "development_only": True,
        "deployment_ready": False,
        "hardware_validation_performed": False,
        "device_written_by_builder": False,
        "partitioned_or_formatted": False,
        "default_boot": "FRS FIT; interrupt autoboot and run stockboot for stock recovery",
        "recovery_boot": "full power-cycle (or verified Zynq POR/configuration reset) reloads stock PL from unchanged BOOT.bin; then stockboot loads unchanged stock kernel, DTB, and initramfs",
        "frs_failure_behavior": "returns to U-Boot; stockboot only selects Linux and full power-cycle or verified POR/configuration reset is required first if FRS already programmed the PL",
        "bootloader": {
            "file": "BOOT.bin",
            "source": "unchanged file from supplied SD backup",
            "sha256": sha256(stock_files["BOOT.bin"]),
            "custom_uboot_built": False,
            "fit_fpga_boot_needs_hardware_confirmation": True,
        },
        "stock_recovery_files": {
            name: sha256(stock_files[name])
            for name in ("uImage", "devicetree.dtb", "uramdisk.image.gz")
        },
        "route_gate": route,
        "fpga_fit_bitstream": {
            "file": "frs/system_top_uboot_safe.bit",
            "source_bit_sha256": sha256(bit),
            "fit_bit_sha256": sha256(fit_bit),
            "configuration_payload_unchanged": True,
            "design_name": UBOOT_SAFE_DESIGN_NAME[:-1].decode("ascii"),
            "reason": "FIT .bit metadata must fit the vendor U-Boot parser's 80-byte buffer",
        },
        "linux_build_manifest": linux_manifest,
        "frs_fit_sha256": sha256(frs_dir / "frs.itb"),
        "source_checkout": checkout,
        "github_reproducibility": {
            "complete_from_github_alone": False,
            "reason": (
                "The stock BOOT.bin/initramfs and CLG400 Vivado vendor/IP inputs are "
                "external, user-provided prerequisites; the routed profile is now "
                "bound to its source commit and artifact checksums, but those external "
                "inputs are not fetched or rebuilt from this GitHub checkout alone."
            ),
        },
        "hardware_validation": {
            "fit_fpga_load": "not yet tested on the board",
            "frs_linux_boot": "not yet tested on the board",
            "stock_ramdisk_reused": True,
        },
    }
    (frs_dir / "development-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    write_checksums(output)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-files", required=True, type=Path)
    parser.add_argument("--linux-build", required=True, type=Path)
    parser.add_argument("--bit", required=True, type=Path)
    parser.add_argument("--timing", required=True, type=Path)
    parser.add_argument("--drc", required=True, type=Path)
    parser.add_argument("--constraints", required=True, type=Path)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        manifest = build(args)
    except (BundleError, OSError, subprocess.CalledProcessError) as exc:
        print(f"Development SD bundle refused: {exc}", file=sys.stderr)
        return 1
    print(f"Created development-card bundle: {args.output.resolve()}")
    print(f"FIT SHA-256: {manifest['frs_fit_sha256']}")
    print("This is a bundle only; no device write or hardware validation was performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
