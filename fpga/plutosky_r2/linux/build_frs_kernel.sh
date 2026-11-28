#!/usr/bin/env bash
set -euo pipefail

# Build only the custom FRS Linux kernel + device tree in an ignored work dir.
# Never writes the SD card, staged vendor tree, U-Boot, or BOOT.bin.

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo_root=$(cd -- "$script_dir/../../.." && pwd)
vendor_root=${FRS_VENDOR_ROOT:-"$repo_root/work/vendor_plutosky_r2"}
boot_files=${FRS_BOOT_FILES:-"$repo_root/work/backups/plutosky_sd_2026-09-26"}
cross_compile=${CROSS_COMPILE:-"$vendor_root/src/buildroot/output/host/bin/arm-linux-gnueabihf-"}
llvm_target=${FRS_LLVM_TARGET:-arm-linux-gnueabihf-}
requested_toolchain=${FRS_TOOLCHAIN:-auto}
toolchain=
llvm_binutils=(ld.lld llvm-ar llvm-nm llvm-objcopy llvm-objdump llvm-readelf llvm-strip)
dtc_bin=${DTC:-"$(command -v dtc || true)"}
fdtoverlay_bin=${FDTOVERLAY:-"$(command -v fdtoverlay || true)"}
fdtget_bin=${FDTGET:-"$(command -v fdtget || true)"}
jobs=${JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || printf '2')}

for path in "$vendor_root/.git" "$vendor_root/src/linux/Makefile" \
	"$boot_files/uImage" "$boot_files/devicetree.dtb" "$script_dir/0002-frs-audio-iio-endpoint.patch" \
	"$script_dir/frs-rx-only.dtso" "$script_dir/frs-disable-unmapped-axi-peripherals.dtso" \
	"$script_dir/frs-audio-iio.dtso"; do
	if [[ ! -e "$path" ]]; then
		printf 'Required input missing: %s\n' "$path" >&2
		exit 2
	fi
done

if [[ -z "$dtc_bin" || -z "$fdtoverlay_bin" || -z "$fdtget_bin" ]]; then
	printf 'Need dtc, fdtoverlay, and fdtget on PATH.\n' >&2
	exit 2
fi

case "$requested_toolchain" in
	auto)
		if [[ -x "${cross_compile}gcc" ]]; then
			toolchain=gcc
		elif command -v clang >/dev/null && command -v ld.lld >/dev/null \
			&& command -v mkimage >/dev/null && command -v dumpimage >/dev/null; then
			all_llvm_tools=1
			for tool in "${llvm_binutils[@]}"; do
				command -v "$tool" >/dev/null || all_llvm_tools=0
			done
			if [[ $all_llvm_tools == 1 ]]; then toolchain=llvm; fi
		fi
		;;
	gcc)
		[[ -x "${cross_compile}gcc" ]] && toolchain=gcc
		;;
	llvm)
		all_llvm_tools=1
		for tool in clang mkimage dumpimage "${llvm_binutils[@]}"; do
			command -v "$tool" >/dev/null || all_llvm_tools=0
		done
		[[ $all_llvm_tools == 1 ]] && toolchain=llvm
		;;
	*)
		printf 'FRS_TOOLCHAIN must be auto, gcc, or llvm (got %s).\n' "$requested_toolchain" >&2
		exit 2
		;;
esac

# The FRS audio-DMAC overlay uses the captured stock DTB's clock-controller
# phandle directly because that DTB has no symbols. Fail before composing the
# overlays if the base image no longer matches that reviewed ABI.
clock_controller=/amba/slcr@f8000000/clkc@100
base_clock_phandle=$("$fdtget_bin" -t x "$boot_files/devicetree.dtb" \
	"$clock_controller" phandle 2>/dev/null || true)
base_clock_cells=$("$fdtget_bin" -t x "$boot_files/devicetree.dtb" \
	"$clock_controller" '#clock-cells' 2>/dev/null || true)
