# Zynq-7020 FRS bring-up and end-to-end validation plan

## Goal and safety boundaries

Deliver an FRS receiver demonstration on the PlutoSky-R2 / Zynq-7020 that
accepts AD936x IQ, executes the 22-channel FPGA DSP, and serves live and
per-channel audio through the web UI. Validate both the FPGA synthetic-IQ
source and the real RF input path. Keep the existing SD card and bootloader
untouched during this bring-up. Use volatile FPGA loading after Linux boot if
the running image supports it; do not change U-Boot, flash, SD partitions, or
reboot automatically. Never transmit RF during these tests.

The acceptance target is a reproducible, commit-pinned test—not merely a
successful bitstream build. A board image is not loaded until the exact
candidate has no unconstrained required paths, positive setup and hold slack,
and a known recovery path.

## Work stages and gates

### 0. Preserve a known-good baseline

- Keep the original SD-card image and file-level backup unchanged.
- Keep vendor source/project staging under ignored `work/`; tracked overlays
  and patches are the only editable source of truth.
- Record board identity, firmware/kernel versions, USB/IIO state, the Vivado
  part, source commit, profile, and generated artifact hashes.
- Gate: no test has written to SD, updated boot files, or changed the board's
  persistent radio settings.

### 1. Make host CI cover the meaningful software path

- On pushes and pull requests run HDL lint/synthesis checks, all Icarus
  self-checking benches, Go unit tests/vet, and the RTL-bytes-to-Go-HTTP E2E
  test.
- Keep Vivado jobs explicit/manual or on the approved Vivado runner; save the
  exact constraints, utilization, power, DRC, timing reports, and bitstream as
  artifacts.
- Keep hardware tests manually dispatched and fail closed if the board or
  artifact identity is ambiguous. A public PR must never trigger device
  programming or a board reboot.
- Gate: a clean checkout reproduces the full software E2E and the exact HDL
  source commit is tied to its Vivado report artifacts.

### 2. Close timing on the actual CLG400 design

- Use the verified `xc7z020clg400-2` vendor-derived design and the locked
  6.4-MS/s profile. Preserve all required clock relationships and the
  datasheet-derived AD9363 LVDS min/max windows; do not add false paths or
  relax limits to hide violations.
- The current `frs-rx-only.dtso` 0/4 RX delay with
  `adi,digital-interface-tune-skip-mode = <2>` (`SKIP_ALL`) remains an
  unvalidated timing experiment, not a hardware default. The XDC models the
  configured phase as a provisional 3..5 LSB sensitivity interval. An Oct 2,
  2026 local, uncommitted live-RX route reported WNS `+0.913 ns`, WHS
  `+0.029 ns`, and TNS/THS `0` with no failing endpoints. It still fails the
  project gate because WHS is below the required `+0.150 ns` margin and the
  methodology report has unresolved TIMING-54 and other findings. This is
  diagnostic local evidence, not a provenance-bound accepted route or a
  deployable bitstream. Do not promote or boot the timing experiment until a
  fresh strict route passes and board PRBS, register-readback, and real-IQ
  checks validate the phase.
- Investigate both external source-synchronous RX paths and internal vendor
  paths. Use legal IDELAY settings (0–31 taps), verified AD9363 register
  semantics, and Vivado hold-fix/physical optimization where appropriate.
- Run a complete routed implementation (not just OOC synthesis), with setup
  WNS/TNS, hold WHS/THS, unconstrained paths, DRC, utilization, and power
  reviewed. Repeat for synthetic and live-source configurations if they alter
  the implemented netlist.
- Gate: all required setup and hold paths have positive slack with practical
  margin, zero TNS/THS, no unreviewed unconstrained paths, no critical DRCs,
  and a reproducible report for the exact sources. If assumptions remain
  provisional, state the limitation rather than calling it signoff.

### 3. Freeze and validate the sample-format boundary

- AD936x input: two signed 12-bit I/Q values carried in 16-bit FPGA words;
  unpack/sign-extend/scale to Q1.15 exactly once in the RTL adapter. Test
  negative values, extrema, pair ordering, invalid/disabled samples, and
  overflow behavior against a Python/RTL golden vector.
- FPGA output: little-endian 64-bit word; `[63:62]=2`, `[61:42]=0`, and two
  21-bit `{channel[4:0], signed_pcm_q1_15[15:0]}` records in `[20:0]` and
  `[41:21]`. Check endianness, all channel tags, malformed headers, and
  byte-stream framing in Go tests.
- Do not interpret stock `cf-ad9361-lpc` IQ bytes as FRS audio. In FRS mode,
  use an explicitly named/configured FRS endpoint. Prefer a protocol-named
  `frs-audio` IIO scan element or a documented character-device ABI while
  leaving the stock raw-IQ IIO device truthful and intact.
- Gate: the ABI is documented, tested end-to-end, selected explicitly by the
  server, and Linux metadata does not claim the packed audio words are
  physical voltage/IQ measurements.

### 4. Establish a safe temporary loading and control path

- Check the running kernel for FPGA manager/bridge support and identify its
  exact image format and permissions. Check USB networking and serial access
  independently; keep serial as recovery if network drops.
- Build a deploy bundle containing only the validated bitstream, matching
  device-tree/overlay changes if required, the ARMv7 web executable, and a
  manifest with commit/profile/hash/report identities.
- Load the bitstream only after the user-approved/manual safety gate, after
  stopping DMA and quiescing the FPGA bridge. Do not reboot, write persistent
  storage, or change U-Boot as part of the first test.
- Gate: a volatile load can be performed and undone/recovered through a
  documented command path without touching the SD card.

### 5. On-board synthetic-IQ E2E test

- Select the deterministic in-FPGA FM/noise/gap source; verify it cannot reach
  the RF transmitter. The source should exercise the same receiver/DMA path as
  radio IQ, including burst gaps, adjacent-channel stress, backpressure, and
  recovery.
- Capture packed FRS words from the FPGA DMA endpoint on the ARM, run the Go
  server against that endpoint, and open it over the board network.
- Verify channel tags, burst start/end records, per-channel PCM, live mix,
  audio continuation through silence, and HTTP/WebSocket health. Save test
  logs and hashes; do not persist a long recording.
