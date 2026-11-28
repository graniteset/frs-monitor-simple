# Desktop voice / ASR evaluation components

This isolated proof-of-concept package provides offline audio preparation,
backend interfaces, and a deterministic synthetic narrowband-FM signal path.
It does not alter the live FRS receiver, the web server, dependencies, CI, or
model/data files. It downloads nothing and includes no model weights.

## Run the tests

From the repository root:

```sh
PYTHONPATH=analysis_poc/voice_eval python -m unittest discover \
  -s analysis_poc/voice_eval/tests -v
```

The tests generate deterministic tones and a speech-like pseudo-utterance
locally. They check output rate and duration, anti-alias rejection when
downsampling, approximate 300–3000 Hz band-limiting, FM modulation and
quadrature discrimination, seeded RF noise, and audio recovery through a clean
and impaired simulated link. They do not demonstrate speaker-recognition or
ASR accuracy.

Run a standalone synthetic link smoke test and print JSON metrics:

```sh
PYTHONPATH=analysis_poc/voice_eval python -m voice_eval.demo \
  --duration 0.8 --seed 42 --snr-db 25 --cfo-hz 25 --attack-ms 5
```

## Components

- `voice_eval.audio.resample_audio` uses an anti-aliased polyphase FIR when
  SciPy is already installed; otherwise it uses a self-contained
  Blackman-windowed sinc implementation. It is offline, not real-time DSP.
- `voice_eval.audio.bandlimit_frs` applies a centered FIR approximation of a
  300–3000 Hz speech band. SciPy FFT convolution is an optional acceleration;
  dependency-free direct convolution is the fallback.
- `read_wav_mono(path)` reads uncompressed integer-PCM WAV (8/16/24/32-bit),
  normalizes to float and downmixes channels by mean. Float-encoded or
  compressed WAV is intentionally not decoded here; an approved local decoder
  may provide mono floating-point samples plus the actual sample rate.
  For example:

  ```python
  from voice_eval import read_wav_mono, simulate_frs_link

  clip = read_wav_mono("local_clip.wav")
  result = simulate_frs_link(clip.samples, audio_rate=clip.sample_rate)
  ```

  NumPy-like floating arrays can also be passed directly with their source
  rate; the simulation does not assume every source file is 12.5 kHz.
- `SpeakerEmbedder` and `Transcriber` are protocols so candidate model packages
  can be tested without coupling the receiver to a particular runtime.
- `analyze_clip` prepares the audio and calls optional adapters. Any supplied
  `pseudonymous_label` is passed through as supplied metadata; identity is never
  inferred or looked up by this package.
- `simulate_frs_link` runs the audio through:

  ```text
  mono audio → 300–3000 Hz TX FIR → matched 300 µs pre-emphasis → resample
  → complex phase-integrator FM modulator → impaired IQ channel
  → quadrature discriminator → resample → de-emphasis → 300–3000 Hz RX FIR
  ```

  Defaults: 12.5 ksample/s audio, 250 kcomplex-sample/s baseband IQ, ±2.5 kHz
  peak deviation, and 300 µs matched pre/de-emphasis. `ChannelImpairments` can
  add IQ-domain AWGN with explicit SNR and seed, carrier-frequency offset,
  Q-channel gain/phase mismatch, samplewise phase jitter, a smooth key-up
  amplitude ramp, one complex-baseband echo with four-point fractional delay,
  slow cosine-envelope
  fading, and an optional idealized signed I/Q ADC quantizer (for example,
  `adc_bits=12`). Echo delay is converted to samples at the configured IQ
  rate with fractional interpolation. AWGN SNR is relative to mean complex IQ
  signal power before noise; each real component has half the noise power.
  `calibrate_iq_snr_for_output_sinad` empirically maps IQ-noise settings to a
  best-fit post-demod audio error ratio for a supplied development utterance;
  that metric is not a standards instrument's psophometrically weighted SINAD.
  Identical settings and seed produce identical IQ samples. Every severity
  level is an engineering assumption until calibrated against captured radios.
- `synthetic_speech` makes a deterministic toy voiced/unvoiced signal with
  formant-like harmonics, syllabic envelopes, and gaps. It is not intelligible
  language and is only for signal-path and plumbing tests.
- `audio_metrics` provides best-fit gain/DC-compensated correlation and SNR
  for signal-chain regression, not perceptual speech quality.

Adapter/model comparison candidates and an evaluation protocol are described
in [MODEL_BENCHMARK_PLAN.md](MODEL_BENCHMARK_PLAN.md). The modular scenario,
preprocessing, and split protocol is in [TEST_DESIGN.md](TEST_DESIGN.md).
Names are suggestions only; no model license/access is approved or resolved
here.

## Dataset and privacy notes

Use only datasets and recordings for which the project has permission to run
the intended evaluation. Check the terms for the exact dataset release before
downloading or using it, especially before using contributor labels for speaker
clustering. Do not commit recordings, transcripts, embeddings, model weights,
or identifying metadata to the repository.

The downloaded Common Voice Spontaneous Speech 5.0 English release includes
pseudonymous contributor metadata, but the ASR runner intentionally does not
read those fields. Its README prohibits attempts to determine speaker
identities and explicitly allows voice-verification tasks; this POC still
reserves it for ASR, with TidyVoiceX2_ASV kept separate for voice verification.
Do not resolve Common Voice labels to people or outside accounts. The corpus is
prompted response speech, not radio dialogue, and is not representative of
narrowband FRS speech. See [TEST_DESIGN.md](TEST_DESIGN.md) for the test split,
preprocessing, channel assumptions, and retention protocol.

LibriSpeech is useful for a speech-processing/ASR plumbing smoke test, but
read audiobook narration does not represent radio conversation. Public IQ sets
from other radio technologies can test parsing and feature code, not establish
FRS-radio fingerprint accuracy. Synthetic IQ is likewise plumbing-only.

## Not established by this POC

No model backend is selected here. The harness does not establish clustering
quality, transcript accuracy, real-time or queue throughput, ARMv7 support,
memory fit, or feasibility on the Zynq-7020. Those require separate, measured
experiments using authorized, representative recordings and the eventual target
runtime. The channel model is an idealized baseband simulation: it normalizes
the pre-emphasized source to the configured peak deviation and does not model
any particular radio microphone, limiter, VCO/IF filters, receiver, squelch,
oscillator phase-noise spectrum, antenna, or measured environment. The slow
fade is a deterministic cosine amplitude envelope rather than a statistical
fading-channel model. Impairment values are experiment parameters, not
calibrated hardware predictions.
