# Moonshine ASR adaptation pilot

This note records two small, reproducible LoRA pilots for Moonshine Streaming
Tiny. They are desktop experiments to choose a direction for later field
evaluation; they are not a field-performance claim or a deployment-ready model.

## Data separation and retention

- Only the Common Voice Spontaneous Speech **train** split contributed gradient
  updates. A disjoint portion of that split was used for the trainer's internal
  early-stopping validation.
- Common Voice **dev** was used for model comparison. The radio-condition dev
  subset has 64 clips, selected with seed `20261005`; it received no gradient
  updates. Channel calibration was derived from a train clip only.
- Common Voice **test** was not used in these training or scoring runs. An
  earlier, separate exploratory test-split pilot exists, so its selected items
  must be excluded from any later final test report, or their prior exploratory
  use disclosed. Do not use its result to claim a pristine held-out score.
- Preparation reads only split, audio filename, duration, and transcript; it
  does not load contributor IDs or demographic fields. Manifests, decoded and
  augmented audio, checkpoints, and aggregate reports were written under
  `/tmp/frs-analysis-data`, not into Git. Evaluation JSON stores aggregate WER,
  timing, versions, and resource use only—no audio paths, references,
  hypotheses, or speaker labels.

## Pilot setup

Both experiments used `moonshine-ai/moonshine-streaming-tiny` with the official
Moonshine Voice 0.1.5 LoRA trainer (PyTorch 2.11.0+cpu, Transformers 5.18.0),
decoder-only adapters, rank 8, learning rate 0.001, batch size 2, 100 steps,
no replay, and CPU inference/training. Both used a 10-step warmup and evaluated
every 25 steps with patience 3; the clean run used 1.00 train hour plus 0.25
internal-dev hour, while the NFM run used the paired manifest described below.
Each adapter had 61,440 trainable parameters (about 0.14% of the 44.1M base
parameters) and occupied 247,760 bytes before merging. The merged adapter
checkpoints and exact trainer summaries remain outside the repository.

| Run | Training examples | Common Voice dev WER | Synthetic NFM dev WER |
|---|---|---:|---:|
| Base model | none | 17.58% | 68.84% |
| Clean LoRA | 1.00 h train speech | 16.14% | 53.40% |
| NFM-augmented LoRA | 0.5012 h unique train speech, each with one clean and one impaired training example; 0.2504 h disjoint clean train audio for internal validation | 17.53% | 51.98% |

The clean-dev base score is the same 361-clip, 2–18 s Common Voice dev
comparison as the earlier pilot; WER uses Moonshine's English text normalizer.
The radio comparison uses the same fixed 64 Common Voice dev utterances for
all three rows. On this synthetic set, the NFM adapter is 1.42 absolute WER
points better than the clean adapter and 16.86 points better than the base
model. On clean dev it is essentially at the base score, whereas clean-only
adaptation improves the score by 1.44 points. That pattern is a useful signal
for the next experiment, not evidence of generalization: 64 simulated utterances
are small, and the clean adapter was itself trained on this corpus/domain.

Training reached its 100-step cap for both adapters. For the clean run, internal
validation loss moved from 0.918 to 0.767. For the NFM run it moved from 1.115
to 0.990. The NFM run's clean-dev score indicates some retention but no clean
dev gain over base. We did not test the adapters on real FRS recordings.

## What “NFM augmented” means here

This is **engineering coverage, not a statistical field/channel distribution**.
Each Common Voice train clip was kept paired with one generated impaired copy;
the random generator covered peak deviation settings 1.0–2.5 kHz and pre-
emphasis settings 0, 300, and 750 microseconds. A simple FM/IQ simulation used
50 ksample/s complex IQ and idealized 12-bit I/Q quantization. Seeded complex
AWGN levels were calibrated on one Common Voice train clip against approximate
simulator recovered-audio error targets of 20, 17, and 14 dB. These are
simulation metrics, not certified receiver SINAD or measured radio sensitivity.

Multipath, co-channel interference, key-up transients, receiver-specific
response, squelch behavior, and real microphones/radios were not included.
Do not describe the generated data as “typical FRS.” The calibrator's
single-reference calibration and simplified receiver mean that the achieved
variation may not represent on-air audio.

## Reproduction

Use a disposable environment with Moonshine Voice 0.1.5 and its LoRA extras,
the official model cache, and the local Common Voice Spontaneous Speech 5.0
English data. The exact small-pilot manifests and artifacts used for this run
are under `/tmp/frs-analysis-data` and intentionally are not checked in. The
following commands show the preparation/evaluation interfaces; choose fresh
output directories because preparation refuses to overwrite populated ones.

```sh
PYTHONPATH=. /tmp/frs-analysis-data/venv/bin/python -m \
  analysis_poc.benchmark.prepare_moonshine_manifest \
  --dataset-root /path/to/common-voice-spontaneous-en \
  --output-dir /tmp/frs-analysis-data/moonshine-cv-train-dev

PYTHONPATH=. /tmp/frs-analysis-data/venv/bin/python -m \
  analysis_poc.benchmark.prepare_moonshine_nfm_train \
  --source-manifest /tmp/frs-analysis-data/moonshine-cv-train-dev/train.jsonl \
  --data-root /tmp/frs-analysis-data/moonshine-cv-train-dev \
  --output-dir /tmp/frs-analysis-data/moonshine-nfm-train

PYTHONPATH=. /tmp/frs-analysis-data/venv/bin/python -m \
  analysis_poc.benchmark.prepare_moonshine_nfm_eval \
  --source-manifest /tmp/frs-analysis-data/moonshine-cv-train-dev/dev.jsonl \
  --data-root /tmp/frs-analysis-data/moonshine-cv-train-dev \
  --calibration-summary /tmp/frs-analysis-data/moonshine-nfm-train/coverage_summary.json \
  --output-dir /tmp/frs-analysis-data/moonshine-nfm-dev
```

Training used the upstream package's `moonshine-voice-lora-train` command
(provided by the `[finetune]` extra). Evaluation is aggregate-only:

```sh
PYTHONPATH=. /tmp/frs-analysis-data/venv/bin/python -m \
  analysis_poc.benchmark.eval_moonshine_manifest \
  --model /path/to/merged-adapter-or-base-checkpoint \
  --manifest /tmp/frs-analysis-data/moonshine-nfm-dev/dev_nfm.jsonl \
  --data-root /tmp/frs-analysis-data/moonshine-cv-train-dev \
  --output /tmp/frs-analysis-data/evaluation.json --device cpu
```

See the `/tmp` run summaries for aggregate trainer outcomes and the official
[Moonshine domain-customization guide](https://moonshine-voice.readthedocs.io/en/stable/models/domain-customization/)
and [available-models page](https://moonshine-voice.readthedocs.io/en/latest/models/available-models/).

## Recommended next steps

1. Freeze this pilot; do not keep selecting model settings on these same 64
   synthetic dev utterances.
2. Add realistic impairments only when grounded in measurements or literature,
   keeping “measured field,” “published test condition,” and “coverage stress”
   labels separate.
3. Once the user-provided field set arrives, define a small consented and
   independently labeled field evaluation before tuning. Given its small size,
   report per-condition examples and uncertainty; reserve a subset that is not
   used for adaptation or design choices.
4. Keep the forthcoming radio-fingerprint study separate from ASR. Do not
   retain participant IDs or voice embeddings in shared artifacts; no speaker
   identity inference or speaker-model training was performed in this ASR run.
5. Only after field evaluation demonstrates value should model quantization,
   ARM runtime feasibility, queueing, and on-device latency be benchmarked.