- Gate: a phone/desktop browser can reach the board's server and hear/inspect
  the generated channel audio, with capture and API checks passing.

### 6. On-board real-IQ E2E test

- Restore live AD936x input (no RF transmit); configure the validated RX-only
  profile and record the before/after LO, sample-rate, bandwidth, and gain.
- First verify real IQ enters the RTL adapter with correct signed sample
  interpretation and expected clock/sample counts. Then route it through the
  same 22-channel DSP, DMA protocol, Go server, and browser endpoints.
- With no known signal source, expect mostly noise/squelch—not a meaningful
  conversation. Validate live stream continuity, plausible noise-floor and
  per-channel levels, no adjacent-channel false audio at the selected
  threshold, and no DMA overflow. The web path can obtain the RF-spectrum
  waterfall independently from the stock `cf-ad9361-lpc` raw-IQ IIO endpoint;
  it must not treat the FRS audio DMA words as spectrum. When spectrum and FRS
  audio are displayed together, their vertical alignment remains approximate
  until a shared hardware sample timestamp/counter is available.
- Restore the original radio settings after the run and report any settings
  that could not be restored.
- Gate: board-origin IQ is shown to reach the web app through the real FPGA
  chain; errors, overruns, or unexpected active channels are logged and
  triaged.

### 7. Turn the successful manual sequence into hardware CI

- Run hardware CI only by explicit dispatch on the trusted self-hosted runner
  with a human-approved protected environment.
- Preflight checks board identity, link, runner labels, artifact hash, FPGA
  manager availability, and recovery console. Abort on any mismatch.
- Test synthetic mode first. Only after it passes, run real-IQ RX-only mode.
  Always restore radio settings and leave the board in a known bootable state.
- Upload timing/build/test logs and image manifests. Keep reboot, SD write,
  U-Boot replacement, and automatic programming disabled unless separately
  approved.
- Gate: a documented manual workflow can reproduce both tests and fail safely
  when prerequisites are absent.

## Current checkpoint

### Post-reset supervised board test (2026-10-02)

- The user reset the board and it booted the stock Pluto Linux/stock FPGA
  image: Linux `5.15.0 #15` ARMv7, model `Analog Devices PlutoSDR Rev.C
  (Z7020/AD9363)`. The development SD card was only read; no boot files,
  partitions, U-Boot environment, or FPGA configuration were written.
- Before receive testing, the stock `ad9361-phy` TX LO powerdown control was
  explicitly set to `1` and read back as `1`; the stock DDS/TX IIO buffer was
  disabled. The board's original RX profile was read as LO 2.4 GHz, 30.72
  MS/s, 18 MHz bandwidth, slow-attack AGC, 71 dB gain.
- A host-side bounded RX-only `iio_readdev` capture from stock
  `cf-ad9361-lpc` returned 4,096 complex samples (16,384 bytes, 12,115
  nonzero bytes), SHA-256
  `69933d7139a89751338e5d0ba4eff08131e922446a7ec3378885c568e0284d34`.
  This validates the short stock ADC→DMA→IIO transfer, not sustained stability
  or the custom RTL adapter.
- A fresh static ARMv7 Go binary was built and copied only to board `/tmp`.
  In synthetic mode, the dashboard returned HTTP 200, unauthenticated API
  access returned 403, and updates/history/live APIs returned valid data
  (800 waterfall frames, 100 history frames, and 20 audio chunks at the
  observed polls). The synthetic service was then stopped.
- With `ci/with_ad936x_frs_rx_profile.sh`, RX was temporarily set to LO
  465.125 MHz, 6.4 MS/s, and 5.6 MHz bandwidth (gain unchanged). The ARM Go
  server used the stock `cf-ad9361-lpc` through local `iio_readdev` in
  `iq-iio` mode. The dashboard returned HTTP 200 and `/api/updates` returned
  214 live waterfall rows, each decoding to the expected 4,096-bin payload;
  the raw-IQ-only source correctly returned no audio chunks. This verifies
  stock real-IQ→IIO→ARM FFT→HTTP for this run. It does **not** include the
  custom FRS DSP, FRS DMA, or audio endpoint.
- During that continuous board-side IIO/web run, the stock kernel panicked:
  NULL dereference at `0x34` in `try_to_wake_up+0x34`, called from
  `hrtimer_wakeup`; serial identified `Comm: frs-web-armv7` and ended with
  `Kernel panic - not syncing: Fatal exception in interrupt`. The profile
  helper could not restore RX LO/rate/bandwidth because the kernel was
  unreachable. At the time, RX settings and post-reset TX powerdown still
  needed verification. The user manually reset the board; recovery and the
  subsequent patched-kernel retest are recorded below.
- Independent review concluded this does not isolate the Go app as the cause:
  the custom FRS bitstream/driver was not active, and `Comm` names the task
  interrupted during timer-softirq handling. Earlier reports already recorded
  stock-kernel CMA page / allocator faults, including one during ordinary
  `scp`; the 4,096-sample host capture is too short to establish sustained
  stability. Do not repeat long raw-IQ/Go tests on the stock kernel. The
  follow-up isolate used the allocator-patched kernel with stock PL, beginning
  with synthetic web load and then short RX-DMA/IQ-waterfall tests while serial
  was monitored. No recovery reboot or card write was issued by the test
  process.

### Patched-kernel RAM-booted retest (2026-10-02)

- Following the manual reset, U-Boot was interrupted at its prompt. A FIT was
  assembled from the allocator-patched Linux `zImage`, the backed-up stock
  Pluto DTB, and the backed-up stock initramfs. It was downloaded to U-Boot
  RAM over DFU and booted as `config@1`; the FIT contains no FPGA subimage, so
  the stock PL remained loaded. No SD/QSPI files or persistent U-Boot
  environment were changed. FIT SHA-256:
  `a55d51fbab1e1e54aef8a019c98fb7581f5fd6533447530ab470206fabf4a065`.
- The kernel build manifest attests the page-allocator fix from upstream
  commit `462a8e08e0e6287e5ce13187257edbf24213ed03`, stock kernel config plus
  `CONFIG_FRS_AUDIO_IIO=y`, and source commit
  `e14e351533f934047ba0473e836e561682ec67fe`. Running kernel reports
  `Linux pluto 5.15.0 #1 SMP PREEMPT Fri Oct 2 14:34:32 UTC 2026 armv7l`.
  This is a volatile diagnostic boot, not a permanent kernel install.
