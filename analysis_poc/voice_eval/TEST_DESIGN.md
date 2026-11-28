# Voice and NFM evaluation design

This page describes the modular structure and the rules for interpreting the
tests. It separates reproducible signal-path checks from ASR experiments and
from claims about real FRS radios. Nothing in this POC writes recordings,
transcripts, voice vectors, or per-clip scores into the repository.

## Modules and responsibilities

| Layer | Module | Responsibility |
|---|---|---|
| Signal primitives | `voice_eval/simulation.py` | Modulation, IQ impairment injection, demodulation, deemphasis and audio filtering. The current simulator is a scalar reference, not a calibrated receiver/channel model. |
| Channel test descriptions | `voice_eval/scenarios.py` | Evidence-labeled profiles, FRS transmitter maxima, receiver-quality test points, legacy-pilot compatibility settings, and deterministic coverage-only front-end sampling. |
| Post-radio ASR ablations | `voice_eval/preprocessing.py` | `as_is` reference plus independently selectable bounded peak-level and guarded-energy-trim variants. These are experiments, not model-mandated preprocessing. Denoising remains an adapter to add only if a named method is evaluated. |
| Model-independent ASR score | `benchmark/run_speech_benchmark.py` | Shared WER normalization and cached Whisper/Vosk/Moonshine inference adapters; model results are aggregated without writing hypotheses. |
| Common Voice data boundary | `benchmark/common_voice_asr.py` | Selects only the requested official split, decodes MP3 into memory, and accesses only the required ASR columns; it does not retain `client_id` or demographics. |
| Common Voice run entry point | `benchmark/run_common_voice_asr.py` | Joins selected audio, channel conditions, preprocessing ablations and ASR adapters; writes aggregate-only JSON outside Git by default. |

Tests are similarly layered:

- `voice_eval/tests/test_simulation.py`: deterministic modulation/channel behavior and numerical signal-path checks.
- `voice_eval/tests/test_scenarios.py`: regulatory-bound checks, profile labeling, and repeatable seeded draws.
- `voice_eval/tests/test_preprocessing.py`: each optional transform’s contract and edge behavior.
- `benchmark/tests/test_common_voice_asr.py`: split isolation, selection repeatability, missing-file handling, and the absence of speaker fields in the ASR item type.
- `benchmark/tests/test_text_normalization.py`: removes non-spoken Common Voice editorial tags before WER scoring.

Run the dependency-light unit suites:

```sh
PYTHONPATH=analysis_poc/voice_eval:. python -m unittest discover \
  -s analysis_poc/voice_eval/tests -v
PYTHONPATH=. python -m unittest discover -s analysis_poc/benchmark/tests -v
```

The model-backed benchmark uses the existing disposable environment and local
model cache; it downloads nothing:

```sh
PYTHONPATH=. /tmp/frs-analysis-data/venv/bin/python -m \
  analysis_poc.benchmark.run_common_voice_asr \
  --split dev --clips 16 --seed 20261004 --preprocessing all
```

Use `--split test` only after preprocessing/decoder choices are frozen. The
output defaults to `/tmp/frs-analysis-data/common-voice-asr-results.json` and
contains aggregate WER/timing only. Keep that file outside Git. An inference
run can be repeated against a frozen model; it is not an independent new test
sample. If repeated test scores guide any choice, call that exploratory tuning,
not final held-out evaluation.

## Evidence labels and channel realism

The scenario module intentionally distinguishes:

- **Regulatory bounds:** FRS peak deviation is at most 2.5 kHz and substantial
  audio contributing to modulation is at most 3.125 kHz; transmitter carrier
  accuracy is ±2.5 ppm. These are compliance limits, not distributions of
  real-user settings.
- **Engineering test points:** audio-output SINAD values of 30, 20 and 14 dB
  are calibration/evaluation targets. The 14 dB point is a receiver test
  criterion found in analog land-mobile-radio standards, not an asserted
  typical field quality. Do not map these values directly to
  `ChannelImpairments.snr_db`, which is complex-IQ SNR.
- **Exploratory legacy assumptions:** `nfm_mild` and `nfm_stress` preserve the
  former pilot settings so old scores remain reproducible. Their 2/4-ms echoes,
  sinusoidal fades, IQ SNR, CFO and attack settings are not validated FRS
  population values. At 50 ksample/s the simulator cannot resolve ordinary
  microsecond-scale land-mobile delay spreads; multipath needs a faster or
  fractional-delay channel implementation before we call it representative.
- **Coverage-only front-end draws:** random deviation, filter-edge and emphasis
  choices are uniform test coverage points, not claims about how often real
  FRS radios use those settings. The 300-µs profile is retained for historical
  comparison; flat and 750-µs alternatives are explicit sensitivities, not
  asserted FRS requirements.

ITU land-mobile propagation material reports urban/suburban RMS delay spreads
around 0.8–3 µs, while ETSI EN 300 296 provides reproducible analog-radio
interference/rejection test procedures. Neither gives us an FRS field
distribution of microphone levels, key-up ramps, interferer ratios, or
propagation. Until actual lawful captures are measured, random augmentation
must be described as **coverage/stress scenarios**, not “typical FRS.”

## ASR preprocessing rules

The baseline passed to each recognizer is the recovered receiver audio with
only the conversion needed by that model. Whisper and Moonshine receive mono
float samples; Vosk receives mono 16-bit PCM. The receiver path already
includes the selected speech-band filter and de-emphasis, so never silently
apply a second copy. Peak leveling and guarded energy trim are separate
ablations; no default denoiser is selected. Any VAD experiment must include a
guard interval and score short/boundary-clipped utterances separately.

The Common Voice spontaneous test split was used for an initial 16-clip pilot.
That pilot is exploratory. The eventual frozen report should exclude those
clips or disclose them, use dev for all preprocessing/decoder selection, and
record exact model/runtime revisions. Common Voice releases may share
contributors; the exact 2026 recordings are new relative to these model
releases, but contributor-disjoint pretraining is not established for every
candidate ASR model.

If fine-tuning is later attempted, use only Common Voice `train` for gradient
updates, `dev` for checkpoint and preprocessing choices, and an untouched
portion of `test` for final inference-only measurement. Never backpropagate,
adapt, update normalization statistics, or choose hyperparameters from that
held-out portion.

## References

- [47 CFR §95.565, FRS frequency accuracy](https://www.law.cornell.edu/cfr/text/47/95.565)
- [47 CFR §95.575, FRS modulation limits](https://www.law.cornell.edu/cfr/text/47/95.575)
- [ETSI EN 300 296, analog land-mobile radio](https://www.etsi.org/deliver/etsi_en/300200_300299/300296/02.01.01_60/en_300296v020101p.pdf)
- [ITU-R P.1406, terrestrial land-mobile propagation](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.1406-0-199907-S%21%21PDF-E.pdf)
- [Whisper audio frontend](https://github.com/openai/whisper/blob/main/whisper/audio.py), [Whisper decoding](https://github.com/openai/whisper/blob/main/whisper/transcribe.py)
- [Vosk Python example](https://github.com/alphacep/vosk-api/blob/master/python/example/test_simple.py)
- [Moonshine transcriber API](https://moonshine-voice.readthedocs.io/en/stable/api/classes/)
- [Moonshine paper and training-data description](https://arxiv.org/pdf/2410.15608)
