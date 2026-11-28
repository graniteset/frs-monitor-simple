# Pluto-derived Zynq-7020 CLG400 development SD card

This is a reversible development layout for the CLG400 variant of the
OpenSourceSDRLab Pluto-derived Zynq-7020 board. The board/firmware naming is
not the Vivado project selection: use the legacy CLG400 project identified in
[`README.md`](README.md), not the newer PlutoSky R2 project, which targets the
CLG484 package. The `plutosky_r2` directory name is retained for repository
history and does not mean this card uses the newer R2 project.
It deliberately reuses the board's known vendor BOOT.bin rather than replacing
the first-stage boot chain or writing QSPI. The current Pluto U-Boot source
configuration enables FIT images and Xilinx FPGA loading. The FRS FIT packages
the bitstream, matching Linux kernel and device tree, and the existing stock
initramfs; U-Boot therefore programs the PL before Linux probes the radio/IIO
devices. The exact FIT FPGA-load path still requires hardware confirmation.

## Safety and card layout

The bundle builder creates files only. The installer copies them into an
already mounted FAT partition and refuses to format, repartition, delete
unrelated files, or overwrite a different file unless asked to back up and
replace it. The expected root files are:

    BOOT.bin                 unchanged vendor boot image
    uImage                   unchanged stock kernel for recovery
    devicetree.dtb           unchanged stock device tree for recovery
    uramdisk.image.gz        unchanged stock initramfs for recovery
    uEnv.txt                 stock settings plus FRS autoboot and stock recovery command
    frs/frs.itb              FRS FPGA + kernel + FRS DTB + stock initramfs
    frs/uImage               FRS kernel in legacy U-Boot format
    frs/devicetree.dtb       FRS RX-only device tree
    frs/system_top.bit       routed FRS bitstream
    frs/system_top_uboot_safe.bit  FIT copy with a legacy-U-Boot-safe header
    frs/frs-web-armv7        static ARMv7 web server
    frs/development-manifest.json
    SHA256SUMS               checksums for every file in the bundle

The FIT uses `system_top_uboot_safe.bit`: it preserves the routed FPGA
configuration payload exactly, but replaces Vivado's long design-name metadata
with a short NUL-terminated label. The PlutoSky vendor U-Boot parser copies
that field into an 80-byte buffer without bounds checking; the current Vivado
header is 153 bytes and overflowed it during the first hardware boot attempt.
The original routed `.bit` is retained alongside the safe copy for comparison.
Do not substitute Bootgen's raw `.bin` directly into this FIT: this U-Boot FIT
path tries the `.bit` metadata parser even for raw payloads.

The default is FRS. This vendor U-Boot's `preboot` imports `uEnv.txt` before
the autoboot countdown when its mode is `sdboot`; the file sets `bootdelay=3`,
so expect a short serial interrupt window. Verify on the console because a
different saved U-Boot environment could change the sequence. To choose stock
recovery, interrupt autoboot and run:

    run stockboot

The imported SD `bootcmd` runs `frsfit`. If FIT loading fails, U-Boot returns
to the prompt instead of automatically booting Linux against a possibly
changed FPGA image. At the prompt, `run frsfit` retries FRS manually.

Important recovery detail: `run stockboot` loads the stock Linux kernel, DTB,
and initramfs; it does **not** reconfigure or restore the FPGA fabric. If the
FRS FIT already programmed the PL and you want the stock FPGA image too, fully
power-cycle the board first (or use a reset verified to assert Zynq power-on /
configuration reset). A PS-only or warm reset may not reconfigure the PL. The
unchanged `BOOT.bin` reloads the vendor PL during a full power-on sequence; then
interrupt FRS autoboot and run `run stockboot` from U-Boot. If FIT failed
before it programmed the PL, `run stockboot` at the current U-Boot prompt is
enough to select stock Linux. A fresh reset alone will still autoboot FRS by
default unless you interrupt it. The original SD card remains a separate
recovery path. No U-Boot environment is saved and no QSPI/flash is written by
these scripts.

For first hardware validation, keep the serial console attached at 115200
baud, record the U-Boot output around the automatic FRS attempt, and confirm
the FPGA-load message, Linux boot, and radio/IIO probe before trying the web executable.
This is an RX development image; it is not a hardware interlock against RF
transmission. Do not connect or key a transmitter as part of bring-up.

## Build the bundle

Inputs are explicit and remain outside Git unless separately published:

- stock BOOT.bin, uImage, device tree, ramdisk, and uEnv.txt from the read-only
  backup of the known working card;
