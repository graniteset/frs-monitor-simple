# Desktop NFM speech benchmark

This exploratory benchmark compares three English ASR systems and three
anonymous same/different voice-match baselines after a reproducible synthetic
narrowband-FM path. It does not identify people or attempt to resolve corpus
labels to names. Corpus speaker IDs are used only as anonymous evaluation
classes and are never written to the aggregate report.

## Data and artifacts

The benchmark uses official LibriSpeech `dev-clean` and `test-clean` subsets
(CC BY 4.0). The pilot copy and model files used in this environment live under
`/tmp/frs-analysis-data`, not in Git. Both downloaded archives were verified
against the official OpenSLR MD5 file. See [`../DATA_SOURCES.md`](../DATA_SOURCES.md)
for data-source review and attribution. The script writes aggregate metrics
only; audio, per-clip transcripts, paths, and class labels are not serialized.

Alongside same-condition verification (both clips pass through the same
condition), the runner also evaluates a clean-enrollment setup. It picks one
clean enrollment clip per speaker and compares it with different, distinct-
chapter query clips from the same speaker after ideal/mild/stress NFM. It also
compares that enrollment to impaired clips from other speakers. The clean-to-
impaired threshold is selected on development speakers and frozen for held-out
test speakers. This approximates “enroll from clean audio, recognize after the
radio channel”; it is still a pair-verification trial, not full roster search.

## Run

Create an isolated environment and install compatible packages for NumPy,
SciPy, SoundFile, PyTorch, SpeechBrain, `openai-whisper`, `vosk`, and
`moonshine-voice`. Download the two LibriSpeech archives from OpenSLR, verify
their official checksums, and extract them under `<data-root>/dev-clean` and
`<data-root>/test-clean`. Download the selected model weights to `<model-root>`
using each upstream project's documented method. No model weights or corpus
audio are included here; package releases evolve, so record exact package and
weight revisions with any published result.

From the repository root:

```sh
PYTHONPATH=. python -m analysis_poc.benchmark.run_speech_benchmark \
  --data-root /path/to/LibriSpeech \
  --model-root /path/to/model-cache \
  --output /path/to/benchmark-results.json
```

To run the voice-match experiments without rerunning ASR, add `--skip-asr`.

### Common Voice Spontaneous Speech ASR-only run

The local Common Voice Spontaneous Speech 5.0 English dataset is accessed by a
separate split-aware, ASR-only runner. It reads only the selected partition,
audio filenames, durations, and transcripts; contributor IDs and demographic
fields are not loaded. Input MP3 is decoded with local `ffmpeg` into memory.
The JSON contains aggregate WER/timing only and defaults outside the repo.

Start with dev data to compare optional preprocessing variants:

```sh
PYTHONPATH=. /tmp/frs-analysis-data/venv/bin/python -m \
  analysis_poc.benchmark.run_common_voice_asr \
  --split dev --clips 16 --seed 20261004 --preprocessing all
```

`as_is` is the post-radio baseline. `peak_level` and `guarded_energy_trim` are
experimental ablations, not upstream model requirements. No denoiser is
included by default. Only after fixing model, decoding, and preprocessing
choices should the same command be run against `--split test`. Scores on test
must not then drive another choice if they are to remain final held-out scores.
The `--preprocessing` choices are `as_is`, `peak_level`,
`guarded_energy_trim`, or `all`.

The earlier 16-clip Common Voice test pilot is exploratory; for a future final
report, exclude those selected clips or disclose them. The runner records a
seed so sample selection is reproducible. Read
[`../voice_eval/TEST_DESIGN.md`](../voice_eval/TEST_DESIGN.md) for the full
split discipline, scenario evidence labels, and known simulation limitations.

For the separate Moonshine LoRA fine-tuning pilot—including synthetic NFM
augmentation, split discipline, aggregate results, limitations, and next
steps—see [`MOONSHINE_ADAPTATION.md`](MOONSHINE_ADAPTATION.md). Its data and
weights were kept outside Git.

The cross-model comparison, including the Whisper Tiny.en LoRA pilot and why
Vosk was left as a base-model benchmark for now, is in
[`ASR_ADAPTATION_COMPARISON.md`](ASR_ADAPTATION_COMPARISON.md).

### TidyVoiceX2 speaker-verification-only evaluation

TidyVoiceX2_ASV is restricted to speaker verification and must not be used for
ASR or speaker identification. Use only its official `tv26_eval-A.txt` and
`tv26_eval-U.txt` target/non-target trials. The bounded runner below evaluates
pretrained SpeechBrain ECAPA-TDNN and x-vector models without fine-tuning. It
reservoir-samples a balanced number of official trials, keeps paths, decoded
audio, embeddings, and pair scores in process memory only, and writes aggregate
EER/AUC and coarse run metadata only. Do not combine it with any other corpus,
build a speaker roster, or retain the trial lists with the report.

