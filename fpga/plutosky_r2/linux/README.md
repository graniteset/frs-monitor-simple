# FRS Linux kernel and device-tree profile

The FRS RTL emits one little-endian 64-bit DMA word per scan frame. Its
fields are protocol fields, not converter samples:

| Bits | Meaning |
| --- | --- |
| 63:62 | Record count; currently `2` |
| 61:42 | Reserved; must be zero |
| 41:21 | Second `{channel[4:0], signed Q1.15 audio[15:0]}` record |
| 20:0 | First `{channel[4:0], signed Q1.15 audio[15:0]}` record |

# Dual-IIO data path

The board exposes two independent receive endpoints. Keep the vendor
`cf-ad9361-lpc` endpoint and its existing RX DMA as ordinary raw-IQ; its scan
format remains converter I/Q and must not be passed to the FRS audio decoder.
The FRS samples use a separate `frs-audio` IIO endpoint, supplied by
`frs_audio_iio.c`, with its own DMAengine buffer. Userspace reads
`frs-audio/data0`; `data0` is the generic-data channel ID, while
`frs_record_pair` is only its `extend_name` label. The 64-bit little-endian
transport carries two tagged 21-bit channel/audio records per word.

The FRS endpoint patch is `0002-frs-audio-iio-endpoint.patch`, applied only
to a disposable copy of the ADI Linux 5.15.0 source pinned by Pluto firmware
v0.38. It adds the separate `graniteset,frs-audio-iio-v1` platform driver and
the `CONFIG_FRS_AUDIO_IIO` Kconfig symbol. The build also backports the minimal
upstream Linux 5.15.94 `__free_pages()` race fix in
`0003-linux-5.15.94-page-allocator-free-race.patch` (upstream commit
`462a8e08e0e6287e5ce13187257edbf24213ed03`). The known race checks `PageHead`
after dropping the last page reference, which can race with page reuse and
free compound-page tails twice. This is a plausible preventive fix for the
observed generic page-allocator corruption, not proof that it caused the
board's Oops. A source-level guard verifies the saved-head check appears once
and precedes `put_page_testzero()`; patch context drift or pre-application
fails closed. The generated kernel must enable
`CONFIG_FRS_AUDIO_IIO=y` and `CONFIG_IIO_BUFFER_DMAENGINE=y` (along with the
stock IIO/DMA options). The patch does not change the stock ADC IIO scan ABI.

Do **not** apply the legacy
`0001-cf-axi-adc-frs-payload-iio.patch` for this dual-stream design, and do
not set `graniteset,frs-packed-audio-v1` on the stock `cf-ad9361-lpc` node.
Those legacy changes relabel the original raw-IQ endpoint and conflict with
the separate-endpoint architecture.

The generated FRS device tree composes three overlays against the verified
Pluto-derived base DTB from
`work/backups/plutosky_sd_2026-09-26/devicetree.dtb`:

- `frs-rx-only.dtso` applies the RX-only AD936x tuning/attenuation policy.
- `frs-disable-unmapped-axi-peripherals.dtso` disables the absent PL AXI IIC
  at `/fpga-axi@0/i2c@41600000` and the unmapped MathWorks IP core at
  `/fpga-axi@0/mwipcore@43c00000`. The latter currently has no enabled driver,
  but disabling both stale stock nodes prevents future probes from touching
  address ranges not implemented by the FRS PL design. The overlay does not
  alter PS I2C controllers.
- `frs-audio-iio.dtso` adds a second AXI-DMAC provider at `0x7c440000` and the
  separate `frs-audio-iio@7c450000` consumer with `dma-names = "rx"`; that
  platform node also carries the read-only sticky-status MMIO resource. The
  existing raw-IQ DMA remains enabled and unchanged.

### RX phase timing experiment — not validated for hardware

`frs-rx-only.dtso` currently pins `adi,rx-data-clock-delay = <0>`,
`adi,rx-data-delay = <4>`, and
`adi,digital-interface-tune-skip-mode = <2>` (`SKIP_ALL`). The companion XDC
models data-minus-clock as a provisional 3..5 LSB sensitivity interval around
the configured value 4. This is an experimental timing assumption, not a
validated timing result or a hardware default. The latest local uncommitted
live-RX route reports WNS `+0.913 ns`, WHS `+0.029 ns`, and TNS/THS `0` with
zero failing endpoints. It remains rejected by the strict gate because it
misses the required `+0.150 ns` hold margin and methodology findings remain.
These local reports/checkpoints are not bound to a clean commit/run-evidence
manifest and are not an accepted/deployable route artifact or bitstream. Keep
the radio's existing default unchanged until a provenance-bound candidate has
a reviewed passing route and board PRBS, register-readback, and real-IQ
validation. Building or merging the overlay does not itself validate or apply
the phase.