- After this reset, TX powerdown read back `0`, so it was explicitly set to
  `1` before any RX test; the TX DDS buffer was disabled. This was rechecked
  after testing and remained `1`. The stock FPGA-manager state was `operating`
  and the board exposed the stock `cf-ad9361-lpc` raw-IQ endpoint, not the
  custom `frs-audio` endpoint.
- Three bounded host-side captures through stock `cf-ad9361-lpc` completed
  on this kernel: 4,096 complex samples / 16,384 bytes (SHA-256
  `bbbcf00e6eb60d8cd9a508861524064e1e969c7b353cfea31ea7940676795899`),
  65,536 / 262,144 bytes (SHA-256
  `f8d0b8ccd9f83a650e6db67f89c7e311bb323f9928233e546b9ef4632050ce57`), and
  262,144 / 1,048,576 bytes (SHA-256
  `0069b3aec0408798c585a54f4cf18e245d1b389801d80c1038a9e2acf14e529b`).
  They returned the requested byte counts without a kernel fault.
- The static ARMv7 Go app was copied only to RAM-backed `/tmp`. Synthetic mode
  returned dashboard HTTP 200, rejected a bad token with 403, and served 309
  waterfall frames plus 20 audio chunks at the observed API polls. The test
  app was stopped cleanly before real-IQ testing.
- The guarded host helper temporarily set RX to LO 465.125 MHz, 6.4 MS/s,
  5.6 MHz RF bandwidth, with AGC/gain unchanged. In `iq-iio` mode, on-board
  `iio_readdev` fed stock AD9363 IQ through the ARM FFT and HTTP API. Dashboard
  returned HTTP 200; the updates API produced 178 frames, each decoding to
  4,096 bytes, with measured row values spanning 7–126 (84 distinct values).
  The raw-IQ-only mode correctly returned zero audio chunks. This verifies
  real stock IQ → IIO → ARM FFT → waterfall API on the patched-kernel boot;
  it does not exercise the custom FPGA DSP, custom DMA/audio endpoint, or FRS
  audio playback.
- Ctrl-C stopped the server and the helper restored and verified the original
  RX LO 2.4 GHz, 30.72 MS/s, and 18 MHz bandwidth. Serial then showed TX
  powerdown `1`, TX buffer disabled, stock RX buffer disabled, no Go process,
  and zero Oops/panic/BUG/bad-page matches in `dmesg`; uptime was over ten
  minutes. This is a successful short stability retest, not proof of
  long-duration kernel stability.
- A later ~60-second Go/IQ soak on that build showed `iio_readdev` exiting
  with `SIGSEGV`, although the patched kernel itself remained up. To isolate
  the child tool, board-side `iio_readdev -u local: -b 65536 -s 0` was run
  directly to `/dev/null` for more than 75 seconds at the same temporary RX
  profile; it remained alive, TX stayed powered down, and no kernel fault was
  observed. This made the Go consumer's per-sample work a likely throughput
  pressure point, but did not by itself prove causality.
- The IQ ingestor's per-sample variable 64-bit modulo was replaced with a
  countdown that preserves the 4,096-sample first window and configured hop
  cadence. All Go tests pass. The x86 one-second 6.4-MS/s benchmark measured
  53.0 ms for the int16 ring path versus 100.3 ms for the complex128 reference
  (not an ARM performance claim). The rebuilt static ARMv7 binary SHA-256 is
  `8f58bcb5e7c731c3a6c22543c63c3c5cf96d4f8a753a9d501b177a9b9dbfd098`.
- With that build, the real-IQ web path stayed reachable through a supervised
  soak exceeding two minutes, past the duration of the prior child-process
  failure. Periodic authenticated API polls advanced by 389–398 sequence rows
  per 20 seconds (about 19.6–19.9 rows/s); each decoded FFT row remained 4,096
  bytes. TX was `1` and the kernel-fault count was zero at serial checks during
  the soak. This is positive evidence that the countdown change restores the
  intended ~20-Hz waterfall cadence under ARM load, but the unexplained later
  board reset means longer-term stability is not yet established.
- After the soak, the serial console showed a fresh autoboot of the existing
  SD-card default `/frs/frs.itb`, followed by the known `xiic_getreg32` panic
  (`Attempted to kill init`). No reboot command or SD write was issued by this
  test; what triggered the reset is unknown. The board is now in that panic
  state, so post-reset RX/TX readbacks and the helper's final restoration
  could not be verified. No RF transmit operation was requested or performed.
- The remaining board-level blocker is unchanged: no custom FRS bitstream has
  passed the project's strict routed timing/methodology gate, so it was not
  loaded. Consequently a true on-board FPGA→FRS-DMA→web/audio end-to-end test
  remains pending; current hardware validation covers the stock raw-IQ path
  and software synthetic path only.
- A synthetic demo had been left in RAM for inspection, but it is unavailable
  after the subsequent board reset/panic; it must be restarted after recovery.

### RTL/CDC and CI verification update (2026-10-02)

- A local `make fpga-test` run passed all targets, including both band DDC
  references, sparse-channel isolation, complete audio and 22-channel paths,
  DMA stalls/overrun, and the two full-chain burst tests. At the exact 6.4-MS/s
  cadence, the scripted 20-dB adjacent-channel case settled to maximum errors
  of 4/2/2 LSB on channels 4/5/11; the large printed peak error is confined to
  startup/transient samples and is excluded from the settled-window check.
  The ADI DMA BRAM collision regression also passed (294 simultaneous distinct
  address accesses, no same-address read/write collision).
- `python3 -m unittest discover -s ci -p 'test_*.py'` passed 136 tests, and
  `make test` passed 22 dashboard tests when run with host loopback permission.
  The first restricted-shell `make test` attempt could not bind its local test
  server; this was an environment permission issue, not a test failure.