```sh
PYTHONPATH=. /tmp/frs-analysis-data/venv/bin/python -m \
  analysis_poc.benchmark.run_tidyvoice_asv \
  --data-root /path/to/TidyVoiceX2_ASV \
  --trials-dir /path/to/private/tv26_eval \
  --model-cache /tmp/frs-analysis-data/tidyvoice-models \
  --hf-home /tmp/frs-analysis-data/hf-cache \
  --output /path/outside/repo/tidyvoice-asv-aggregate.json \
  --pairs-per-class 500 --seed 20261004
```

ASR experiments remain on the separate Common Voice Spontaneous Speech ASR
corpus or another corpus whose terms allow ASR; TidyVoiceX2 has no transcript
targets in this release and its task restriction explicitly prohibits ASR.

Defaults: 8 speakers × 4 clips in each embedding dev/test split, with 6 × 2
clips for ASR. For a wiring smoke test, lower these counts; at least two clips
per voice and two speakers are required. `dev-clean` is used only to choose
voice-match thresholds; `test-clean` is held out. The script checks that the
full corpus speaker sets are disjoint before selecting clips. It selects
cross-chapter positive pairs and selects negative pairs with matched average
clip duration while cycling across speaker-pair groups. The JSON records the
seed derivation, Python/package versions, and local model hashes/revisions.
Pair scores still share clips and are correlated; these are exploratory trial
metrics, not independent confidence intervals.

## Audio path and conditions

Each source is 16-kHz mono speech. The simulation band-limits transmit audio to
300–3000 Hz, applies matched 300-µs pre-emphasis, resamples to 12.5-kHz audio,
FM-modulates at 50-kcomplex-samples/s (4× audio-rate oversampling) with
±2.5-kHz peak deviation, optionally
applies synthetic IQ-domain impairments and idealized 12-bit I/Q quantization,
then quadrature-demodulates, de-emphasizes, band-limits, and resamples back to
16 kHz for evaluation. Compared conditions are source-clean, ideal NFM link,
mild synthetic RF impairments, and stress synthetic RF impairments. The exact
seeded values are embedded in the output JSON.

The impairment values (AWGN SNR, CFO, I/Q mismatch, phase jitter, attack,
single echo, slow cosine-envelope fade, and ADC quantization) are engineering
stress assumptions. They are not measured or calibrated from an FRS radio,
receiver, or propagation environment. This is not a complete RF/channel model.

## Metrics and interpretation

- ASR: normalized corpus word error rate (WER), word/error totals, inference
  wall time, and real-time factor (RTF). The normalizer lowercases and removes
  punctuation except apostrophes; it is not the official LibriSpeech scorer.
- Voice matching: ECAPA-TDNN, x-vector TDNN, and a normalized MFCC-statistics
  baseline. A cosine threshold is selected on dev pairs and evaluated on test
  pairs, reporting false accept/reject rates for same-condition and
  clean-enrollment/impaired-query trials. This tests within-corpus
  same/different consistency on read narration, not real identity recognition.
- The report includes whole-corpus speaker counts/overlap, clip counts, peak
  process RSS, conditions, and explicit limitations. Peak RSS includes all
  models accumulated in the process and is not a per-model estimate or a
  Zynq-7020 memory measurement.

LibriSpeech audiobook narration is not casual FRS conversation. Synthetic NFM
does not model a real handheld microphone/limiter, radio VCO and receiver IF
filters, squelch cuts, calibrated multipath, or measured radio-specific
impairments. Therefore neither WER nor voice-match metrics from this pilot
should be quoted as expected FRS performance. Before selecting an embedded
model, profile the exact candidate runtime and memory on the target ARM/Linux
image, then evaluate consented recordings from representative FRS radios and
speakers with session-disjoint splits.

## Model/license references

- [LibriSpeech / OpenSLR SLR12](https://www.openslr.org/12/) — CC BY 4.0.
- [Whisper model card](https://github.com/openai/whisper/blob/main/model-card.md)
  and [license](https://github.com/openai/whisper/blob/main/LICENSE).
- [Moonshine license](https://github.com/moonshine-ai/moonshine/blob/main/LICENSE).
- [Vosk model list](https://alphacephei.com/vosk/models) — model-specific terms.
- [SpeechBrain ECAPA model card](https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb)
  and [x-vector model card](https://huggingface.co/speechbrain/spkrec-xvect-voxceleb).

Check the exact model-card/license revision before redistribution or deployment.