## FRS status-register ABI

The Vivado build adds a read-only AXI-Lite peripheral on CPU interconnect M10
at `0x7c450000` (4 KiB window). The audio IIO device-tree node carries that
same `reg` range; its Linux driver maps the resource and exposes the word as
a read-only `status` file in the `frs-audio` IIO sysfs directory. The single
32-bit register at offset `0x00` has this ABI:

| Bit | Meaning |
| --- | --- |
| 0 | AD9363-side sample FIFO overflow or input sample dropped before the FRS FIFO |
| 1 | I/Q valid or enable pairing mismatch |
| 2 | FRS audio DMA FIFO rejected a write |
| 3 | Band 1 channelizer overrun |
| 4 | Band 2 channelizer overrun |
| 5 | Invalid channel indication |
| 31:6 | Reserved, read as zero |

Each source event is made sticky in its generating clock domain (ADC `l_clk`
for bits 0–1, DSP/FCLK0 for bits 2–5), then synchronized one bit at a time
through two destination flops. Flags hold until the corresponding source reset;
software cannot clear them, and writes return AXI `SLVERR`. This avoids narrow
pulse loss and unsafe asynchronous counter sampling, but it reports only that
an event occurred, not its count or exact sample index. The register does not
report internal errors from the independent stock raw-IQ DMA, ADC overrange,
or memory-side errors from the FRS DMA; those remain separate diagnostics.

On a rebuilt FRS image, find and read the status attribute with:

```sh
for d in /sys/bus/iio/devices/iio:device*; do
    [ -r "$d/name" ] && [ "$(cat "$d/name")" = frs-audio ] || continue
    cat "$d/status"
done
```

This is a driver-backed Linux interface, not a verified facility in the
current stock image. Source-level driver/DT/Tcl tests cover the ABI and mapping;
actual userspace readback still needs a Vivado-generated image and hardware
validation. No status readback has been validated on-board yet.

The audio overlay's clock-controller phandle and candidate DMA interrupt are
specific to the captured base DTB and expected Vivado design; tests verify
the phandle and endpoint topology, but only a hardware boot/capture can
validate DMA wiring and runtime behavior. The overlay does not change the
stock base DTB or infer/assign CLG400 package pins.

`web_go` must consume only `frs-audio/data0` for the packed audio protocol.
Use `iio_info` on the running device to confirm both `cf-ad9361-lpc` and
`frs-audio` exist before testing the respective raw-IQ and audio readers.

## RX-only safety

The ADI driver has no device-tree property that powers down the TX synthesizer
at probe. The overlay therefore removes the Linux TX DDS/DMA controls, requests
maximum TX attenuation (89.75 dB), and enables the driver's documented
`adi,tx-lo-powerdown-managed-enable` behavior, but this is not by itself a
hardware TX inhibit. Before any RF test, explicitly power down the TX LO using
the driver's supported IIO `powerdown` channel control after Linux has booted.
For the usual `ad9361-phy` device name, the verified driver ABI is:

```sh
found=0
for d in /sys/bus/iio/devices/iio:device*; do
  [ -r "$d/name" ] && [ "$(cat "$d/name")" = ad9361-phy ] || continue
  found=1
  if ! printf '1\n' > "$d/out_altvoltage1_TX_LO_powerdown" ||
     [ "$(cat "$d/out_altvoltage1_TX_LO_powerdown")" != 1 ]; then
    echo 'TX LO powerdown failed; refusing RX-only startup' >&2
    exit 1
  fi
  break
done
test "$found" = 1 || { echo 'AD9361 PHY not found; refusing RX-only startup' >&2; exit 1; }
```

This writes the ADI-supported TX LO powerdown control; it is volatile and must
be applied on every boot. The backed-up root filesystem's `S98autostart`
sources `/mnt/jffs2/autorun.sh` during startup, so the command can later be
added to that existing hook before starting the FRS server; do not overwrite
any existing autorun content. The snippet intentionally fails if the PHY or
attribute is missing, so the server must be started only after a successful
powerdown. No such hook has been installed on the board. The Buildroot
configuration needed to reproduce its ramdisk is absent, so this deliverable
does not rebuild or replace the ramdisk. Do not transmit; this RX-only profile
is for receive validation, not a certified RF interlock.

## Apply and inspect