- The diagnostic route with the broad `clk_fpga_0`/`rx_clk` asynchronous clock
  group removed reached routing but was correctly rejected. Routed setup slack
  was −4.266 ns and worst hold slack +0.007 ns (the project requires at least
  +0.150 ns). The main inter-clock setup paths are reset/status/enable logic
  crossing between the independent 39.063-MHz AD936x RX clock and 100-MHz PS
  FCLK0, not the RF sample arithmetic. The reverse-direction FIFO reset path
  reaches XPM FIFO state; the opposite direction reaches DSP clock enables.
- The prior broad clock-group constraint masked ADI/XPM Gray-pointer
  `set_max_delay -datapath_only` checks (including 10-ns and 39.063-ns bounds),
  which explains the TIMING-24 methodology finding. Do not restore that broad
  exception. The first source-level reset-isolation patch in
  `frs_async_fifo.sv` removed cross-domain `full`/`empty`/enable gating; its
  structural regression and portable FIFO bench pass, including staggered
  clock release (156 ns / 161 ns), ordered data, stalls, wrap, and recovery.
  A subsequent check against AMD UG953 found that XPM `rst` itself must be
  synchronous to `wr_clk`, so leaving a combinational AND of the two domain
  resets on `.rst` is still incorrect. That patch is not ready to route or
  deploy. Next, use an explicit write-clock-synchronous reset generator, prove
  both reset edges in a test, then rerun the fresh Vivado build/route with
  Gray-pointer delay/skew checks retained. See [AMD UG953 XPM_FIFO_ASYNC](https://docs.amd.com/r/en-US/ug953-vivado-7series-libraries/XPM_FIFO_ASYNC).
- The serial monitor was reattached after the user's reset notice but has
  received no boot text; the reset window may have been missed. The board's USB
  network interface is absent. No new boot or image programming has been
  attempted; a reset needs to be observed live at U-Boot before RAM recovery
  can safely continue. The SD card remains untouched.

- After the October 1 reboot, the host's persistent networkd rule brought up
  the USB RNDIS link automatically at `192.168.2.10`; the board answers HTTP at
  `192.168.2.1`, and SSH port 22 is open. A root login on `/dev/ttyUSB1` is
  working. The console identifies `Analog Devices PlutoSDR Rev.C
  (Z7020/AD9363)`, Linux `5.15.0` ARMv7, firmware `v0.38-4-g95aad-dirty`.
- A fresh, bounded stock-IIO RX capture returned exactly 256 scan frames / 2,048
  bytes. `iio_info` reports the four `cf-ad9361-lpc` channels as
  `le:S12/16>>0`, at 30.72 MS/s. The captured samples were nonzero, varying
  signed values. This verifies live AD9363-to-stock-IIO intake and its raw
  format, not the custom FPGA adapter or FRS audio protocol.
- A freshly rebuilt static ARMv7 Go server was copied only to the board's
  volatile `/tmp` and launched in synthetic-source mode on port 8765. From the
  host, the dashboard returned HTTP 200, a wrong token returned 403, and the
  updates/history/live-audio APIs returned generated data; the live stream
  advertised 500-byte 20 ms chunks and transferred continuously. This proves
  the ARM binary, embedded UI, and HTTP plumbing run on the board, not the
  FPGA/IIO-to-web integration. The earlier test process ended; a fresh copy
  was launched again after the October 1 reboot and was listening on port
  8765 at the time of that check. It is volatile and no SD/boot files were
  changed.
- USB IIO preflight returned RX LO 2.4 GHz, sample rate 30.72 MS/s, bandwidth
  18 MHz, slow-attack AGC, and 71 dB gain. The guarded RX-profile test then
  temporarily selected LO 465.125 MHz, 6.4 MS/s, and 5.6 MHz bandwidth. The
  AD9363 accepted exact readback; `rx_path_rates` reported BBPLL 819.2 MHz,
  ADC 51.2 MHz, R2 25.6 MHz, R1 12.8 MHz, RF 6.4 MHz, and RX samples 6.4 MHz.
  A 256-scan stock-IIO capture returned 2,048 bytes of nonzero signed IQ. The
  helper restored all three original RX settings and verified their
  readbacks. This confirms radio configuration and live stock-IIO intake at
  the intended sample rate, not the custom FPGA adapter or FRS audio ABI.
- An 8,192-scan / 65,536-byte capture at that temporary 6.4-MS/s profile was
  replayed through Icarus using the real AD9363 signed-12-bit samples, the RTL
  RX adapter, and the complete dual-band 22-channel receiver core. All 22
  channel tags appeared exactly 16 times, producing 176 valid FRS DMA words;
  no adapter mismatch/drop or DSP overrun/invalid-channel flags fired. Those
  words were then ingested by the Go web server. Its dashboard and live API
  returned HTTP 200, and the channel-audio stream returned HTTP 200 with
  silence, as expected for the captured noise-only input at a closed software
  squelch. This is a real-radio-capture → simulated RTL DSP → FRS ABI → Go HTTP
  integration check; it is **not** an on-board FPGA/DMA run.
- The running kernel is Linux 5.15 ARMv7 and exposes `/dev/fpga0` plus
  `/sys/class/fpga_manager/fpga0`; `CONFIG_FPGA_BRIDGE` is disabled. The
  volatile loading/recovery procedure therefore still needs verification,
  especially how the full design is quiesced without the FPGA-bridge class.
- Board-independent RTL regression passes through the 22-channel chain,
  synthetic burst/adjacent-channel tests, 6.4-MS/s cadence, and overrun tests.
- The exact RTL-to-Go-HTTP test passes: 2,706 DMA words / 21,648 bytes;
  channel-4 record duration 19.680 ms; updates/live/channel-stream endpoints
  all returned the expected activity/audio.
- Go tests, `go vet`, HIL-manifest tests, and whitespace checks pass.
- The latest local live-RX reports are from an uncommitted Oct 2, 2026 Vivado
  2026.1 run. They show WNS `+0.913 ns`, WHS `+0.029 ns`, TNS/THS `0`, and
  zero failing endpoints. The strict gate still rejects the candidate because
  the project's required hold margin is `+0.150 ns` and the methodology report
  has unresolved findings. These reports/checkpoints are not bound to a
  committed-source route manifest, so they are diagnostic evidence only; no
  accepted/deployable route artifact or bitstream exists. No synthetic profile
  has passed the current gate. The custom FPGA/DMA/web path has not been tested
  on-board.
- A valid `frs-audio` Linux-side endpoint has been built in a disposable kernel
  tree, but the running board still exposes only stock `cf-ad9361-lpc` raw IQ.
  Go's audio source must use `frs-audio/data0`; raw IQ stays on the distinct
  stock endpoint and must never be decoded as packed FRS audio.
- The driver/DT patch for that endpoint has been compiled and its DTS built in
  a disposable kernel tree, but the running board still reports only the
  stock `cf-ad9361-lpc` raw-IQ scan. Go defaults to the FRS endpoint, and the
  explicitly selected raw-IQ fallback must not be used with the FRS decoder.

## Historical execution evidence (2026-09-30; later route results supersede these)

The following records are retained for history. Their positive-slack local
route/checkpoint claims were superseded by the latest route, which fails the
strict gate as documented in the 2026-10-02 section below. They are not
accepted bitstreams or deployment evidence.

- Full local RTL regression and the RTL-bytes-to-Go-HTTP integration test pass.
- Go race tests, vet, ARMv7 static cross-build, HIL manifest tests, and the
  radio-profile mock tests pass after the IIO attribute correction.
- At that earlier point, the then-current full-TX synthetic-IQ and live-radio builds passed routed
  timing/DRC gates. Synthetic: WNS `+0.257 ns`, WHS `+0.042 ns`; live: WNS
  `+0.904 ns`, WHS `+0.027 ns`; zero failing endpoints and DRC errors. The
  live profile required a 150 ps temporary hold-repair target to remove all
  26 negative-slack `rx_clk` endpoints, then passed after restoring the
  original timing constraint. Distinct bitstreams were generated from the
  gated checkpoints.
- GitHub PR [#3](https://github.com/graniteset/frs-monitor-simple/pull/3) ran
  the Vivado route on commit `3e62d933d0b8e5765f4d4b13d6bb7249290029d1` using
  the registered desktop runner. Hosted unit and RTL checks passed, but the
  fail-closed route gate rejected both profiles: synthetic WHS `-0.102 ns`,
  THS `-1.388 ns` (50 endpoints); live WHS `-0.051 ns`, THS `-0.281 ns` (14
  endpoints). The old commit only enabled `ExploreWithAggressiveHoldFix`; it
  did not apply the added 150 ps post-route hold target now present in the
  local worktree. The exact failed-run reports are available as the
  [Actions artifact](https://github.com/graniteset/frs-monitor-simple/actions/runs/36653934238).
  The updated local Tcl subsequently produced a separate positive-slack live
  checkpoint and fresh bitstream, but that fix has not yet been run on GitHub.
- At the time of this 2026-09-30 observation, GitHub's `vivado-ooc`
  environment had an unrestricted branch policy and the full-route workflow
  was not synchronized with the PR branch. See the 2026-10-02 status below for
  the updated protected-ref and exact-SHA checks.
- ADI RTL/driver source review confirms the intended live-IQ input format:
  low 12 bits are two's-complement; Linux enables sign extension and leaves
  offset-binary conversion disabled. The adapter's `OFFSET_BINARY_INPUT=0`
  and Q1.15 left shift match that source configuration, pending hardware
  capture after a custom image is loaded.
- The board's root filesystem and FPGA remain stock Pluto firmware. No custom
  FPGA image has been loaded. Real samples have been read from the stock IIO
  endpoint, and the on-board web server has been exercised with synthetic
  software data, but neither has traversed the custom FPGA path into the web
  app. USB RNDIS and the debug serial console are available after the October 1
  reboot.
- Real AD9363 IQ captured from the stock board was replayed through the RTL
  receive core in simulation; all 22 tagged outputs were checked, then the
  generated FRS DMA words were ingested by the Go HTTP app and its dashboard,
  live API, and channel audio endpoints returned successfully. This is a
  captured-radio → simulated FPGA → web test, not yet a custom-FPGA/on-board
  test. The noise-only sample correctly remained silent behind software
  squelch.
- RNDIS still provides the board IP path. The earlier `rndis_host`
  initialization timeout was transient; no persistent host or board network
  configuration was changed to restore connectivity.
- The correct compatibility baseline is now pinned to official ADI Pluto
  firmware v0.38 commit `0359a0b9a474567ab658619f3edf53ac65594f5a` and its
  complete Linux submodule commit `e14e351533f934047ba0473e836e561682ec67fe`.
  The board's `v0.38-4-g95aad-dirty` version is a downstream dirty build, so
  this is a strong kernel-5.15 baseline, not proof of exact installed-source
  identity. The old missing-file supplementation has been replaced in the
  build script by commit-pinned, SHA-256-verified source retrieval.
- Against the complete ADI tree, the FRS driver patch applied cleanly and
  compiled/linked; the generated overlay merged into the backed-up DTB and
  passed its node/property assertions. An experimental LLVM 22 build produced
  a valid ARM/Linux 5.15.0 `uImage` (load/entry 0x8000), but the config drops
  GCC plugin/per-task canary hardening and the log has repeated LLVM broken-pipe
  diagnostics. That LLVM artifact remains explicitly non-deployable.
- A matching Linaro GCC 7.3.1 cross-compiler archive was fetched and validated
  against the SHA-256 recorded by the staged Buildroot package. The clean build
  from ADI Linux commit `e14e351533f934047ba0473e836e561682ec67fe` now succeeds
  with the exact stock kernel config (no hardening drift), and emits a valid
  ARM Linux 5.15.0 `uImage`, merged RX-only DTB, and `status: PASS` manifest.
  The linked `vmlinux` contains `frs-audio`, `frs_record_pair`, and the FRS DT
  property string; `frs_scan_masks` is present in the built-in AXI ADC object.
- An audit caught and corrected a false-positive in an earlier build result:
  one `uImage` had been linked before the FRS patch was actually present in its
  driver object. The build now patches the explicit extracted-source path and
  checks the FRS markers in linked `vmlinux` before it can emit a PASS manifest.
  The clean final GCC build passed that stronger gate. None of these files were
  copied to the board or SD card.
- An earlier negative-slack report was from the pre-repair DCP (WHS `-0.031 ns`,
  THS `-0.404 ns`, 26 endpoints); it is not the final candidate. The separate
  post-hold-fix checkpoint `frs_impl_hold_fixed_150ps.dcp` has a single,
  internally consistent final timing report: WNS `+0.904 ns`, WHS `+0.027 ns`,
  TNS/THS `0`, zero failing endpoints, and “All user specified timing
  constraints are met.” The strict route/DRC parser passes against that exact
  report and the checked-in XDC. Its 27 ps hold margin is positive but small.
- At that earlier point, Vivado reopened that routed checkpoint read-only, independently
  reported the worst hold path as `+0.027 ns`, and ran bitgen from that same
  checkpoint. The fresh bitstream passed bitgen DRC with zero errors and is
  hashed in the local `work/` output. It has not been loaded. The earlier failed
  report and the repaired checkpoint are separate generations; the old report
  should not be used to judge the repaired checkpoint.
- This route output is still local and lacks a clean-commit route artifact
  package/checksum manifest from the protected Actions workflow. It is
  technical evidence, not yet a release/deployment artifact.

## Reboot and hardware check (2026-10-01)

- Both USB functions enumerated after the reboot: the FTDI debug adapter and
  the RNDIS/data gadget. `systemd-networkd` applied the existing MAC/driver
  matched host rule without manual `ip link` commands. HTTP returned 200 and
  TCP port 22 was reachable. The serial console accepted the known root login.
  A dedicated temporary SSH key was installed only in the board's RAM-backed
  root filesystem; it will disappear on reboot and did not touch the SD card.
- The running FPGA manager reports `operating`; the visible IIO devices are
  `ad9361-phy`, `xadc`, `cf-ad9361-dds-core-lpc`, and `cf-ad9361-lpc`. The board
  is still booted into the stock IQ image and has no `frs-audio` endpoint.
- A bounded stock capture returned 256 scan frames / 2,048 bytes, with 1,015
  of 1,024 signed values nonzero. A guarded temporary FRS RX profile at
  465.125 MHz, 6.4 MS/s, and 5.6 MHz bandwidth returned another 256 frames /
  2,048 bytes, with 1,010 values nonzero. The helper verified restoration of
  the original 2.4 GHz LO, 30.72 MS/s rate, and 18 MHz bandwidth. Both TX and
  RX IIO buffers were disabled; the stock TX LO powerdown attribute read `0`.
- The stock kernel has Zynq FPGA manager support but no FPGA bridge or kexec
  support. This leaves volatile full-image reconfiguration and a temporary
  Linux image boot as separate integration tasks; the current stock IQ driver
  cannot consume the FRS packed-audio DMA format. No custom FPGA image or
  kernel was loaded, and no SD-card contents were changed.
- The current ARMv7 Go server was cross-built, copied to board `/tmp`, and
  started in software-synthetic mode. Its dashboard returned HTTP 200, an
  untokened request returned 403, history returned waterfall frames, and the
  live PCM endpoint delivered 47,500 bytes during a bounded two-second fetch
  (about 25 kB/s at 12.5 kHz mono s16). This verifies board CPU/web behavior,
  not the custom FPGA stream. The test server is volatile and currently uses
  port 8765 during the initial post-reboot check. The later cable movement
  rebooted/re-enumerated the Pluto and cleared that RAM-only process.
- The host kernel logged at least 20 resets of USB port `1-5` since this reboot,
  repeatedly saying `disabled by hub (EMI?), re-enabling...`. One reset
  coincided with an SSH timeout; ping, SSH, and both web servers recovered
  after re-enumeration. Board uptime and the test server process continued,
  so the original resets affected the USB link without rebooting the board.
  The exact physical cause (cable, port, power, or signal integrity) was not
  yet isolated at that point. Board Ethernet reports `NO-CARRIER`.
- The prior board-kernel ring buffer contained one `set_page_dirty` paging
  `Oops` from process `sh` (PID 1362), after USB gadget/mass-storage setup.
  The board remained reachable and the Go server continued running. The log
  has no usable event timestamp, so its trigger and any relationship to the
  USB resets are unknown; it is a separate stability concern before an
  automated FPGA programming/reboot workflow.
- After the cable/port swap, the Pluto RNDIS interface moved from host USB
  port 5 to port 2 and received `192.168.2.10` automatically from the same
  networkd rule. It had a single RNDIS disconnect at 00:54:04, then recovered;
  the stock board HTTP server continued to return 200. A later timestamped
  30-second ping passed 30/30 with 0.26 ms average latency and no USB events
  during that window. An earlier ping showed 25/30, but its window did not
  overlap any logged USB disconnect, so that loss is unexplained. The FTDI
  adapter moved to host port 7 and has stayed enumerated since 00:51:18 in the
  checked logs. The physical move briefly disconnected both devices; the Pluto
  returned at its serial login prompt with a new RAM-generated SSH host key.
  That reboot cleared the temporary SSH key and `/tmp` Go server, so the
  synthetic dashboard is no longer running.
- With the fan unplugged, four Zynq XADC readings over about 30 seconds were
  41.8–43.2 °C; the AD9363 sensor read 28.1 °C. The user reported the hardware
  felt painfully hot and reconnected the fan. These brief die readings do
  not measure case or heatsink temperature and do not establish safe fanless
  operation. A grep of the current post-reboot kernel ring buffer found no
  paging Oops.
- After the 01:09 USB re-enumeration/reboot, a repeat stock-IIO capture failed:
  libiio reported `READ LINE: -32` / `Broken pipe (32)` as USB RNDIS disconnected
  at 01:15:04. The serial log immediately before the board rebooted showed
  `BUG: Bad page state` for a page marked `CMA`, while draining per-CPU pages
  (`drain_pages_zone` / `drain_local_pages_wq`). This happened with the stock
  Pluto FPGA image and stock kernel; the FRS image/kernel were not loaded, so
  it does not implicate the FRS datapath. Correlation does not establish
  whether the trigger was DMA, kernel memory corruption, USB, power, or another
  hardware issue. The post-reboot stock config has CMA enabled with about
  259,700 KiB free of 262,144 KiB, so the evidence does not point to CMA
  exhaustion. The current boot has been up about eight minutes; its serial
  `dmesg` tail contains no new fault, and the Pluto plus FTDI devices are
  enumerated on host USB ports 2 and 7. Do not repeat IQ/DMA capture until the
  memory-fault path is better understood.
- CI's board inventory now skips DMA by default. A separate `capture_rx`
  workflow input / `SDR_HIL_CAPTURE_IQ=1` opt-in is required for the bounded
  stock capture, and should only be used with a person watching serial.
- After about 13 minutes of clean idle, a non-DMA attempt to copy the ARMv7 Go
  server into RAM-backed `/tmp` triggered another stock-kernel Oops, this time
  in process `scp` at `free_pcppages_bulk+0x140` (`free_unref_page` →
  `pipe_read`). This rules out the custom FRS DMA as a necessary trigger. The
  host-side transfer was cancelled; no FRS server was started and no FPGA or
  SD-card operation occurred. The board-side `scp` process remained in
  uninterruptible `D` state at `pipe_release`, but the board stayed up and
  answered 3/3 pings plus HTTP 200. This points to broader stock-kernel/page
  allocator instability (or underlying RAM/platform instability), not a
  specific receiver-chain failure. Do not attempt further file copies or
  board-side app/DMA tests until the stock image/kernel stability is addressed.

## RAM-booted kernel test (2026-10-01)

- Used U-Boot DFU alternate `firmware.dfu` (`ram 0x02080000 0xE00000`) to
  transfer a FIT into RAM. No SD or QSPI writes were made. The FIT contained
  the source-built ARM zImage, the backed-up stock DTB, and the backed-up stock
  ramdisk; it contained no FPGA image, so the stock PL remained loaded.
- The live U-Boot environment reported `fit_config=config@1`, while the saved
  SD `uEnv.txt` says `config@0`. The first temporary FIT used `config@0`, so
  the scripted boot selected missing `config@1` and returned to the U-Boot
  prompt. A volatile `setenv fit_config config@0` followed by
  `bootm 0x02080000#config@0` booted it successfully. `saveenv` was not run.
  The local FIT builder now emits `config@1` to match the observed live
  environment.
- The running kernel identifies as source-built Linux 5.15.0 (`#1 SMP PREEMPT`,
  built 2026-09-30) from the staged ADI Pluto v0.38 baseline, with the FRS IIO
  support patch compiled in. It used the stock DTB/rootfs and was not built
  with `DEBUG_VM`, `DEBUG_PAGEALLOC`, `PAGE_POISONING`, or `DEBUG_LIST`.
- It booted through AD9363, IIO, and stock FPGA-manager initialization. Over
  about 18 minutes it showed no `Oops`, bad-page, general-protection, or
  corruption report. Ping (3/3), stock HTTP (200), and SSH worked. RAM-only
  SSH-to-`/tmp` transfers of 64 KiB, 1 MiB, 8 MiB, and the 6.8 MiB ARMv7
  server binary all completed; a 32 MiB IQ stream was also received.
- A local IIO capture returned 4,096 four-lane scans (32,768 bytes). Over
  RNDIS/libiio, 4,096, 262,144, 1,048,576 (four runs), and 4,194,304 scans
  returned the exact expected 32 KiB, 2 MiB, 8 MiB, and 32 MiB byte counts.
  No kernel fault appeared after these tests. These are successful bounded
  observations, not proof that the intermittent stock-kernel fault is fixed.
- The Go ARMv7 dashboard was started in synthetic-only mode from `/tmp` on
  port 8765. Authenticated root and update requests returned 200; a request
  without a token returned 403. The update API produced 800 waterfall frames
  and the live API produced 20 audio chunks of 500 bytes each. This synthetic
  source has no conversation records, and it is not an FPGA/DMA emulator. The
  stock FPGA's raw IQ was deliberately not passed to the FRS decoder.
- The currently running kernel and dashboard are volatile. Reset returns to
  the original SD boot. The temporary SSH key and test file were removed from
  the RAM root filesystem; the dashboard is left running for inspection.

## Current execution evidence (2026-10-02)

- The latest local live-RX route was run with licensed Vivado 2026.1 on the
  uncommitted worktree. The source-route report records WNS `+0.913 ns`, WHS
  `+0.029 ns`, TNS/THS `0`, and zero failing endpoints. A separate
  diagnostic-only hold-margin probe targeting all five low-margin clocks
  improved WHS only to `+0.047 ns`; it produced no deployable bitstream and
  still misses the project `+0.150 ns` guardband. Its limiting path is the ADI
  TX_FRAME ODDR through OBUFDS, not an internal DSP path. The provisional XDC
  computes a `0.350 ns` output-min delay from TX delay 9 versus FB-clock delay
  7, an approximate `0.300 ns` per register step, and an unmeasured
  `-0.250 ns` board-skew allowance. The staged DTB matches the 7/9 settings,
  but live radio register readback and PCB skew are not verified; therefore
  `+0.047 ns` is conditional on that model, not a measured board result.
  Ordinary pipelining cannot repair this ODDR-to-output hold path. The source
  route has no critical DRC/error findings, but the latest methodology report
  still has TIMING-54 (7 critical findings), CKBF-1 (2), LUTAR-1 (1), TIMING-9
  (1), TIMING-10 (1), TIMING-18 (2), and TIMING-24 (2). In particular,
  TIMING-24 says the broad `rx_clk`/`clk_fpga_0` asynchronous group overrides
  two ADI `set_max_delay -datapath_only` exceptions. Exception-coverage and CDC
  reports are saved under `work/frs_hold_margin_probe_1ns_20261002/`, but the
  affected protocols/endpoints are not yet mapped well enough to replace that
  group safely. Do not blanket-false-path CDCs or relax the margin gate. These
  local reports/checkpoints are diagnostics, not yet bound to a clean
  commit/run-evidence manifest; no accepted/deployable route artifact or
  bitstream exists.
- The source contains an RX-only overlay pinning RX clock/data delay to 0/4
  and setting `adi,digital-interface-tune-skip-mode = <2>` (`SKIP_ALL`); its
  XDC models data-minus-clock as a provisional 3..5 LSB sensitivity interval.
  The local route is evidence about implementation timing under that
  unvalidated experiment only; PRBS, radio-register readback, and real-IQ tests
  are still required before adopting it as a hardware default. No synthetic
  profile has passed the current strict route gate. Do not program/package a
  candidate until setup, hold, methodology, CDC, and I/O constraints pass for
  the exact source and XDC.
- The custom FPGA/DMA/web chain has not been tested on the board with either
  synthetic or real IQ. Hardware checks so far establish stock raw-IQ intake,
  ARM web-server plumbing in software-synthetic mode, and captured-radio → RTL
  simulation → Go HTTP integration separately; they do not constitute an
  on-board DSP/web E2E pass.
- The allocator-race backport is an exact source-level match to upstream Linux
  commit `462a8e08e0e6287e5ce13187257edbf24213ed03`. A reproducible ARMv7 Linux
  5.15.0 build completed under `work/frs-linux-image-20261002T072805Z`; its
  manifest and zImage/uImage/DTB hashes were verified, and its only config
  delta is `CONFIG_FRS_AUDIO_IIO=y`. The patched `__free_pages` was also
  inspected in ARM disassembly. This is a plausible mitigation, **not proof**
  of the stock allocator Oops's cause or a fix until booted and tested.
- The development-card installer now refuses manifests not marked both
  `deployment_ready` and `hardware_validation_performed`, unless the operator
  explicitly passes `--allow-unvalidated-development` for supervised bring-up.
  It still preserves the user's requested FRS-default behavior in a built dev
  card, with the short serial recovery window; this pass did not write any
  card, FPGA, or QSPI.
- Push/PR CI runs Go tests and vet alongside RTL simulations, RTL→Go HTTP E2E,
  and the complete Python packaging/route-gate suite. Both Linux bundle
  validators require the exact page-allocator patch identity, and deployment
  packaging now requires the routed methodology report to pass too.
- The independent Go FFT benchmark processed one second of 6.4-MS/s complex
  IQ in 117 ms on the desktop Xeon W-2125 (about 8.5× real time, 218.8 MB/s).
  That is a desktop result only; target ARM throughput and simultaneous FRS
  audio load remain unmeasured.
- The waterfall is an actual CPU-side FFT of the untouched stock
  `cf-ad9361-lpc` raw-IQ stream: 4096-point Hann windows, 1562.5 Hz bins at
  6.4 MS/s, 20 rows/s. Each row sees 0.64 ms out of a 50 ms hop (about 1.28%
  temporal coverage), so very short bursts can be missed. Audio and spectrum
  use separate IIO/DMA interfaces; their overlay is approximate without a
  shared hardware timestamp. The browser server currently renders IQ as a
  waterfall. The Go service now has an opt-in bounded, sample-aligned raw-IQ
  file capture and authenticated download endpoint, with host-side tests for
  limits, metadata, and persistence failures. A dual-IIO host regression also
  verifies that raw-IQ file-persistence failure disables only file capture
  while FFT frames and independent FRS audio records continue. The
  Go ARMv7 server was also run on stock Linux/stock FPGA with `-source iq-iio`
  before the later custom FRS FIT panic: from real AD936x raw IQ it returned
  361 FFT waterfall rows (4096 bins each) at about 20 rows/s over roughly 18
  seconds. This validates the stock raw-IQ → Go FFT → HTTP path on-board only;
  it does not validate custom FRS audio DMA or `frs-dual-iio`. The dual-IIO
  host regression is software-only; its cross-path alignment is approximate
  because the two interfaces have no shared hardware timestamp.
- A serial capture on 2026-10-02 showed the development card's U-Boot autoboot
  selecting `/frs/frs.itb` (13,791,060 bytes). The FIT hash checks passed; its
  descriptions identify an FRS Linux 5.15 kernel, FRS device tree, and
  `7z020clg400` live-RX bitstream. Linux then panicked during init in
  `xiic_getreg32` called by `xiic_i2c_probe`, ending with “Attempted to kill
  init.” This strongly implicates the stale AXI-IIC DT node enabled by the
  old FIT while that peripheral is absent from the FRS PL design; the fresh
  kernel build's overlay disables that node (and the absent MathWorks core).
  Booting the matching rebuilt kernel/DTB is still required to confirm the
  diagnosis. This turn only read the serial output; it wrote no SD/card or FPGA
  contents. The older FIT must not be retried.
- Latest host recheck on 2026-10-02 sees the board's FTDI serial adapter but no
  USB RNDIS network interface; the route to `192.168.2.1` therefore points to
  the LAN gateway and SSH/HTTP are unavailable. The existing `picocom` process
  is now the guarded `ci/picocom_autoboot.py` recovery helper on `/dev/ttyUSB1`;
  it sends spaces only after detecting U-Boot's autoboot countdown, then stops
  at the prompt. It is waiting for a physical reset so stock boot can be
  selected. No blind boot or radio command was sent, and no SD/card/FPGA
  contents were changed.

## Next steps

1. Resolve the route methodology findings at their source, retaining CDC and
   I/O timing coverage. First establish the exact board/device order code,
   measured or vendor-guaranteed TX lane skew, and live AD936x delay-register
   readback. Then model TX setup/hold from those facts and map the two
   TIMING-24-overridden CDC paths plus all neighboring CDC protocols before
   changing clock-group exceptions. Improve the route's `+0.047 ns` diagnostic
   WHS to the required `+0.150 ns` margin and clear the methodology findings;
   do not add DSP pipeline stages as a supposed fix for the external TX_FRAME
   output path, waive CDC/missing-output-delay checks, or promote the overlay
   without PRBS, register-readback, and real-IQ validation.
2. Keep the new kernel candidate RAM-only until a serial-confirmed recovery
   window is available. Its allocator patch is plausible but unproven; compare
   with the exact stock source and capture any first-fault serial output. The
   board currently lacks USB RNDIS, so regain the U-Boot/stock-Linux console
   first without writing the SD card.
3. Verify FPGA-manager quiesce/recovery and confirm the board SSH host key via
   serial before transferring or loading any image. Keep stock-IQ and FRS
   audio endpoints separate and RX-only.
4. After route and kernel gates pass, test the custom FPGA synthetic-IQ path
   first, then real RX I/Q, each through its matching IIO endpoint and the Go
   web app. Measure CPU/overflow and align both streams with a shared hardware
   sample counter before trusting conversation rectangles against spectrum.
5. Only then create/install a checksum-verified development bundle using the
   explicit supervised bring-up option, and convert the verified manual
   sequence into protected, manually dispatched hardware CI.
