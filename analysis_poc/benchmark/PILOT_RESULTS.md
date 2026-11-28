# NFM voice-analysis pilot results

Run date: 2026-10-03. This is a desktop proof-of-concept benchmark, not an FRS
field result. The machine ran the benchmark with Python 3.14.7, PyTorch
2.11.0+cpu, SpeechBrain 1.1.1, Whisper 20250625, Vosk 0.3.45, Moonshine Voice
0.1.5, NumPy 2.5.3, and SciPy 1.18.1. Exact model hashes/revisions and
condition seeds are in the generated aggregate JSON (kept outside Git at
`/tmp/frs-analysis-data/benchmark-results-final.json`).

## Sample and procedure

- LibriSpeech `dev-clean` and `test-clean`; 40 corpus speakers in each split,
  zero full-split speaker overlap. Eight anonymous speakers × four clips were
  selected per split for voice matching (32 clips each). Same-speaker pairs
  span chapters; negatives are matched by average clip duration. Because each
  clip participates in multiple pairs, the 30 same and 30 different test pairs
  per model/condition are correlated, not 60 independent trials.
- ASR used 12 held-out `test-clean` clips from six speakers, with 113 reference
  words total. WER is a simple normalized corpus WER; the set is too small for
  precision claims.
- Audio path: 300–3000 Hz speech filter, matched 300-µs pre/de-emphasis,
  resample to 12.5-kHz audio, NFM modulation at 50-kcomplex-samples/s and
  ±2.5-kHz deviation, then quadrature demodulation. Ideal/mild/stress paths
  include idealized 12-bit IQ quantization; mild/stress add seeded synthetic
  noise, carrier offset, IQ mismatch, phase jitter, key-up attack, one echo,
  and slow fading. The impairment levels are not measured from radios.

## ASR

WER by condition (lower is better):

| Model | Source clean | Ideal NFM | Mild synthetic RF | Stress synthetic RF |
|---|---:|---:|---:|---:|
| Whisper tiny.en | 7.1% | 20.4% | 23.9% | 39.8% |
| Vosk small en-US | 8.0% | 28.3% | 31.9% | 89.4% |
| Moonshine Tiny English | 9.7% | 19.5% | 16.8% | 39.8% |

On this desktop CPU and this small clip set, inference RTF ranged from about
0.06–0.11 for Whisper, 0.18–0.24 for Vosk, and 0.03–0.04 for Moonshine
(below 1.0 means inference was faster than the audio duration). This says
nothing about Cortex-A9 speed. The main signal is that narrowband filtering/FM
already costs accuracy and the stress case is especially damaging; tiny models
are not a reliable FRS transcription commitment based on this evidence.

## Anonymous voice-match baselines

Values are held-out false-accept / false-reject rates. Thresholds were selected
on the disjoint development speakers, not the test set.

| Method | Source clean | Ideal NFM | Mild synthetic RF | Stress synthetic RF |
|---|---:|---:|---:|---:|
| SpeechBrain ECAPA-TDNN | 0 / 0% | 16.7 / 20.0% | 23.3 / 13.3% | 43.3 / 30.0% |
| SpeechBrain x-vector TDNN | 13.3 / 10.0% | 20.0 / 26.7% | 13.3 / 40.0% | 26.7 / 36.7% |
| MFCC-statistics baseline | 26.7 / 26.7% | 30.0 / 33.3% | 20.0 / 30.0% | 10.0 / 43.3% |

The clean ECAPA score is encouraging only as a pipeline smoke test; its
synthetic-NFM error increases substantially. There is no basis here to call
these stable user identities. Best next step is evaluating consented FRS
recordings and treating voice embedding as supporting evidence with an
unresolved/unknown state, not a forced name assignment.

## Cross-condition check: clean enrollment, impaired query

I also ran the follow-up enrollment setup. For each test speaker the harness
chooses one clean enrollment clip and compares it with different NFM-processed
clips from that speaker and from other speakers. It calibrates the threshold
using the corresponding dev-speaker setup. It produced 22 same-speaker and 22
different-speaker test trials per method/condition; these share enrollment and
query clips, so they remain correlated.

Held-out false-accept / false-reject rates:

| Method | Ideal NFM query | Mild synthetic RF query | Stress synthetic RF query |
|---|---:|---:|---:|
| SpeechBrain ECAPA-TDNN | 0 / 4.5% | 4.5 / 9.1% | 27.3 / 4.5% |
| SpeechBrain x-vector TDNN | 40.9 / 4.5% | 40.9 / 27.3% | 68.2 / 22.7% |
| MFCC-statistics baseline | 4.5 / 100% | 4.5 / 81.8% | 9.1 / 86.4% |

ECAPA looks promising for the clean-to-ideal/mild *synthetic* channel in this
tiny test, but its stress false-accept rate rises to 27.3%. MFCC rarely accepts
matches at the dev-selected threshold, at the cost of rejecting most genuine
matches. These observations do not establish real-radio performance or a
useful operating point; confidence intervals and realistic FRS captures are
still needed. The run used `--skip-asr`; full same-condition ASR results above
are unchanged.

## Cost and important limits

The full selected run took 331.7 seconds and peak process RSS was 1,061,656
KiB (about 1.01 GiB). This process loaded all three ASR candidates and speaker
models; it is not a per-model memory number and should not be used as a direct
Zynq estimate. It does show that a target deployment should load one chosen
model at a time and must be profiled on the actual ARM Linux image.

LibriSpeech is clean read audiobook narration, not casual radio speech. This
synthetic link does not model real radio microphone/limiter response, actual
receiver filtering/squelch, calibrated multipath, or measured FRS impairment
distributions. Neither these WERs nor verification error rates predict field
performance. Public FRS/NBFM labeled raw-IQ emitter data was not found in the
reviewed sources; the emitter-ID literature and Zynq-constrained options are
in [`../rf_poc/EMITTER_ID_LITERATURE.md`](../rf_poc/EMITTER_ID_LITERATURE.md).

## Reproduce

After preparing the data/model cache as described in [`README.md`](README.md),
run from the repository root:

```sh
HF_HOME=/path/to/huggingface-cache PYTHONPATH=. python -m \
  analysis_poc.benchmark.run_speech_benchmark \
  --data-root /path/to/LibriSpeech \
  --model-root /path/to/model-cache \
  --output /path/to/benchmark-results.json
```