if [[ "$base_clock_phandle" != "2" || "$base_clock_cells" != "1" ]]; then
	printf 'Refusing base DTB: expected %s phandle 0x2 and #clock-cells=1 (got phandle %s, cells %s).\n' \
		"$clock_controller" "${base_clock_phandle:-missing}" "${base_clock_cells:-missing}" >&2
	exit 2
fi

build_kernel=1
if [[ -z "$toolchain" ]]; then
	if [[ ${FRS_DTB_ONLY:-0} == 1 ]]; then
		build_kernel=0
		printf 'No complete ARM GCC/LLVM toolchain found; will validate patch/config/DT only.\n' >&2
	else
	printf 'No complete ARM kernel toolchain found. Selected mode: %s.\n' "$requested_toolchain" >&2
	printf 'Install GCC cross tools or clang/LLVM tools plus mkimage; see linux/README.md.\n' >&2
	exit 2
	fi
fi

if [[ $build_kernel == 1 ]]; then
	for tool in mkimage dumpimage; do
		if ! command -v "$tool" >/dev/null; then
			printf 'Kernel image tool missing from PATH: %s (install uboot-tools).\n' "$tool" >&2
			exit 2
		fi
	done
fi

make_toolchain_args=()
if [[ $toolchain == gcc ]]; then
	make_toolchain_args=(CROSS_COMPILE="$cross_compile")
	printf 'Kernel toolchain: GCC (%sgcc).\n' "$cross_compile"
elif [[ $toolchain == llvm ]]; then
	make_toolchain_args=(LLVM=1 CROSS_COMPILE="$llvm_target")
	printf 'Kernel toolchain: clang/LLVM (target %s).\n' "${llvm_target%-}"
fi

vendor_clean=$(git -C "$vendor_root" status --porcelain -- src/linux)
if [[ -n "$vendor_clean" ]]; then
	printf 'Refusing non-clean staged Linux source (read-only source expected):\n%s\n' "$vendor_clean" >&2
	exit 2
fi

stamp=$(date -u +%Y%m%dT%H%M%SZ)
build_root="$repo_root/work/frs-linux-image-$stamp"
if [[ -e "$build_root" ]]; then
	printf 'Build path already exists: %s\n' "$build_root" >&2
	exit 2
fi
linux_src="$build_root/source/src/linux"
mkdir -p "$(dirname "$linux_src")"
linux_source_cache=${FRS_LINUX_SOURCE_CACHE:-"$repo_root/work/cache"}
source_provenance="$build_root/upstream-source-provenance.json"
# The staged vendor Linux archive is incomplete for ARM/Zynq builds. Instead,
# use the complete ADI Linux tree pinned as the gitlink by Pluto firmware v0.38.
# It is a kernel-version-matched baseline, not proven identical to this board's
# downstream dirty firmware image. Extraction and FRS patching are disposable.
python3 "$repo_root/ci/prepare_adi_linux_source.py" \
	--cache-root "$linux_source_cache" --source-dir "$linux_src" \
	--manifest "$source_provenance"

