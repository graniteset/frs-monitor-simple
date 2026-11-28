# Go web-service prototype

This is an isolated, standard-library-only server and dashboard path alongside the Python prototype. The server embeds an exact copy of `web/dashboard.html`; a test fails if that copy is stale. Its source boundary accepts display frames, audio, activity records, and squelch state. Implemented sources include synthetic/JSON fixture inputs, captured FRS DMA words, and a no-CGO `iio_readdev` subprocess adapter. Python session SQLite compatibility is not implemented.

## Toolchain and deployment plan

The implementation is plain Go using `net/http`, JSON, and the Go standard library; there are no third-party modules and no CGO. This is a candidate methodology for the Zynq ARM Cortex-A9 (ARMv7), not a claim that it is already validated against the vendor root filesystem. A static build avoids a libc dependency, but still requires a compatible Linux kernel/ARM ABI and enough writable storage. Validate it on the exact board image before choosing it over Python.

From this directory:

```sh
go test ./...
go vet ./...
go build -trimpath -ldflags='-s -w' -o frs-web .
make armv7-web FRS_WEB_ARMV7_OUT=./frs-web-armv7
go version -m ./frs-web-armv7 | grep GOEXPERIMENT=none
```

The ARM-only `make armv7-web` target pins `GOEXPERIMENT=none` and asserts that value in the release binary's Go build information; normal host builds are unchanged. On Go 1.27.1, the default `encoding/json` implementation is JSON v2. A default ARMv7 binary ran the dashboard but hit `SIGILL` in the JSON-v2 marshaler during shutdown while an API poll was active. The `GOEXPERIMENT=none` ARMv7 binary selects classic JSON v1. Before the later custom FRS FIT panic, it ran on stock Linux/stock FPGA with `-source iq-iio`, consumed real AD936x raw IQ, and returned 361 FFT waterfall rows (4096 bins each) at about 20 rows/s over roughly 18 seconds. This validates only the stock raw-IQ → Go FFT → HTTP path on the board; it does not validate the custom FRS audio DMA or `frs-dual-iio` path. The run also completed Ctrl-C shutdown with browser/API polling and the RX profile restore trap succeeding. This is a board-verified workaround for the current toolchain, not proof that every Go 1.27 runtime defect is excluded; re-run the short HIL smoke test when changing the Go version or target.

The repository environment used Go 1.27.1. If Go's default cache is not writable, set `GOCACHE` to a writable local path. No tools or dependencies are installed by this project. Longer-duration CPU/RAM and recording-storage behavior still need measurement under concurrent waterfall polling.

## Run locally

```sh
go run . -listen 127.0.0.1:8765 -source synthetic
```

The process prints a token-protected URL. The synthetic input generates a repeatable waterfall-like noise floor with tone bins and PCM chunks at real-time rates; it is for UI and server plumbing checks, not a model of the radio or FPGA output.

## FPGA FRS DMA stream adapter

The experimental receiver bitstream emits little-endian 64-bit words. Bits
`[63:62]` are the record count (`2`), `[61:42]` are reserved zero, and the two
21-bit records in `[20:0]` and `[41:21]` each contain an FRS channel ID in
`[20:16]` and signed Q1.15 mono audio in `[15:0]`. The Go adapter rejects bad
counts, reserved bits, and channel IDs instead of silently desynchronizing.
It demultiplexes audio into 20 ms per-channel chunks, produces the dashboard's
mixed live PCM stream, and exposes channel playback through the existing
`/api/channel-stream` route.

For an already-captured DMA byte stream or a FIFO/device node that provides
these raw words, run:

```sh
go run . -listen 127.0.0.1:8765 -source frs-dma -dma-file /path/to/capture.bin
# Or stream bytes to stdin:
cat /path/to/capture.bin | go run . -listen 127.0.0.1:8765 -source frs-dma -dma-file -
```

For continuous IIO capture, the Go server launches `iio_readdev` directly,
without a shell or CGO, and forwards its stdout to the same strict word
decoder. The IIO device and scan elements are configurable. The default
is the intended protocol-specific `frs-audio data0` endpoint (`data0` is
the libiio channel ID; `frs_record_pair` is the human-readable channel label). It
fails until a matching driver/device is installed; it must not silently fall
back to the stock IQ scan. For example:

