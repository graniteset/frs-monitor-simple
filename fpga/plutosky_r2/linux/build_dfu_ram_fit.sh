#!/usr/bin/env bash
# Build a one-time FIT for the Pluto U-Boot DFU-to-RAM path. The FIT contains
# Linux, the backed-up stock DTB, and stock ramdisk; it contains no FPGA image.
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo_root=$(cd -- "$script_dir/../../.." && pwd)
template="$script_dir/dfu_ram_kernel.its.in"

usage() {
	cat <<'EOF'
Usage:
  build_dfu_ram_fit.sh --kernel-zimage PATH --stock-dtb PATH \
    --stock-ramdisk-uimage PATH --output PATH

Extracts the compressed payload from the legacy stock ramdisk uImage, then
creates and validates a FIT configuration named config@1 for this board's
ramboot_verbose/DFU-RAM path. This creates a host artifact only: it does not
access the board, program FPGA, or write SD/QSPI storage.
EOF
}

kernel_zimage=
stock_dtb=
stock_ramdisk_uimage=
output=
while (($#)); do
	case "$1" in
		--kernel-zimage) (($# >= 2)) || { usage >&2; exit 2; }; kernel_zimage=$2; shift 2 ;;
		--stock-dtb) (($# >= 2)) || { usage >&2; exit 2; }; stock_dtb=$2; shift 2 ;;
		--stock-ramdisk-uimage) (($# >= 2)) || { usage >&2; exit 2; }; stock_ramdisk_uimage=$2; shift 2 ;;
		--output) (($# >= 2)) || { usage >&2; exit 2; }; output=$2; shift 2 ;;
		--help|-h) usage; exit 0 ;;
		*) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
	esac
done

if [[ -z $kernel_zimage || -z $stock_dtb || -z $stock_ramdisk_uimage || -z $output ]]; then
	usage >&2
	exit 2
fi

for tool in dumpimage mkimage file gzip sha256sum stat realpath sed; do
	command -v "$tool" >/dev/null || { printf 'Required tool is missing: %s\n' "$tool" >&2; exit 1; }
done

cd "$repo_root"
kernel_zimage=$(realpath -e -- "$kernel_zimage")
stock_dtb=$(realpath -e -- "$stock_dtb")
stock_ramdisk_uimage=$(realpath -e -- "$stock_ramdisk_uimage")
[[ -f $kernel_zimage && -s $kernel_zimage && -f $stock_dtb && -s $stock_dtb && \
	-f $stock_ramdisk_uimage && -s $stock_ramdisk_uimage ]] || {
	echo 'All input images must be non-empty regular files.' >&2
	exit 1
}

kernel_description=$(file -b -- "$kernel_zimage")
dtb_description=$(file -b -- "$stock_dtb")
[[ $kernel_description == *'ARM boot executable zImage'* ]] || {
	printf 'Expected ARM zImage, got: %s\n' "$kernel_description" >&2
	exit 1
}
[[ $dtb_description == *'Device Tree Blob'* ]] || {
	printf 'Expected compiled device tree, got: %s\n' "$dtb_description" >&2
	exit 1
}
dumpimage -T ramdisk -l "$stock_ramdisk_uimage" | grep -q 'RAMDisk Image' || {
	echo 'Stock ramdisk input is not a legacy U-Boot RAMDisk image.' >&2
	exit 1
}

output_dir=$(dirname -- "$output")
mkdir -p -- "$output_dir"
output_dir=$(realpath -e -- "$output_dir")
output="$output_dir/$(basename -- "$output")"

tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/plutosky-dfu-fit.XXXXXX")
trap 'rm -rf -- "$tmp_dir"' EXIT
ramdisk_gzip="$tmp_dir/stock-ramdisk.cpio.gz"
dumpimage -T ramdisk -p 0 -o "$ramdisk_gzip" "$stock_ramdisk_uimage"
gzip -t "$ramdisk_gzip"

# The DTS /incbin/ paths are quoted; reject special characters rather than
# risking a malformed generated ITS. Project paths satisfy this restriction.
for path in "$kernel_zimage" "$stock_dtb" "$ramdisk_gzip"; do
	if [[ ! $path =~ ^[A-Za-z0-9_./+-]+$ ]]; then
		printf 'Input path has characters unsupported by the ITS template: %s\n' "$path" >&2
		exit 1
	fi
done
sed \
	-e "s|@@KERNEL_ZIMAGE@@|$kernel_zimage|g" \
	-e "s|@@STOCK_DTB@@|$stock_dtb|g" \
	-e "s|@@RAMDISK_GZIP@@|$ramdisk_gzip|g" \
	"$template" > "$tmp_dir/ramboot.its"

mkimage -f "$tmp_dir/ramboot.its" "$output"
image_listing=$(dumpimage -l "$output")
printf '%s\n' "$image_listing"
for expected in 'config@1' 'linux-kernel' 'fdt' 'ramdisk'; do
	grep -Fq "$expected" <<<"$image_listing" || {
		printf 'FIT is missing expected component: %s\n' "$expected" >&2
		exit 1
	}
done
if grep -Eq 'Image [0-9]+ \(fpga' <<<"$image_listing"; then
	echo 'Refusing FIT containing an FPGA image.' >&2
	exit 1
fi

image_bytes=$(stat -c '%s' "$output")
dfu_ram_limit=$((0xE00000))
if (( image_bytes > dfu_ram_limit )); then
	printf 'FIT is %s bytes; U-Boot firmware.dfu RAM window is only %s bytes.\n' \
		"$image_bytes" "$dfu_ram_limit" >&2
	exit 1
fi

printf '\nDFU RAM FIT: %s bytes (limit %s); load address 0x02080000; config@1\n' \
	"$image_bytes" "$dfu_ram_limit"
sha256sum "$kernel_zimage" "$stock_dtb" "$stock_ramdisk_uimage" "$output"
printf '\nAfter entering U-Boot RAM DFU, host command:\n'
printf '  dfu-util -d 0456:b674 -a firmware.dfu -D %q\n' "$output"
