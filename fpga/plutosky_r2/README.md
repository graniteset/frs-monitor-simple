# PlutoSky 7020 CLG400 integration notes

## Selected base project

The board marking provided by the user includes `CLG400ABX`, identifying the
CLG400 package (but not, by itself, the complete speed-grade/device ordering
code). The older vendor 7020 project is now the best hardware basis: its
Vivado XPR and block design target `xc7z020clg400-2`. The inspected archive is
staged outside Git under `work/vendor/plutosky_7020_legacy/`.

Do **not** use the newer PlutoSky R2 project's constraints or bitstream for
this board. That project targets `xc7z020clg484-2`; its AD9363 pin map differs
materially from CLG400. The SD image boots and identifies as
`Analog Devices PlutoSDR Rev.C (Z7020/AD9363)`, but its firmware files do not
hash-match the checked vendor repository snapshot. The image is therefore
not yet proven to come from either source project.

The CLG400 project archive is a Vivado 2021.1 project, while this workstation
has Vivado 2026.1. A scratch-copy migration has now successfully upgraded its
20 project IP instances, validated the primary block design, generated the BD
targets, and synthesized the original board-level `system_top`. This confirms
that the current tool can build the staged copy; it does not prove that a
2026.1-generated image is board-compatible. The archive and SD card remain
untouched. Confirm the full FPGA ordering code from its package/device ID
before making or loading a board bitstream.

Vivado 2026.1 inspection confirmed the project part and top as
`xc7z020clg400-2` / `system_top`. The XPR references the original
`F:/FPGA_Code/MyCore_7010_V3/...` workspace for ADI/GHDL IP repositories.
ADI IP definitions were rebuilt into an isolated catalog from the staged
source tree, then registered only in a disposable project copy. The packaged
DMA initially missed its `sync_event` dependency; including that source in the
local package resolved the OOC synth failure. Keep the catalog and all
upgrades in a disposable build copy; do not repair the archived source
in-place.

The reproducible scratch-project driver is
`fpga/plutosky_r2/synth_vendor_copy.tcl`. It requires `FRS_VENDOR_XPR` to name
only a `work/.../frs_clg400_probe.xpr` copy and `FRS_ADI_IP_REPO` to point at
the staged ADI catalog. It generates targets and synthesizes `system_top`,
writing reports under that copy. The latest run produced 14,084 LUTs, 19,225
registers, 4 BRAM tiles, and 28 DSP48E1 slices. Synthesis timing reports
positive WNS of 0.464 ns (worst constrained clock group: `rx_clk`, 250 MHz).
These pre-placement numbers are an initial baseline only—not routed timing,
power, bitstream validation, or proof that the inherited ZC702-derived pin
constraints match the physical board. Several unused HDMI/IIC/GPIO/SPI
constraints in the generic ZC702 file still report unmatched ports, so the
constraints and package pin map must be reconciled before implementation.

## Reproducible first hardware-mapping check

From the repository root, run:

```sh
/opt/Xilinx/2026.1/Vivado/bin/vivado -mode batch -nolog -nojournal \
  -source fpga/plutosky_r2/ooc_synth.tcl
```

This synthesizes the existing `frs_receive_core` out-of-context for
`xc7z020clg400-2`, with a provisional 100 MHz core clock and the tested 6.4
MS/s valid-pacing contract. Generated reports/checkpoint go under ignored
`work/frs_plutosky_r2_ooc/`. This measures generic mapping against the target
part, but it is **not** the vendor project build, place-and-route, bitstream,
timing closure, or hardware validation. The OOC clock is an assumption pending
inspection of the generated CLG400 clock tree.

