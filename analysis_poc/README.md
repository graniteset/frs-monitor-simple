# Desktop FRS analytics proof of concept

This is an isolated first implementation slice for optional, post-capture
analysis. It does not alter or import the live GNU Radio graph and cannot block
it. Its asynchronous worker has a bounded non-blocking submission method and
writes results to a separate SQLite database, never the receiver's session DB.

## Run the synthetic end-to-end core demo

From the repository root:

```sh
python -m analysis_poc.demo
```

The demo enqueues four synthetic transmission events, runs them through the
worker, applies anonymous voice/radio co-occurrence rules, persists results to
a temporary SQLite file, and prints them. Expected states are provisional,
provisional, corroborated, conflict. Labels are fixtures, not model output.

## Run the checks

```sh
python -m unittest discover -s analysis_poc/tests -v
python -m unittest discover -s analysis_poc/voice_eval/tests -v
python -m unittest discover -s analysis_poc/rf_poc/tests -v
```

`voice_eval/` contains anti-aliased resampling to 12.5 kHz, an optional FRS
speech-band filter, and adapter interfaces. `rf_poc/` has transparent IQ
transient descriptors that require a known key-up sample. Both use synthetic
unit fixtures; neither contains a selected pretrained model or measures real
FRS accuracy.

## Current boundaries / next integration step

- No dataset, model, or radio recording is downloaded or included.
- Voice/radio clusters are anonymous local labels only; fusion is a conservative
  experiment, not a calibrated identity system.
- The existing receiver event queue and web API are not yet wired to this
  package. Next is an opt-in adapter that reads finalized session WAVs, submits
  them to a selected/authorized backend, then exposes results on the existing
  conversation view. RF IQ capture needs its own ring buffer and known-radio
  capture set before its results can be fused.
- Common Voice labels/terms require per-release review. Do not resolve labels to
  real people. Public CI should use generated fixtures, never voice/IQ data.
- Desktop proof of concept does not establish ARMv7, 1-GB memory, or Zynq
  throughput feasibility.

See [`DATA_SOURCES.md`](DATA_SOURCES.md) for data-source recommendations and
applicability limits.