- a PASS FRS Linux build directory from build_frs_kernel.sh;
- the routed live-RX .bit and the matching timing/DRC/methodology reports;
- a static ARMv7 web server executable.

Example from the repository root (adjust only artifact paths for the build):

    python3 ci/create_plutosky_dev_sd_bundle.py \
      --stock-files work/backups/plutosky_sd_2026-09-26 \
      --linux-build work/frs-linux-image-20260930T141412Z \
      --bit work/vivado-frs-route/<RUN_ID>-<SOURCE_SHA>/live-rx/system_top.bit \
      --timing work/vivado-frs-route/<RUN_ID>-<SOURCE_SHA>/live-rx/reports/frs_impl_timing.rpt \
      --drc work/vivado-frs-route/<RUN_ID>-<SOURCE_SHA>/live-rx/reports/frs_impl_drc.rpt \
      --constraints fpga/plutosky_r2/clg400_ad936x_provisional_io_timing.xdc \
      --server work/frs-web-armv7-20261001 \
      --output work/plutosky-dev-sd-bundle

The route paths above are the layout produced by `.github/workflows/vivado-frs-route.yml`
after extracting the `live-rx` profile from its artifact. Replace `<RUN_ID>` and
`<SOURCE_SHA>` with that workflow run's ID and full commit SHA; do not point at
synthetic-IQ outputs or renamed/older report files. The validator requires the
canonical `system_top.bit` plus the two canonical report names in that same
profile directory, and checks them against its `build-metadata.txt` and
`SHA256SUMS`.

The builder checks the Linux manifest (including the exact page-allocator
backport identity) and FRS DT property, runs the routed
timing/DRC/methodology gate again, verifies positive setup and hold slack,
extracts and checks the stock initramfs payload, creates a FIT with SHA-256 image hashes,
and records input and output hashes. It refuses to overwrite an existing
bundle. The generated manifest distinguishes successful offline checks from
hardware validation; creating the bundle does not prove the board can boot it.

## Install without formatting

Mount the card's existing FAT partition read-write. On this machine, identify
it first with lsblk and udevadm; the expected USB reader is removable model
SD_MMC_CRW, serial 28203008282014000, about 30 GiB. Never assume that /dev/sdX
is stable after reconnecting the reader.

    udisksctl mount --block-device /dev/sdX1

Use the path printed by udisksctl as the mount point. First preview:

    python3 ci/install_plutosky_dev_sd_bundle.py \
      --bundle work/plutosky-dev-sd-bundle \
      --mount-point /run/media/USER/LABEL \
      --expected-model SD_MMC_CRW \
      --expected-serial 28203008282014000 \
      --dry-run

The current candidate manifest is intentionally not marked deployment-ready
or hardware-validated. The default install command will refuse it, including
in dry-run mode. Only for an explicitly supervised bring-up, after confirming
serial recovery and accepting the unvalidated-image risk, add
`--allow-unvalidated-development`. Then the installer confirms the partition is FAT,
mounted read-write, and belongs to the expected removable device. It preserves
unrelated files already on the card. For later updates, differing bundle files
are refused by default; use --backup-and-overwrite to first save the old
versions under .frs-dev-card-backups on the card.

The installer also refuses bundles whose manifest does not say both
`deployment_ready: true` and `hardware_validation_performed: true`. During
deliberate supervised bring-up only, an operator may add
`--allow-unvalidated-development`; keep serial recovery attached and use the
separate development card. A dry run performs the same readiness check.

After copying, run:

    cd /run/media/USER/LABEL
    sha256sum -c SHA256SUMS

The checksum manifest covers the files installed by the bundle, not unrelated
pre-existing camera/media files. Unmount cleanly before removing the card:

    udisksctl unmount --block-device /dev/sdX1

## Reproducibility status and limitations

The build scripts and this procedure belong in the project source. The card
manifest records the Git commit, working-tree state, upstream ADI Linux commit,
build manifests, and hashes for all external inputs. However, a clean GitHub
checkout cannot yet recreate this specific card image by itself: the current
checkout has pending local changes, the exact stock BOOT.bin/initramfs are
external SD-backup inputs, and the archived routed bitstream lacks a source
commit attestation. The card manifest intentionally reports that limitation
instead of claiming a reproducible release.

To close that gap, publish the exact source changes, run the route and Linux
builds from that clean commit in the approved CI workflow, retain their
checksum-manifested artifacts, and document/pin the redistributable stock
boot inputs or a verified public source for them. A custom initramfs is also
not built here; the stock ramdisk is kept so this first development card changes
only the FPGA/kernel/DT interface.

No physical device is modified by the bundle builder. The installer writes
only after its exact card identity and mounted FAT target have been verified.