The script overrides all six coefficient/mapping-file parameters with
absolute workspace paths, so synthesis does not depend on the `.runs/synth_1`
working directory. Vivado documents `$readmemh` lookup as dependent on the
working/launch directory when an HDL filename is relative; see the
[memory initialization guidance](https://docs.amd.com/r/en-US/ug901-vivado-synthesis/Loading-Memory-Contents-With-File-I/O-Tasks).

## Observed vendor receive datapath

The CLG400 block design instantiates `axi_ad9361` and connects its 16-bit
`adc_data_i0/q0`, `adc_valid_i0/q0`, and `adc_enable_i0/q0` user ports to an
ADI asynchronous FIFO, packer, and `axi_ad9361_adc_dma` into PS DDR. It reports
FIFO overflow back to the radio core. Unlike a project variant previously
assumed, the inspected CLG400 block design has no `rx_fir_decimator` in this
path. Preserve the original RX-to-DMA path during initial DSP integration.

The current FRS core accepts signed 12-bit complex samples with `s_valid` /
`s_ready`; it scales the values to Q1.15 internally. Its DSP design/test
contract uses 6.4 MS/s accepted input samples and a 100 MHz processing clock.
The CLG400 ADI `ad_datafmt` stage accepts 12-bit converter codes and emits
16-bit words. Source tracing of the Pluto project, IP defaults, `ad_datafmt`,
and Linux `ad9361_conv` initialization resolves the configured format:
sign-extension is enabled, offset-binary conversion is disabled, and the
output is `{{4{raw[11]}}, raw[11:0]}`—12-bit two's-complement, sign-extended
to 16 bits. `fpga/frs_ad9361_rx_adapter.sv` extracts the low 12 bits with
`OFFSET_BINARY_INPUT=0`, requires matching I/Q valid and enable pairs, and
flags a valid sample if a non-backpressurable consumer is not ready. It adds
no buffer or clock-domain crossing. This confirms the source-level data
format, not a post-programming hardware capture. The Linux-selected sample
rate still needs hardware readback; `l_clk` frequency alone is not the IQ
sample cadence. The project metadata currently labels the AD9361 `l_clk` net
as 100 MHz, while the top-level XDC constrains external `rx_clk_in_p` to
4.000 ns (250 MHz). Treat that mismatch as unresolved vendor-project
configuration, not proof of the runtime I/Q rate.

## Board integration status

The portable `frs_receive_core` remains separately testable; the board wrapper
and the disposable PlutoSky block-design integration now exist in
`frs_ad9361_dma_bridge.sv` and `build_frs_dma_image.tcl`. The integration
preserves the original AD9363 raw-IQ DMA and adds an independent FRS-audio DMA,
CDC buffering, build-time live/synthetic selection, and sticky error status.
The Linux overlay/driver and Go consumers use separate `cf-ad9361-lpc` raw-IQ
and `frs-audio/data0` packed-audio endpoints.

The current RX-only DT overlay pins RX clock/data delay to 0/4 and sets
`adi,digital-interface-tune-skip-mode = <2>` (`SKIP_ALL`). This is an
unvalidated timing experiment, not a hardware default. Its XDC uses 3..5 LSB
as a provisional sensitivity interval around data-minus-clock=4. An Oct 2,
2026 local, uncommitted live-RX route reported WNS `+0.913 ns`, WHS
`+0.029 ns`, and TNS/THS `0` with zero failing endpoints. It still fails the
strict project gate because WHS is below the required `+0.150 ns` margin and
the methodology report has unresolved TIMING-54 and other findings. The local
reports/checkpoint are not bound to a clean commit/run-evidence manifest and
are diagnostic only, not accepted/deployable evidence. Do not apply the overlay
as a hardware default unless a provenance-bound route passes and board PRBS,
radio-register readback, and real-IQ checks validate the setting.

The remaining gate is a valid complete routed image. No accepted/deployable
route artifact or bitstream exists for the current candidate, and synthetic
and live DSP have not yet been tested through the custom FPGA/DMA/web path on
hardware. Do not load or package an older positive-slack checkpoint as a
substitute; it predates the current route inputs/constraints and is not the
accepted candidate. See
[`FPGA_BOARD_E2E_PLAN.md`](../../FPGA_BOARD_E2E_PLAN.md) for the dated evidence
and next gates.

The core's serialized output is 21 bits (`{channel[4:0], signed_audio[15:0]}`)
at `m_audio_valid` / `m_audio_ready`; the board bridge packs two tagged records
per 64-bit word for the dedicated FRS DMA. The raw-IQ path remains a separate
stock-compatible capture interface.

## Portable stream harness

`frs_plutosky_r2_stream.sv` (legacy module name) is a board-independent
simulation harness that wraps the IQ test source, a source mux, and
`frs_receive_core`. It accepts a *buffered/elastic* signed-12-bit radio
stream, normalizes both radio IQ and the Q1.15 test source to one Q1.15 mux
format, then converts back to the core's signed-12-bit input domain. This
harness is not the board wrapper and has no FIFO. Never connect its
`radio_ready` directly to AD9361: it is intended for a buffered test source.
Its quick Icarus self-check uses a stub core to isolate the wrapper contract;
the full DSP is exercised by the other RTL benches.

`add_frs_sources.tcl` adds the portable RTL and coefficients to a disposable
vendor CLG400 project. The board-level `build_frs_dma_image.tcl` then creates
the wrapper/BD connections and resolves coefficient paths. It does not modify
the staged vendor project in place. The actual vendor XPR, legacy CLG400
archive, and generated ADI IP catalog remain external, hash-checked CI inputs;
they are not redistributed in this repository. See `VIVADO_CI.md` for their
provisioning and provenance requirements.

## Automated Vivado OOC checks

`.github/workflows/vivado-ooc.yml` is deliberately **manual-only**. Start it
from **Actions → Vivado OOC synthesis → Run workflow**, selecting the reviewed
protected repository branch from the branch picker, then type the full commit
SHA shown for that revision into `confirm_sha`. The job rejects unprotected
branches and any SHA that does not exactly match the selected commit. It
uploads the Vivado log,
journal, any timing/utilization reports produced, and checkpoint as a 30-day
artifact, even when synthesis fails. A negative worst setup slack fails the
job after reports are summarized; the artifact upload still runs. This is
still an OOC estimate, not a placed-and-routed board timing result. The Tcl
also writes `power_estimate.rpt` with Vivado's vectorless switching
propagation. With no SAIF/activity trace and no placed board design, that
number is an initial comparison aid rather than validated power consumption.
The manual Vivado run on `main` (run `36434583480`, commit
`c8113509c0b699c9be663c66cd2436fd5f863315`) completed successfully with
Vivado 2026.1 and the CLG400 part. It reported positive OOC setup slack
(`+3.917 ns`), zero failing synchronous endpoints, 3,514 LUTs, 4,740
registers, 22 BRAM tiles, 43 DSP slices, and a vectorless total on-chip power
estimate of `0.212 W`. These are synthesis-only OOC figures: there is no
placement/routing, SAIF activity, vendor block-design integration, or board
measurement, so they do not establish timing closure or expected device
power. The report artifact is available from the GitHub Actions run.

The workflow requires a self-hosted GitHub Actions runner on a machine with
Vivado 2026.1, Zynq-7000 device support, and a working license. In the
repository's **Settings → Actions → Runners**, add a Linux x64 runner and give
it the custom label `vivado`; the workflow targets `[self-hosted, Linux, X64,
vivado]`. Configure a GitHub Actions environment named `vivado-ooc` with
required reviewer approval and deployment branch restrictions for the
reviewed branches you intend to permit. If Vivado is installed in a different
location, update `VIVADO_BIN` in the workflow. Run the agent as the Linux
account that can access the licensed Vivado installation.

Keep the desktop runner offline between intentional builds: do not install or
enable the runner as a persistent service. Dispatch the workflow from the
Actions page on a reviewed branch, approve the `vivado-ooc` environment if
prompted, then start the runner interactively from its setup directory with
`./run.sh`. The job will remain queued until the runner is online. After the
job completes (or is cancelled), stop it with Ctrl-C. Check that the runner is
offline in **Settings → Actions → Runners** before leaving the machine. Never
select an unreviewed branch; this job executes repository Tcl on the host.

For safety, this licensed desktop runner is deliberately **not** used for
`push` or `pull_request` events. A public repository can receive untrusted
code from forks, and self-hosted runners expose the host to code executed by a
job. The hosted open-source simulation/lint workflow remains automatic; Vivado
runs only after an intentional manual dispatch from reviewed repository code.

## SDR hardware-in-loop workflow

`.github/workflows/sdr-hil.yml` is a separate, manual-only HIL workflow. Its
preflight job runs the FPGA regression on a GitHub-hosted runner and uploads the
log, a SHA-256 manifest, and a portable DSP evidence archive (RTL,
coefficients, and fixed vectors). These are **not bootable** artifacts: the
workflow does not create a board bitstream or modify the SD card. An optional
`probe_board` dispatch input enables a read-only SSH inventory on the booted
board after preflight passes. It checks the direct USB route, SSH host key,
device-tree model, kernel, and IIO inventory, then captures 4096 complex RX
samples from the existing `cf-ad9361-lpc` path and checks the expected 16384
bytes. The raw capture stays in a temporary local file and is deleted after
the check; only its byte count and hash appear in the uploaded report. The
deploy/reboot job remains hard-disabled in YAML.

The hosted preflight also cross-builds and uploads a Linux ARMv7 Go server
candidate, runs its unit tests and `go vet`, and writes separate
`TEST_MODE=0` (live) and `TEST_MODE=1` (synthetic-IQ) manifests. These manifests
are explicitly non-deployable: the hosted job does not have the staged vendor
Vivado checkout, does not build either bitstream, and does not consume a routed
timing report tied to the exact commit/profile. A candidate Go executable is
not evidence that the target Linux ABI, service setup, or DMA ABI has been
validated. `SHA256SUMS` covers copied RTL/Go source, the server candidate,
profile manifests, and the top-level manifest.

For the inventory job, use the existing on-demand runner with the `vivado`
label. Its user needs a dedicated SSH private key at
`$HOME/.ssh/frs_sdr_ci` and a pinned board host key at
`$HOME/.ssh/frs_sdr_known_hosts`. The matching public key must be authorized
for `root` on the board. The host USB interface must be configured as
`192.168.2.10/24`, with a direct route to board `192.168.2.1`. The script
requires the route through `enp0s20f0u5` and uses passwordless SSH only. It
does not invoke a shell command that writes to the device. Configure the
`sdr-hardware` environment with required approval and reviewed branch
restrictions before dispatching with `probe_board=true`.

Treat this inventory probe as exclusive access to the receiver: it opens the
existing RX DMA/IIO buffer briefly. Before dispatch, stop the desktop monitor
and any other process using the PlutoSky IIO device, and ensure nobody else is
actively receiving from it. Do not start a Vivado/FPGA-manager operation or
other board workflow at the same time. The job makes no board changes, but a
concurrent IIO consumer could steal samples or make the bounded capture fail.
The runner must be manually started only for the approved run and stopped
afterward; it stays offline between runs.

### Temporary live-FRS RX profile

`ci/with_ad936x_frs_rx_profile.sh` is a host-side guard-railed wrapper for a
later live-radio/web test. Its default is read-only: it reads the current RX
LO, sample rate, RF bandwidth, gain-control mode, and RX hardware gain, then
prints the proposed FRS profile. Only the explicit `--apply` mode writes radio
attributes. It sets RX LO to 465.125 MHz, the RTL-validated 6.4 MS/s input
rate, and 5.6 MHz RF bandwidth (covering the full 462.55–467.725 MHz FRS
range); it leaves gain mode/gain untouched. It starts the command after `--`
with `FRS_IIO_URI` exported and restores/reads back the original LO, rate, and
bandwidth when that command exits or receives Ctrl-C/TERM. A restoration
failure is reported as a failing exit status.

The wrapper uses libiio's `iio_attr` command interface: `-c DEVICE CHANNEL
ATTR [VALUE]` for channel attrs such as `altvoltage0/frequency`,
`voltage0/sampling_frequency`, and `voltage0/rf_bandwidth`. The final `VALUE`
writes; omitting it reads. For the `voltage0` attributes it also passes
`-i/--input-channel`, because the AD936x context has both RX and TX channels
named `voltage0`; without that filter the CLI returns duplicate values and a
write could affect both directions. The connected board's live read-only
inventory and helper preflight confirmed these RX attributes. The helper
refuses to proceed if its initial reads fail or any requested write does not
read back exactly.

Example, after a reviewed and safe FRS image is already running (this command
does not load an FPGA image, enable TX, reboot, or touch the SD card):

```sh
ci/with_ad936x_frs_rx_profile.sh --uri usb: --apply -- \
  ./web_go/frs-web-armv7 -listen 0.0.0.0:8765 -source frs-iio \
  -iio-uri usb: -iio-device frs-audio -iio-elements data0
```

That command is only for decoded FRS audio on the custom image. To view the
independent raw-IQ FFT waterfall on a stock image, use `-source iq-iio` with
`-iq-device cf-ad9361-lpc -iq-elements voltage0,voltage1`. To show the raw-IQ
waterfall and custom FRS audio together, use `-source frs-dual-iio`, selecting
`frs-audio/data0` for audio and `cf-ad9361-lpc` for IQ. Never pass the raw-IQ
device to the packed-audio decoder. The FRS audio commands require the custom
image and driver to expose `frs-audio/data0`; verify that ABI before use. The
profile helper's tests use a mock `iio_attr` executable; they verify read-only
default behavior, exact temporary write/restore order, untouched gain
controls, and restoration on command failure. Run them with
`python3 -m unittest ci.test_ad936x_frs_rx_profile`.

Use these gates to turn this into actual HIL CI, in order:

1. **Inventory and recovery (read-only):** record exact board/revision and
   boot switches, identify which serial port is console and capture an
   ordinary boot log, inspect the mounted SD read-only, and document a known
   recovery path. Never write, reformat, or repartition that SD card in CI.
2. **Build/package (no device):** the latest local uncommitted live-RX route
   reports WNS `+0.913 ns`, WHS `+0.029 ns`, TNS/THS `0`, and zero failing
   endpoints. It is rejected by the strict timing/methodology gate because
   WHS is below the required `+0.150 ns` margin and TIMING-54/other
   methodology findings remain. This is not a provenance-bound accepted route
   artifact or deployable bitstream. No synthetic-profile route has passed the
   current gate. Resolve the timing findings at source, then route both
   profiles and record source commit, tool/version, board part, file sizes,
   and SHA-256 hashes. Do not package or load an older checkpoint as if it
   were the current candidate.
3. **Verify package and identity:** compare hashes on runner and target,
   verify target identity and firmware/version over a read-only channel, and
   confirm endpoint/transport plus tested rollback before any update.
4. **Explicitly approved deploy/reboot/fetch:** only a separate manual job,
   with protected `sdr-hardware` environment approval and an explicit run
   input, may transfer a package or request reboot. Keep it off push/PR and
   fork paths. FTP/TFTP/network boot is not assumed; first prove the chosen
   target-side fetch mechanism and recovery behavior independently.
5. **Linux and AD9363 intake:** the read-only board probe now confirms the
   running Linux identity and IIO PHY, and captures a bounded 4096-sample RX
   buffer. Extend this with signedness/packing checks and quantified loss or
   overrun after a board-specific bitstream is available. Preserve the vendor
   RX-to-DMA path; do not backpressure the radio.
6. **Synthetic-IQ DSP check:** select the FPGA test source only through a
   documented control path, capture tagged output, and compare it with the
   fixed expected vectors/tolerances used by `make fpga-test`. Confirm test
   source selection is restored to live RX. This hardware test is not yet in
   the workflow.

The board probe can be requested manually after the GitHub `sdr-hardware`
environment and runner are configured. The FRS test-source selector is
currently a build-time parameter, not a runtime control, and tested recovery
is still needed for FPGA synthetic-data HIL. Keep `hardware-cycle`
hard-disabled until those are established. Do not run board I/O on push/PR or
unreviewed public-fork code.

## Experimental FRS-to-DMA candidate

`build_frs_dma_image.tcl` creates a disposable CLG400 project variant with two
independent receive paths. The original AD9361 12-bit RX → ADC packer → raw-IQ
DMA remains intact on HP1; a tap of those samples feeds the async FIFO and the
22-channel FRS core, whose tagged audio records go to a new DMA on HP0 at
`0x7c440000`. This is necessary to preserve raw-IQ capture while also
providing decoded audio. It does not change the vendor project or SD image.
The audio DMA words hold two tagged `{channel[4:0], audio_q1_15[15:0]}` records,
with the record count in bits `[63:62]`. Linux exposes the separate
`frs-audio/data0` protocol endpoint; the stock `cf-ad9361-lpc` IIO device
continues to mean raw IQ. Do not use the superseded one-DMA
`graniteset,frs-packed-audio-v1` patch or route audio through the stock IQ
device.

Build from the repository root with `FRS_VENDOR_XPR` pointing to a disposable
`work/.../frs_clg400_probe.xpr`, `FRS_ADI_IP_REPO` pointing to the staged ADI
IP catalog, and `FRS_TEST_MODE=0` for live RX or `1` for synthetic IQ on the
FRS-processing branch. In either profile, the separate stock IQ DMA remains
connected to the physical AD9361 receive path. The synthetic profile is
deterministic 6.4 MS/s complex FM centered on FRS channel
4 (462.6375 MHz, i.e. -2.4875 MHz from the assumed 465.125 MHz LO), with a
1 kHz message, +/-1 kHz peak deviation, and 50 ms on / 500 ms off bursts. It is a
build-time choice, not a runtime switch; a separate volatile FPGA load is
needed to change between live and test images. The bridge test verifies the
channel-4 DMA tag, nonzero settled audio, quiet gap, burst recovery, and DMA
retry/overflow behavior. The 1024-entry Q1.15 sine ROM is generated with
`python3 fpga/generate_test_sine_lut.py`.

```sh
FRS_VENDOR_XPR="$PWD/work/.../frs_clg400_probe.xpr" \
FRS_ADI_IP_REPO="$PWD/work/.../library" FRS_TEST_MODE=0 \
/opt/Xilinx/2026.1/Vivado/bin/vivado -mode batch -nolog -nojournal \
  -source fpga/plutosky_r2/build_frs_dma_image.tcl
```

The synthetic and live candidates are separate build-time profiles, not a
runtime selector. The latest local uncommitted live-RX route reports WNS
`+0.913 ns`, WHS `+0.029 ns`, TNS/THS `0`, and zero failing endpoints. It is
rejected by the strict gate because hold margin is below `+0.150 ns` and
methodology findings remain. This local evidence is not a provenance-bound
accepted route artifact or a deployable bitstream, and a synthetic profile
has not passed the current gate. Earlier positive-slack reports/checkpoints
refer to superseded candidates and are not deployment evidence. Do not package
or load them. Even a future route-gate pass will use provisional AD9363 I/O
timing assumptions and still require board validation.
Neither synthetic nor real custom FPGA/DMA data has been tested through the
on-board web app.

The build now adds a `proc_sys_reset` synchronized to the AD9363 `l_clk` for
ADC-domain reset release, and drives the PS clock reset blocks' `dcm_locked`
inputs high because the PS-generated FCLK has no external MMCM lock signal.
The previous direct FCLK-domain reset connection to the ADC domain is gone.
Full RTL/Go tests pass, including DMA-word-to-Go-HTTP ingestion. On the board,
the stock AD9363 IIO endpoint has now returned a bounded 256-frame, 2,048-byte
capture with `le:S12/16>>0` channel formats, and the static ARMv7 Go dashboard
has run from volatile `/tmp` in synthetic mode with its HTTP/audio APIs
responding. Neither test used the custom FPGA image. USB networking and serial
are reachable again. A complete ADI Linux 5.15.0 baseline, pinned through the
official Pluto v0.38 release, builds the patched driver and overlay in a
disposable tree with the compatible ARM hard-float GCC and only the intentional
`CONFIG_FRS_AUDIO_IIO=y` config delta. The older LLVM experiment is not
deployable. Captured real IQ → simulated RTL → Go web API tests pass; the
custom FPGA/DMA/web chain has not been exercised on the board. The latest
local uncommitted live-RX route reports WNS `+0.913 ns`, WHS `+0.029 ns`, and
TNS/THS `0`, but fails the strict gate because it misses the `+0.150 ns` hold
margin and has unresolved methodology findings. No provenance-bound accepted
route artifact or deployable bitstream exists, and synthetic/real on-board DSP
web tests remain outstanding. `reimplement_frs_candidate.tcl` remains useful
for later place/route-only experiments on a disposable project.

Keep the runner interactive and offline between approved runs. Dispatch the
workflow from a reviewed branch; start the runner with `./run.sh` for the
approved run, then stop with Ctrl-C and verify it is offline. The
`hardware-cycle` job has `if: false`, so it cannot run even if a runner is
online; do not remove that guard until the transport and steps have been
reviewed and tested safely.

## Vivado license note

Vivado 2026.1 BASIC is installed and was detected as active by the successful
manual run. Future licensed builds should continue to use the protected,
on-demand self-hosted runner; the open-source CI remains safe for routine
pushes and pull requests.