# `git apply -C <nested-dir>` resolves patch paths from the repository root.
# The extracted source has no .git directory, so using `git -C "$linux_src"`
# silently targets the parent project root and can report success without
# changing the extracted kernel source. Pin the destination explicitly and
# assert the separate driver source marker afterwards. Never rewrite the
# cf_axi_adc source: the stock capture remains raw I/Q.
linux_src_rel=${linux_src#"$repo_root"/}
git -C "$repo_root" apply --check --no-index --directory="$linux_src_rel" \
	"$script_dir/0002-frs-audio-iio-endpoint.patch"
git -C "$repo_root" apply --no-index --directory="$linux_src_rel" \
	"$script_dir/0002-frs-audio-iio-endpoint.patch"
if ! grep -q 'graniteset,frs-audio-iio-v1' \
	"$linux_src/drivers/iio/adc/frs_audio_iio.c"; then
	printf 'Separate FRS audio IIO driver patch did not land in extracted kernel source.\n' >&2
	exit 2
fi
# Backport the upstream Linux 5.15.94 __free_pages race fix. Apply only to
# this disposable source tree, and fail closed if either the patch context or
# the resulting source-level invariant differs from the reviewed version.
page_alloc_fix="$script_dir/0003-linux-5.15.94-page-allocator-free-race.patch"
git -C "$repo_root" apply --check --no-index --directory="$linux_src_rel" \
	"$page_alloc_fix"
git -C "$repo_root" apply --no-index --directory="$linux_src_rel" \
	"$page_alloc_fix"
python3 "$repo_root/ci/check_frs_page_alloc_fix.py" \
	"$linux_src/mm/page_alloc.c"
# Some kernel archive tools lose executable bits on shebang scripts. Restore
# them only in the disposable source copy before invoking kbuild.
while IFS= read -r -d '' helper; do
	if IFS= read -r first_line < "$helper" && [[ $first_line == '#!'* ]]; then
		chmod u+x "$helper"
	fi
done < <(find "$linux_src" -type f \
	\( -path '*/scripts/*' -o -path '*/tools/*' -o -name '*.sh' -o -name '*.py' \) -print0)
config_file="$build_root/stock-kernel.config"
bash "$linux_src/scripts/extract-ikconfig" "$boot_files/uImage" > "$config_file"
if ! grep -q '^CONFIG_IKCONFIG=y$' "$config_file"; then
	printf 'Could not extract embedded Linux config from stock uImage.\n' >&2
	exit 2
fi
# Linux 5.15 exposes pahole capability probes as generated Kconfig symbols.
# Pin that unused host-dependent capability off when the supplied stock config
# has BTF disabled, so olddefconfig is reproducible across host pahole versions.
# If BTF is enabled, leave the tool selection untouched.
pahole_args=()
if ! grep -qx 'CONFIG_DEBUG_INFO_BTF=y' "$config_file"; then
	pahole_args=(PAHOLE=/bin/false)
fi

# Keep build products out of the source tree; copy the exact embedded config.
kernel_out="$build_root/kernel-out"
mkdir -p "$kernel_out"
cp "$config_file" "$kernel_out/.config"
if [[ $build_kernel == 1 ]]; then
	# This is the only intentional config delta: the distinct audio endpoint.
	"$linux_src/scripts/config" --file "$kernel_out/.config" --enable FRS_AUDIO_IIO
	make -C "$linux_src" O="$kernel_out" ARCH=arm \
		"${make_toolchain_args[@]}" "${pahole_args[@]}" olddefconfig
fi
cp "$kernel_out/.config" "$build_root/effective-kernel.config"
kernel_config_drift=0
if ! cmp -s "$build_root/stock-kernel.config" "$build_root/effective-kernel.config"; then
	diff -u "$build_root/stock-kernel.config" "$build_root/effective-kernel.config" \
		> "$build_root/effective-kernel.config.diff" || true
	changed_options=$(python3 "$repo_root/ci/check_frs_kernel_config_drift.py" \
		"$build_root/stock-kernel.config" "$build_root/effective-kernel.config")
	printf 'Kernel config delta saved at %s. Changed options: %s\n' \
		"$build_root/effective-kernel.config.diff" "${changed_options//$'\n'/, }" >&2
	toolchain_drift=$(printf '%s\n' "$changed_options" | grep -vx 'CONFIG_FRS_AUDIO_IIO' || true)
	if [[ -n "$toolchain_drift" && $toolchain == llvm && ${FRS_ALLOW_LLVM_CONFIG_DRIFT:-0} == 1 ]]; then
		kernel_config_drift=1
		printf 'WARNING: explicit LLVM experimental mode accepts the reviewed compiler-only delta; output is EXPERIMENTAL_CONFIG_DRIFT and not deployable.\n' >&2
	elif [[ -n "$toolchain_drift" ]]; then
		printf 'Refusing to build with config drift. Only an explicit LLVM experimental build may proceed; see linux/README.md. Diff follows:\n' >&2
		diff -u "$build_root/stock-kernel.config" "$build_root/effective-kernel.config" >&2 || true
		exit 2
	else
		printf 'Accepted expected FRS kernel delta: CONFIG_FRS_AUDIO_IIO=y; stock raw-IQ configuration remains enabled.\n'
	fi
fi
required_configs=(CONFIG_FPGA CONFIG_FPGA_MGR_ZYNQ_FPGA CONFIG_CF_AXI_ADC CONFIG_IIO CONFIG_IIO_BUFFER CONFIG_IIO_BUFFER_DMA)
if [[ $build_kernel == 1 ]]; then
	required_configs+=(CONFIG_IIO_BUFFER_DMAENGINE CONFIG_FRS_AUDIO_IIO)
fi
for required_config in "${required_configs[@]}"; do
	if ! grep -qx "${required_config}=y" "$build_root/effective-kernel.config"; then
		printf 'Required kernel option is not enabled: %s=y\n' "$required_config" >&2
		exit 2
	fi
done

dt_overlay="$build_root/frs-rx-only.dtbo"
dt_unmapped_overlay="$build_root/frs-disable-unmapped-axi-peripherals.dtbo"
dt_audio_overlay="$build_root/frs-audio-iio.dtbo"
dtb_out="$build_root/devicetree.dtb"
"$dtc_bin" -@ -I dts -O dtb -o "$dt_overlay" "$script_dir/frs-rx-only.dtso"
"$dtc_bin" -@ -I dts -O dtb -o "$dt_unmapped_overlay" "$script_dir/frs-disable-unmapped-axi-peripherals.dtso"
"$dtc_bin" -@ -I dts -O dtb -o "$dt_audio_overlay" "$script_dir/frs-audio-iio.dtso"
"$fdtoverlay_bin" -i "$boot_files/devicetree.dtb" -o "$dtb_out" "$dt_overlay" "$dt_unmapped_overlay" "$dt_audio_overlay"

# Fail early if the overlay was accepted syntactically but missed a node.
if "$fdtget_bin" -p "$dtb_out" /fpga-axi@0/cf-ad9361-lpc@79020000 | grep -qx 'graniteset,frs-packed-audio-v1'; then
	printf 'Refusing DTB that relabels the stock raw-IQ endpoint as FRS audio.\n' >&2
	exit 2
fi
"$fdtget_bin" -t s "$dtb_out" /fpga-axi@0/cf-ad9361-lpc@79020000 compatible | grep -qx 'adi,axi-ad9361-6.00.a'
"$fdtget_bin" -t s "$dtb_out" /fpga-axi@0/dma@7c400000 compatible | grep -qx 'adi,axi-dmac-1.00.a'
if [[ $("$fdtget_bin" -t s "$dtb_out" /fpga-axi@0/dma@7c400000 status 2>/dev/null || true) == "disabled" ]]; then
	printf 'Refusing DTB with the stock raw-IQ RX DMA disabled.\n' >&2
	exit 2
fi
"$fdtget_bin" -t s "$dtb_out" /fpga-axi@0/frs-audio-iio@7c450000 compatible | grep -qx 'graniteset,frs-audio-iio-v1'
"$fdtget_bin" -t s "$dtb_out" /fpga-axi@0/frs-audio-iio@7c450000 dma-names | grep -qx 'rx'
if [[ $("$fdtget_bin" -t x "$dtb_out" /fpga-axi@0/frs-audio-iio@7c450000 reg) != "7c450000 1000" ]]; then
	printf 'Refusing DTB: FRS status MMIO must map to 0x7c450000/0x1000.\n' >&2
	exit 2
fi
"$fdtget_bin" -t s "$dtb_out" /fpga-axi@0/dma@7c440000 compatible | grep -qx 'adi,axi-dmac-1.00.a'
audio_dma_phandle=$("$fdtget_bin" -t x "$dtb_out" /fpga-axi@0/dma@7c440000 phandle)
audio_dma_ref=$("$fdtget_bin" -t x "$dtb_out" /fpga-axi@0/frs-audio-iio@7c450000 dmas)
if [[ "$audio_dma_ref" != "$audio_dma_phandle 0" ]]; then
	printf 'Refusing DTB: FRS IIO dmas must reference dma@7c440000 channel 0 (got %s, provider phandle %s).\n' \
		"$audio_dma_ref" "$audio_dma_phandle" >&2
	exit 2
fi
if [[ $("$fdtget_bin" -t x "$dtb_out" /fpga-axi@0/dma@7c440000 interrupts) != "0 3a 4" ]]; then
	printf 'Refusing DTB: FRS DMA must use GIC SPI 58, level-high (0 58 4).\n' >&2
	exit 2
fi
if [[ $("$fdtget_bin" -t x "$dtb_out" /fpga-axi@0/dma@7c440000 clocks) != "2 10" ]]; then
	printf 'Refusing DTB: FRS DMA must use clock provider phandle 0x2, clock 16.\n' >&2
	exit 2
fi
raw_dma_phandle=$("$fdtget_bin" -t x "$dtb_out" /fpga-axi@0/dma@7c400000 phandle)
raw_dma_ref=$("$fdtget_bin" -t x "$dtb_out" /fpga-axi@0/cf-ad9361-lpc@79020000 dmas)
if [[ "$raw_dma_ref" != "$raw_dma_phandle 0" ]]; then
	printf 'Refusing DTB: stock cf-ad9361-lpc must remain connected to raw-IQ dma@7c400000 channel 0 (got %s).\n' \
		"$raw_dma_ref" >&2
	exit 2
fi
"$fdtget_bin" -t s "$dtb_out" /fpga-axi@0/cf-ad9361-dds-core-lpc@79024000 status | grep -qx disabled
"$fdtget_bin" -t s "$dtb_out" /fpga-axi@0/dma@7c420000 status | grep -qx disabled
for unmapped_node in /fpga-axi@0/i2c@41600000 /fpga-axi@0/mwipcore@43c00000; do
	if [[ $("$fdtget_bin" -t s "$dtb_out" "$unmapped_node" status 2>/dev/null || true) != "disabled" ]]; then
		printf 'Refusing FRS DTB: unmapped PL peripheral %s must be disabled.\n' "$unmapped_node" >&2
		exit 2
	fi
done
[[ $("$fdtget_bin" -t i "$dtb_out" /amba/spi@e0006000/ad9361-phy@0 adi,digital-interface-tune-skip-mode) == "2" ]]
[[ $("$fdtget_bin" -t i "$dtb_out" /amba/spi@e0006000/ad9361-phy@0 adi,rx-data-clock-delay) == "0" ]]
[[ $("$fdtget_bin" -t i "$dtb_out" /amba/spi@e0006000/ad9361-phy@0 adi,rx-data-delay) == "4" ]]
[[ $("$fdtget_bin" -t i "$dtb_out" /amba/spi@e0006000/ad9361-phy@0 adi,tx-attenuation-mdB) == "89750" ]]

if [[ $build_kernel == 1 ]]; then
	make -C "$linux_src" O="$kernel_out" ARCH=arm \
		"${make_toolchain_args[@]}" "${pahole_args[@]}" \
		-j"$jobs" uImage UIMAGE_LOADADDR=0x8000
	cp "$kernel_out/arch/arm/boot/uImage" "$build_root/uImage"
	cp "$kernel_out/arch/arm/boot/zImage" "$build_root/zImage"
	if ! command -v dumpimage >/dev/null; then
		printf 'Need dumpimage (from uboot-tools) to validate the generated uImage.\n' >&2
		exit 2
	fi
	image_header=$(dumpimage -l "$build_root/uImage")
	printf '%s\n' "$image_header"
	grep -Eiq '(Architecture:[[:space:]]*ARM|Image Type:[[:space:]]*ARM Linux Kernel Image)' <<<"$image_header"
	grep -Eiq '(OS:[[:space:]]*Linux|Image Type:.*Linux Kernel Image|Type:.*Kernel Image)' <<<"$image_header"
	for driver_marker in frs-audio frs_record_pair graniteset,frs-audio-iio-v1 frs_audio_iio; do
		if ! grep -aFq "$driver_marker" "$kernel_out/vmlinux"; then
			printf 'FRS driver marker is missing from linked vmlinux: %s\n' "$driver_marker" >&2
			exit 2
		fi
	done
else
	printf 'Skipping uImage build because FRS_DTB_ONLY=1 and no complete ARM toolchain was found.\n'
fi

printf '\nFRS kernel/DT outputs are in %s\n' "$build_root"
if [[ $build_kernel == 1 ]]; then
	printf '  uImage       (legacy recovery/boot file)\n'
	printf '  zImage       (kernel payload for the FPGA+Linux FIT)\n'
fi
printf '  devicetree.dtb (replace only the DTB after review)\n'
printf '  stock-kernel.config and effective-kernel.config\n'
printf 'Board-backup uramdisk.image.gz and BOOT.bin were not changed or rebuilt.\n'
printf 'TX LO still requires runtime powerdown before RF testing; see linux/README.md.\n'

# Machine-readable input for the offline deployment-bundle gate. A DTB-only
# run is explicitly non-deployable and has no kernel hash.
python3 - "$build_root" "$build_kernel" "$kernel_config_drift" \
	"$script_dir/0002-frs-audio-iio-endpoint.patch" "$page_alloc_fix" \
	"$vendor_root" "$toolchain" <<'PY'
import hashlib
import json
import pathlib
import subprocess
import sys

build_root = pathlib.Path(sys.argv[1])
kernel_built = sys.argv[2] == "1"
config_drift = sys.argv[3] == "1"
patch = pathlib.Path(sys.argv[4])
allocator_fix = pathlib.Path(sys.argv[5])
vendor_root = pathlib.Path(sys.argv[6])
toolchain = sys.argv[7]

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

doc = {
    "status": "EXPERIMENTAL_CONFIG_DRIFT" if config_drift else ("PASS" if kernel_built else "DTB_ONLY"),
    "kernel_built": kernel_built,
    "toolchain": toolchain if kernel_built else "none",
    "kernel_config_matches_stock": kernel_built and not config_drift,
    "kernel_config_expected_delta": ["CONFIG_FRS_AUDIO_IIO=y"],
    "kernel_patch_applied": True,
    "kernel_allocator_fix_applied": True,
    "kernel_allocator_fix_upstream_commit": "462a8e08e0e6287e5ce13187257edbf24213ed03",
    "linux_source_provenance": json.loads(
        (build_root / "upstream-source-provenance.json").read_text(encoding="utf-8")
    ),
    "dtb_sha256": digest(build_root / "devicetree.dtb"),
    "kernel_patch_sha256": digest(patch),
    "kernel_allocator_fix_sha256": digest(allocator_fix),
    "kernel_config_sha256": digest(build_root / "effective-kernel.config"),
    "required_kernel_config": {
    "CONFIG_FPGA": "y",
    "CONFIG_FPGA_MGR_ZYNQ_FPGA": "y",
    "CONFIG_CF_AXI_ADC": "y",
    "CONFIG_IIO": "y",
        "CONFIG_IIO_BUFFER": "y",
        "CONFIG_IIO_BUFFER_DMA": "y",
        "CONFIG_IIO_BUFFER_DMAENGINE": "y",
        "CONFIG_FRS_AUDIO_IIO": "y",
    },
    "source_commit": subprocess.check_output(
        ["git", "-C", str(vendor_root), "rev-parse", "HEAD"], text=True
    ).strip(),
}
doc["linux_source_commit"] = doc["linux_source_provenance"]["source_commit"]
if kernel_built:
    doc["uimage_sha256"] = digest(build_root / "uImage")
    doc["zimage_sha256"] = digest(build_root / "zImage")
(build_root / "frs-linux-build-manifest.json").write_text(
    json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
)
PY
printf '  frs-linux-build-manifest.json (DTB_ONLY/EXPERIMENTAL_CONFIG_DRIFT is not deployable)\n'