The reproducible build driver downloads and hash-checks the complete ADI Linux
source pinned by official Pluto firmware v0.38, extracts it into a fresh
ignored `work/` directory, applies the dual-IIO patch and the focused upstream
page-allocator fix to that copy, enables `CONFIG_FRS_AUDIO_IIO`, extracts the stock `.config` from the backed-up
`uImage`, and merges the FRS, audio-IIO, and unmapped-PL-peripherals overlays. It validates
that the raw-IQ endpoint remains ordinary `adi,axi-ad9361-6.00.a`, that the
legacy packed-audio property is absent there, that both unmapped PL peripheral
nodes are disabled, and that the separate FRS IIO consumer/provider are
present. The board reports `v0.38-4-g95aad-dirty`, so
the pinned v0.38 kernel is a strong Linux-5.15 compatibility baseline, not
proof of the exact downstream source used for the installed image. The build
never modifies the staged vendor source or an SD card.
It does not rebuild U-Boot, `BOOT.bin`, the ramdisk, or write any storage
device. From the repository root:

```sh
bash fpga/plutosky_r2/linux/build_frs_kernel.sh
```

Toolchain selection defaults to `FRS_TOOLCHAIN=auto`: use the vendor
`arm-linux-gnueabihf-` GCC toolchain if present, otherwise use LLVM when clang,
the LLVM binutils, and U-Boot `mkimage` are available. On the current Arch host,
the portable path is:

```sh
FRS_TOOLCHAIN=llvm JOBS=8 bash fpga/plutosky_r2/linux/build_frs_kernel.sh
```

This invokes Linux 5.15 kbuild with `ARCH=arm LLVM=1` and target
`arm-linux-gnueabihf`, yielding a 32-bit ARM hard-float-targeted kernel build.
The target can be overridden with `FRS_LLVM_TARGET`; normally leave it at the
default. However, the stock kernel config was generated with GCC 7.3 and enables
GCC plugins for per-task stack-protector canaries. Clang cannot consume those
GCC plugins. Therefore `olddefconfig` reports config drift and the safe default
is to stop. The stock generic `CONFIG_STACKPROTECTOR_STRONG` remains available
under clang, but it is not equivalent to the stock per-task canary hardening.

For a stock-config-compatible build, use the Linaro GCC 7.3.1 ARM hard-float
toolchain named by the staged Buildroot configuration. Its archive checksum is
recorded in
`work/vendor_plutosky_r2/src/buildroot/toolchain/toolchain-external/toolchain-external-linaro-arm/toolchain-external-linaro-arm.hash`.
After extracting the verified archive under `work/cache/toolchains/`, select it
explicitly, for example:

```sh
FRS_TOOLCHAIN=gcc \
  CROSS_COMPILE="$PWD/work/cache/toolchains/gcc-linaro-7.3.1-2018.05-x86_64_arm-linux-gnueabihf/bin/arm-linux-gnueabihf-" \
  JOBS=8 bash fpga/plutosky_r2/linux/build_frs_kernel.sh
```

The config gate preserves the extracted stock config except for the explicitly
required FRS endpoint addition `CONFIG_FRS_AUDIO_IIO=y` and documented
toolchain metadata differences; it refuses unrelated drift. It also requires
the DMAengine-backed IIO buffer option and the existing raw-IQ driver to remain
enabled. When BTF is disabled, it disables Linux 5.15's unused `pahole`
capability probe during `olddefconfig`; this avoids host-version-dependent
`CONFIG_PAHOLE_*` metadata being added to the config. If BTF is enabled, normal
`pahole` detection is retained.

Only to compile an experimental, non-deployable image for functional testing,
explicitly opt in:

```sh
FRS_TOOLCHAIN=llvm FRS_ALLOW_LLVM_CONFIG_DRIFT=1 JOBS=8 \
  bash fpga/plutosky_r2/linux/build_frs_kernel.sh
```

That output carries `status: EXPERIMENTAL_CONFIG_DRIFT` in its manifest and is rejected by
the deployment-bundle validator. Review
`effective-kernel.config.diff` and resolve the hardening difference before
considering any production deployment. `mkimage` creates the legacy U-Boot
`uImage`, and `dumpimage` validates that it identifies as an ARM Linux kernel.
The script records the selected toolchain in `frs-linux-build-manifest.json`.

