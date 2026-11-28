# Common Voice dev preprocessing ablation (exploratory)

Run: 2026-10-04, from the local Common Voice Spontaneous Speech 5.0 English
`dev` split; 16 reproducibly selected clips (2–30 seconds), 297 reference
words. The run evaluated three cached desktop ASR models against source audio
and the legacy ideal/mild/stress synthetic NFM profiles, with three separated
post-radio preprocessing choices. Aggregate output is kept outside Git at
`/tmp/frs-analysis-data/common-voice-dev-ablation-16.json`; no audio, clip
paths, contributor fields, references, hypotheses, or per-clip scores were
saved. The ASR selector only accesses the four fields it needs and does not
retain Common Voice contributor identifiers.

WER (lower is better):

| Model | Preprocessor | Source | Ideal NFM | Mild NFM | Stress NFM |
|---|---|---:|---:|---:|---:|
| Whisper tiny.en | as-is | 9.1% | 24.6% | 24.9% | 64.0% |
| Whisper tiny.en | peak-level | 9.1% | 26.3% | 24.9% | 66.7% |
| Whisper tiny.en | guarded-energy trim | 11.4% | 25.9% | 25.9% | 72.7% |
| Vosk small en-US | as-is | 14.8% | 49.8% | 55.6% | 93.9% |
| Vosk small en-US | peak-level | 14.8% | 49.2% | 53.2% | 94.3% |
| Vosk small en-US | guarded-energy trim | 15.5% | 47.5% | 56.6% | 94.6% |
| Moonshine Tiny English | as-is | 22.9% | 47.1% | 44.8% | 78.5% |
| Moonshine Tiny English | peak-level | 25.6% | 47.1% | 46.8% | 75.4% |
| Moonshine Tiny English | guarded-energy trim | 23.9% | 49.2% | 45.1% | 78.5% |

The changes are small and inconsistent across models/conditions. This sample
does **not** support enabling peak normalization or trimming by default; keep
the post-radio `as_is` signal as the reference. It also does not justify
choosing a winner: 16 clips are too few, and the NFM levels are exploratory
assumptions rather than measured FRS channel distributions. Use a larger dev
evaluation for any decoder or front-end selection, then freeze choices before
the held-out test pass. The 16-clip Common Voice test pilot reported earlier
is exploratory and should not be mixed into a final untouched-test score.

Runtime: about 483 seconds elapsed, peak process RSS about 1.0 GiB, including
all candidate ASR runtimes. The RTFs in the JSON are host-only observations and
do not predict the Zynq-7020.