```sh
./frs-web-armv7 -listen 0.0.0.0:8765 -source frs-iio -iio-uri local: \
  -iio-device frs-audio -iio-elements data0
```

Use `local:` when the server runs on the SDR itself. From the development
computer, use `usb:` or `ip:192.168.2.1` only if the board's custom FRS image
has exposed the separate `frs-audio/data0` endpoint. Never point the FRS
decoder at `cf-ad9361-lpc`: it carries real-IQ data and does not contain the
FRS record format. The previous one-DMA `graniteset,frs-packed-audio-v1` shim
is superseded and is not a valid deployment path.

From a development host on the direct USB network, the equivalent is:

```sh
./frs-web-armv7 -listen 0.0.0.0:8765 -source frs-iio -iio-uri ip:192.168.2.1 \
  -iio-buffer 256 -iio-device frs-audio -iio-elements data0
```

The adapter invokes the equivalent of:

```sh
iio_readdev -u URI -b 256 -s 0 frs-audio data0
```

`-s 0` requests continuous reads. `-b` is the IIO scan-frame buffer size, not
bytes. The default 256 is intentionally modest for latency and can be tuned.
SIGINT/SIGTERM causes the Go server to send SIGINT to `iio_readdev`, wait up
to two seconds, and then let the process be killed if it does not exit. A
malformed word or unexpected `iio_readdev` exit is logged, shuts down the
HTTP service, and returns a nonzero process status instead of leaving a quiet,
stale dashboard. Verify that this
image has `iio_readdev` installed (`command -v iio_readdev`); some Buildroot
images package it with the libiio utilities rather than enabling it by
default. The command's options and device/channel syntax follow the
[libiio `iio_readdev` documentation](https://wiki.analog.com/resources/tools-software/linux-software/libiio/iio_readdev).

The stock `cf-ad9361-lpc` device remains four signed 12-real-bit,
16-storage-bit scan elements (`shift=0`); this is distinct from the custom
FPGA output's 64-bit FRS word. The custom FPGA bridge consumes the ADI RX user
port's 16-bit I/Q words, takes the low 12 ADC bits, interprets them as signed
two's-complement by default, and widens them internally to Q1.15. Only after
that DSP chain does it emit tagged Q1.15 audio records. Do not conflate the
AD936x 12-bit IQ input with those 16-bit audio samples or with the packed DMA
word. The word decoder's strict header checks are a sanity check, not proof
that Linux scan metadata describes the custom payload.

### IIO metadata caveat and proper follow-up

The raw-IQ DMA keeps the stock `cf-ad9361-lpc` metadata and scan types. A
second DMA and protocol-specific `frs-audio/data0` IIO device expose the
packed FRS word without relabeling IQ. The source driver and device-tree
overlay are in `fpga/plutosky_r2/linux`; they still need a successful matched
kernel/bitstream build and on-board validation before the endpoint is
considered deployable.

Inspection of the vendored Pluto Linux source found the source of the static
metadata: `ad9361_conv.c` defines four `IIO_VOLTAGE` channels (`AIM_CHAN`,
12 real bits in 16 storage bits), and `cf_axi_adc_core.c` copies those into
the `cf-ad9361-lpc` device during setup. Although the generic core has a
path for user-logic channels, it currently forces `max_usr_channel` to zero
with a `FIXME`, so a Device Tree property alone cannot make an extra record
channel appear.

Do not relabel the AD9363's physical channels or route FRS records through the
stock raw-IQ endpoint. The dedicated device uses an unsigned 64-bit opaque
scan element named `data0` with the human-readable label `frs_record_pair`.

The data contains audio records only, not RF FFT bins or received-power
measurements. Accordingly, the DMA mode draws an *audio-activity indicator*
at each channel's frequency in the waterfall and labels it as such; it must
not be mistaken for a spectrum display. Activity is estimated from decoded
audio amplitude because the current RTL DMA ABI has no squelch/activity flag
and its complex-IQ RF squelch threshold is currently hardwired open. The web
squelch slider is an audio-level fallback: it opens at the selected audio RMS
floor in dBFS, closes 3 dB below that floor only after 200 ms continuously
below it, and keeps a 20 ms update cadence. That hysteresis/hold avoids rapid
toggle clicks; it is not equivalent to complex-IQ RF squelch.

Only gate-open per-channel DMA audio is retained in a bounded in-memory ring.
The 32,000-chunk cap is about 29 seconds if all 22 channels are continuously
open, and lasts longer when fewer channels are active. This is not a durable
session archive: the waterfall can retain up to 10 minutes, so old conversation
rectangles may outlive their audio in RAM. Optional per-channel recording and
session playback still require a device-side capture/storage implementation.

### Raw-IQ FFT waterfall and dual-IIO mode

`iq_waterfall.go` turns the stock AD936x raw-IQ stream into real FFT waterfall
rows; `frs-iio` remains the separate FRS-audio decoder. The `iq-iio` source
can be used on a stock image to test spectrum capture independently. It can
optionally save a bounded raw-IQ prefix alongside the waterfall. Without
`-raw-iq-file`, no IQ file is created and `/api/raw-iq` is not registered.
Other applications can continue to capture samples directly from the stock
`cf-ad9361-lpc` IIO device:

```sh
./frs-web-armv7 -listen 0.0.0.0:8765 -source iq-iio -iio-uri usb: \
  -iq-device cf-ad9361-lpc -iq-elements voltage0,voltage1 \
  -iq-center-hz 465125000 -iq-sample-rate 6400000 \
  -iq-full-scale 2048 -iq-hop 320000
```

To keep the IQ data for later processing, explicitly choose a **new** file
path. Files are created exclusively with mode `0600`; an existing file is
never overwritten. The hard cap defaults to 64 MiB and must be positive; a
non-sample-aligned cap is rounded down to a complete four-byte complex sample.
At 6.4 MS/s, 64 MiB is about 2.62 seconds of uncompressed complex IQ. The
capture writes as the FFT consumes the stream and never accumulates the full
stream in memory. When the cap is reached, file capture stops while the FFT
and live waterfall continue. A mid-capture write or download-time sync failure
is logged and stops only file persistence; IQ FFT, dual-IIO audio, and the web
server continue. The retained sample-aligned prefix remains downloadable, and
the endpoint marks it with `X-IQ-Capture-State: persistence-error` plus an
`X-IQ-Capture-Error` header. Final sync/close failures are also reported during
shutdown. If capture is interrupted normally, its complete-sample prefix
remains on disk and can still be downloaded.

```sh
./frs-web-armv7 -listen 0.0.0.0:8765 -source iq-iio -iio-uri usb: \
  -iq-center-hz 465125000 -iq-sample-rate 6400000 -iq-full-scale 2048 \
  -raw-iq-file /tmp/frs-session.iq -raw-iq-max-bytes 67108864
curl -f 'http://127.0.0.1:8765/api/raw-iq?token=THE_PRINTED_TOKEN' -o downloaded.iq
```

Use `-D` to save the response metadata headers beside the IQ data, including
the sample format, tuning/rate/full-scale values, cap status, and any
persistence error:

```sh
curl -f -D downloaded.iq.headers \
  'http://127.0.0.1:8765/api/raw-iq?token=THE_PRINTED_TOKEN' \
  -o downloaded.iq
```

The authenticated `GET /api/raw-iq` endpoint exists only when
`-raw-iq-file` is configured. It streams a stable size snapshot, even while
capture continues, and sends `X-IQ-Sample-Format` (`s16le-iq-interleaved`),
`X-IQ-Sample-Rate-Hz`, `X-IQ-Center-Frequency-Hz`, `X-IQ-Full-Scale`,
`X-IQ-Capture-Max-Bytes`, `X-IQ-Capture-State`,
`X-IQ-Capture-Limit-Reached`, and
`X-IQ-Capture-Trailing-Bytes-Discarded`,
`X-IQ-Capture-Pending-Tail-Bytes`, and (when present) `X-IQ-Capture-Error`
headers. The binary is exactly signed
little-endian int16 I followed by signed little-endian int16 Q; the configured
full-scale value (2048 for sign-extended 12-bit AD936x samples) is metadata,
not a transformation of the saved ADC codes. The file option is accepted only
for `iq-iio` or `frs-dual-iio`; the separate FRS-audio IIO path and its
per-channel audio remain unchanged. The existing query-token authentication
does not encrypt traffic, so use this download only on a trusted network.

Once the custom image exposes the dedicated FRS audio DMA/IIO device alongside
the preserved stock raw-IQ DMA, `frs-dual-iio` captures both concurrently into
one dashboard. Only the raw-IQ FFT publishes waterfall rows; FRS audio supplies
the playback mix and channel-specific conversation records. Example:

```sh
./frs-web-armv7 -listen 0.0.0.0:8765 -source frs-dual-iio -iio-uri local: \
  -iio-buffer 256 -iio-device frs-audio -iio-elements data0 \
  -iq-device cf-ad9361-lpc -iq-elements voltage0,voltage1 \
  -iq-center-hz 465125000 -iq-sample-rate 6400000 \
  -raw-iq-file /tmp/frs-session.iq -raw-iq-max-bytes 67108864
```

That dual command requires a matching board image with two independent capture
DMAs and the `frs-audio` IIO driver; it intentionally fails rather than
reinterpreting stock IQ as audio if the FRS endpoint is absent. `iq-iio` needs
only the existing raw-IQ endpoint and is the safe way to validate the FFT
waterfall on stock Linux/PL.

The raw-IQ adapter defaults to 65,536 scan frames (~256 KiB / 10.24 ms at
6.4 MS/s, about 98 buffer reads/s), while audio retains a 256-frame buffer
for latency; both are configurable independently. This avoids the ~1,563
reads/s that a 4,096-scan buffer would require at this rate, without adding a
large batching delay. Larger batches reduce driver and userspace per-buffer
overhead but do not change FFT hop cadence. The IIO
adapters request just the specified `voltage0,voltage1` raw scan
elements, which must produce contiguous signed-int16 little-endian I,Q pairs.
Verify bytes-per-scan and signed sample values against target `scan_elements`
metadata before using different channels or scan layouts. `frs-dual-iio`
anchors the independently started streams to one software capture epoch; the
DMAs expose no shared hardware timestamp. Independent startup/buffer latency and
the fixed FRS DSP delay are not measured, so the audio-rectangle/spectrum
overlay is explicitly labeled approximate and is not sample-accurate. The
current software tests verify that both streams produce data, but they do not
measure cross-path alignment. Calibrate a known burst visible in both paths or
add a shared PL sample counter/timestamp before relying on the overlay to mark
transmit start precisely.

A direct caller may also construct `NewIQWaterfallIngestor(hub, config)` and
pass a raw byte reader to `Ingest`.

Input bytes are exactly interleaved complex samples, four bytes per sample:
signed little-endian int16 I followed by signed little-endian int16 Q. The
current board profile uses the AD936x 12-bit ADC codes sign-extended to int16;
`FullScale=2048` normalizes those codes. If a producer has already normalized
or widened samples to the full int16 range, explicitly set `FullScale=32768`.
Do not pass the custom FRS audio words, ordinary four-element IIO scans, or a
stream with padding/interleaved second-RX data directly: the eventual IIO
adapter must extract the intended I/Q pair using the scan metadata first.

The default config follows `ci/with_ad936x_frs_rx_profile.sh` and
`fpga/plutosky_r2/README.md`: center 465.125 MHz, complex sample rate
6.4 MS/s, full-scale code magnitude 2048, and a 320,000-sample hop (20 rows/s).
The stock image may boot at another LO/rate; use that helper's read-only
preflight and temporary `--apply` mode to set the matching RX profile while a
capture command runs. It restores the saved LO, rate, and RF bandwidth on exit.
Each row is one 4096-point Hann-windowed FFT, i.e. 1562.5 Hz/bin across the
6.4 MHz captured span. DC is at row bin 2048, lower RF frequencies appear to
the left, and higher frequencies to the right. In the default profile the FRS
channel centers land exactly on FFT bins (for example channel 4 at bin 456,
channel 8 at 3608, and channel 15 at 400 after fftshift).

Power is normalized so summing the linear per-bin powers estimates the
window-weighted complex mean-square relative to `FullScale^2`; it is converted
to dBFS and mapped from -120..0 dBFS to byte values 0..255. The Hann window
reduces leakage and a coherent full-scale tone’s peak is slightly below 0 dBFS
because energy occupies neighboring bins. Hop/rate is configurable, but the
component caps output at 50 rows/s to bound CPU and Hub allocations. The Hub
keeps up to 12,000 rows (10 minutes at 20 rows/s) in a circular history; once
full, new frames replace the oldest slot without copying the entire history
slice. The 4096-byte row payloads consume about 49 MiB at the default history
limit. For
parallel audio/FFT capture, callers may set `CaptureStart` in the config to
share a software clock origin; otherwise the FFT ingestor anchors once when
its first IQ sample arrives. When appending to a Hub with existing waterfall
history, the first FFT row must not predate the latest row already in that Hub.
This is not a hardware timestamp.

This is intentionally a sampled spectrum, not a continuous spectrogram. At
the default rate each FFT covers 4096/6.4e6 = 0.64 ms, then waits for the next
50 ms hop; it observes only about 1.28% of incoming samples, so a short burst
between windows can be missed. It timestamps rows from one local clock anchor
at the first IQ sample and advances strictly by sample count, making network
batching jitter irrelevant after the anchor; each row is timestamped at the
center of its FFT window. Timestamps are relative to local capture start; they
are not hardware timestamps and need an explicit alignment offset before being
combined with another capture clock. Better transient
coverage requires substantially more FFT throughput or an FPGA/PL spectrum
producer; this component does not claim that continuous coverage.

For a display-only high-DPI check, run the `synthetic` source and open its
tokenized URL once on a desktop and once on a phone (or a high-DPI browser
emulation). The synthetic source supplies narrow precomputed peaks: they should
remain visible in the full-span view after max-pooling, and their positions
should remain consistent with the frequency labels after horizontal zoom and
pan. This check exercises canvas rasterization only; synthetic rows are not
FFT output and cannot validate RF calibration, cadence, or short-burst coverage.

Run the correctness tests and a representative one-second stream benchmark:

```sh
cd web_go
go test ./...
go test -run '^$' -bench=BenchmarkIQWaterfall6p4MS -benchmem
go test -run '^$' -bench=BenchmarkHubAddFrameAtCapacity -benchmem
```

## Fixture mode / benchmark contract

Fixtures are JSON with base64-encoded byte arrays (`row` is exactly 4096 uint8 bins; `pcm` is little-endian signed 16-bit mono). Record paths point to ordinary RIFF/WAVE files with mono signed 16-bit PCM at 8–48 kHz; RF64, compressed WAV, multichannel audio, odd-byte PCM data chunks, and files whose declared RIFF/chunk bounds are invalid are not supported. Playback range-reads only the needed PCM window, and `/api/recording` streams the selected WAV interval instead of buffering the whole file. Fixture source does not autonomously change its state. `-fixture-replay` optionally repeats the fixture's PCM chunks every 20 ms with new sequence numbers so a streaming client can test the same behavior as a running source.

```sh
go run . -listen 127.0.0.1:8766 -token BENCHTOKEN \
  -source fixture -fixture /path/to/fixture.json -fixture-replay
```

Fixture schema:

```json
{
  "center_hz": 465125000,
  "sample_rate": 8000000,
  "audio_rate": 12500,
  "archived": false,
  "session_label": "",
  "squelch": -55,
  "frames": [{"seq": 1, "time": 100.0, "row": "<base64 of 4096 bytes>"}],
  "records": [{"id": 1, "channel": 3, "frequency": 462612500,
                "start": 100.0, "end": 100.4, "path": "/data/clip.wav"}],
  "audio": [{"seq": 1, "pcm": "<base64 of little-endian PCM>"}]
}
```

## HTTP compatibility

The existing browser routes and response shapes are mirrored: `GET /`, `/api/updates`, `/api/history`, `/api/live`, `/api/live-stream`, `/api/channel-stream`, `/api/recording`, and `POST /api/squelch`. All routes require the `token` query parameter, matching the current Python dashboard. JSON waterfall rows and PCM chunks use base64 on the polling routes; stream routes write raw PCM. Audio transport defaults to 12.5 kHz, signed little-endian 16-bit mono. Squelch updates return 204; archive-mode changes return 409.

The current Python server supports live GNU Radio and SQLite-backed session archives. Those adapters are intentionally not replicated yet: the Zynq hardware ABI and archive interchange format need an explicit decision before either is wired in. This prototype preserves the browser interface while making those inputs replaceable and measurable.