The staged PlutoSky Linux tree is incomplete, so the build no longer fills its
holes one file at a time. `ci/prepare_adi_linux_source.py` instead downloads the
complete ADI Linux archive at commit
`e14e351533f934047ba0473e836e561682ec67fe`, which is the exact Linux submodule
gitlink in official Pluto firmware commit
`0359a0b9a474567ab658619f3edf53ac65594f5a` (release v0.38). It verifies the
archive SHA-256 before extraction, rejects unsafe archive paths, checks the
kernel version is 5.15.0, refuses to overwrite a source destination, and records
the firmware and kernel commits and archive digest in
`upstream-source-provenance.json` and the build manifest. The roughly 193 MB
compressed archive and extracted source stay in ignored `work/`; no kernel
source is committed to this project. `FRS_LINUX_SOURCE_CACHE` selects the cache
directory (default `work/cache/`). A network, hash, source-version, or patch
failure aborts before configuration/build.

To force the vendor GCC path, use `FRS_TOOLCHAIN=gcc`; `CROSS_COMPILE` can point
to a non-default GCC prefix. To validate just patch/config extraction and the
DT overlay without a complete compiler toolchain:

```sh
FRS_DTB_ONLY=1 bash fpga/plutosky_r2/linux/build_frs_kernel.sh
```

`FRS_TOOLCHAIN` accepts only `auto`, `gcc`, or `llvm`. The LLVM path requires
`clang`, `ld.lld`, `llvm-ar`, `llvm-nm`, `llvm-objcopy`, `llvm-objdump`,
`llvm-readelf`, `llvm-strip`, `mkimage`, and `dumpimage` on `PATH`.

By default the SD-backup files are read from
`work/backups/plutosky_sd_2026-09-26/`; override only with
`FRS_BOOT_FILES=/path/to/read-only/backup` if needed. The script also verifies
that the staged Linux source is clean. Outputs stay under
`work/frs-linux-image-<UTC timestamp>/`; review and copy
individual artifacts manually only after validating them. The expected SD
boot filenames remain `uImage`, `devicetree.dtb`, and `uramdisk.image.gz` as
specified by the SD-backup `uEnv.txt`. This process only produces the first two;
it leaves the existing ramdisk and `BOOT.bin` unchanged.

The build script checks and applies
`0002-frs-audio-iio-endpoint.patch` only to its disposable kernel source copy,
then validates the merged DTB. `frs_audio_iio.c` and `frs-audio-iio.dtso`
document the driver and DT endpoint; `FRS_AUDIO_IIO.md` describes their DMA
ABI and remaining hardware checks. Never patch the staged vendor checkout in
place or alter an SD image as part of the kernel build.

## Development-card route gate

`ci/create_plutosky_dev_sd_bundle.py` is designed to accept only the
**LIVE-RX** routed profile (`FRS_TEST_MODE=0`) as the default SD boot image.
It requires the bitstream and canonical routed timing/DRC reports from one
extracted profile directory, a full `SOURCE_SHA`, matching SHA-256 entries
for the bitstream/reports/build metadata, positive setup and hold slack, and
the reviewed constraints file. Synthetic-IQ route artifacts are deliberately
rejected by this default-bundle path; they must not silently become the
radio's default image. This describes the validator's policy, not an available
or accepted build: the latest local uncommitted live-RX route reports WHS
`+0.029 ns`, below the required `+0.150 ns` margin, with unresolved
methodology findings. The local report/checkpoint are diagnostic only; no
accepted/deployable route artifact or bitstream exists. The development-card
bundle builder packages files only,
and the separate installer/manual hardware validation remain distinct steps.

The route workflow writes `FRS_TEST_MODE`, `SOURCE_SHA`, and input provenance
into `build-metadata.txt`. It also hashes `CONSTRAINTS_SHA256` for the exact
XDC copy passed into Vivado, keeps that copy as `constraints.xdc`, and includes
both in `SHA256SUMS`. Packaging rejects a missing or mismatched XDC digest,
including when a caller supplies different constraint bytes. Do not hand-edit
that metadata or recompute its hash to relabel a synthetic build as live.
Re-run the reviewed routed workflow from the exact GitHub commit and use its
`live-rx` artifact when preparing a card bundle. The Linux manifest must independently attest the stock raw-IQ
driver plus `CONFIG_FRS_AUDIO_IIO=y` and
`CONFIG_IIO_BUFFER_DMAENGINE=y`; the DTB must retain the raw-IQ endpoint and
contain the separate FRS-audio IIO/DMA endpoint.

## ABI note

The separate FRS IIO generic channel encoding is unsigned 64-bit storage. The
packed word contains signed audio subfields; userspace must decode it using
the FRS word protocol. `web_go` validates the count/reserved bits and decodes
those subfields. The scan element is a byte transport container, not a scalar
sensor measurement. The stock `cf-ad9361-lpc` continues to expose raw IQ in
its original channels and format.
