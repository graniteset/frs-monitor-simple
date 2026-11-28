# FRS deployment bundle gate (offline only)

`ci/create_frs_deployment_bundle.py` assembles files for a later manual
review: `system.bit.bin`, `uImage`, `devicetree.dtb`, the ARMv7 Go server, and
the exact routed `constraints.xdc` used to qualify the FPGA artifact.
It is a packaging tool only: it never copies files to the board or any mounted
card, loads the FPGA, changes radio settings, or reboots the device. It refuses
to overwrite an existing output directory.

The route input must be the **LIVE-RX** (`FRS_TEST_MODE=0`) artifact directory
from a reviewed Vivado route run, containing `system_top.bit`,
`reports/frs_impl_timing.rpt`, `reports/frs_impl_drc.rpt`,
`constraints.xdc`, `build-metadata.txt`, and the route-generated `SHA256SUMS`.
The metadata's `CONSTRAINTS_SHA256` binds the exact XDC bytes used for routing;
packaging rejects a missing hash, changed route XDC, or different XDC supplied
to the development-card builder. The script verifies those hashes, the
Zynq-7020 CLG400 timing target, strictly positive setup and
hold slack, zero timing violations/unconstrained timing checks, and no
critical DRC/errors. The Linux builder emits
`frs-linux-build-manifest.json`; DTB-only output is explicitly rejected. The
kernel must be a valid ARM legacy `uImage` and match the Linux manifest hashes,
and the server must be a 32-bit little-endian ARM ELF.

When a timing-clean route and full kernel build exist, an example invocation is:

```sh
python3 ci/create_frs_deployment_bundle.py \
  --route-dir /path/to/extracted/live-rx-route-artifact \
  --uimage /path/to/frs-linux-image/uImage \
  --dtb /path/to/frs-linux-image/devicetree.dtb \
  --linux-manifest /path/to/frs-linux-image/frs-linux-build-manifest.json \
  --server /path/to/frs-web-armv7 \
  --output work/frs-deployment-bundle-reviewed-candidate
```

Bootgen is used to turn Vivado's `.bit` into a Zynq FPGA Manager `.bin`; the
builder verifies the swapped sync word `66 55 99 aa` and 8-byte length
alignment expected by the backed-up Linux `zynq-fpga` manager. The checked-in
SD backup names the bitstream `system.bit.bin`, but this does **not** prove
that the existing U-Boot boot script loads that file at startup. Linux
FPGA-manager loading and boot-time selection are distinct paths and require
their own reviewed deployment procedure.

## Current status

The Linux side has a clean GCC build from the pinned Linux 5.15.0 baseline:
Linaro GCC 7.3.1 matched the staged Buildroot SHA-256, the stock kernel config
has only the intentional `CONFIG_FRS_AUDIO_IIO=y` addition, the separate FRS
IIO driver is linked into `vmlinux`, and the merged RX-only DTB passed its
property checks. The resulting ARM/Linux `uImage` and `status: PASS` manifest
are a compatibility baseline, not proof that the source exactly matches the
board's downstream dirty firmware or that the endpoint works on hardware.

The latest local uncommitted live-RX route reports WNS `+0.913 ns`, WHS
`+0.029 ns`, TNS/THS `0`, and zero failing endpoints. It is rejected by the
strict gate because hold slack is below the required `+0.150 ns` project
margin and methodology findings remain. These local reports/checkpoints are
not bound to a clean commit/run-evidence manifest and are diagnostic only, not
an accepted/deployable route artifact or bitstream. A synthetic profile has
not passed the current strict gate. Earlier positive-slack reports and
Bootgen conversions belong to superseded candidates and are not deployable
evidence. Bundle creation is blocked until a reviewed route artifact passes
the current timing/DRC/methodology gate and carries matching source metadata
and hashes.

No custom FPGA image or kernel has been loaded onto the board, and no custom
FPGA/DMA/web test has passed on hardware. The stock raw-IQ path and ARMv7
software-synthetic dashboard have been smoke-tested; captured real IQ → RTL
simulation → Go web API passes off-board. USB networking and serial recovery
have been observed, but a tested full-image load/rollback sequence is still
required before deployment. Even after a valid bundle exists, it is not itself
an instruction to install or deploy; live load/reboot remains a separately
reviewed step.

Run the fail-closed gate tests with:

```sh
python3 -m unittest ci.test_frs_deployment_bundle -v
```
