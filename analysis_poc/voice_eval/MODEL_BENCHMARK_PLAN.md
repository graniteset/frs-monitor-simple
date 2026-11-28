# Model adapter and benchmark status

The initial desktop comparison has now been implemented in
[`../benchmark/run_speech_benchmark.py`](../benchmark/run_speech_benchmark.py)
and its reproducibility/limitations are documented in
[`../benchmark/README.md`](../benchmark/README.md). A disposable environment
and licensed LibriSpeech subsets were used under `/tmp/frs-analysis-data`; no
recordings, model weights, or audio outputs are in Git. This proposal remains
the adapter and future validation protocol; measured results are reported
separately in the benchmark JSON and user-facing summary.

## Adapter boundary

The existing `SpeakerEmbedder` and `Transcriber` protocols in
`voice_eval/adapters.py` are the stable boundary. A future adapter should:

1. accept mono float samples and an explicit sample rate;
2. convert only as required by that backend, documenting any second resample;
3. return a raw embedding or transcription plus backend/model/version metadata;
4. never perform name lookup, identity resolution, network calls, or enrollment;
5. avoid changing the caller-supplied pseudonymous label.

Candidate comparison set used for the desktop pilot (verify exact package and
weight license/version again before redistribution or deployment):

| Task | Candidate family | Notes |
|---|---|---|
| ASR | Moonshine Voice Tiny English | Compared on desktop; model/runtime memory, ARMv7 support, and radio-domain accuracy remain unmeasured. |
| ASR | OpenAI Whisper `tiny.en` | Compared on desktop; CPU cost may be prohibitive on ARMv7. |
| ASR | Vosk small English model | Compared on desktop; CPU/RAM and narrowband robustness remain unmeasured. |
| Anonymous voice embeddings | SpeechBrain ECAPA-TDNN / x-vector | Compared as same/different baselines; pretrained clean-speech domain mismatch remains a major limitation. |
| Anonymous voice features | MFCC utterance-statistics baseline | Compared as a simple low-compute reference, not a modern identity model. |

These are desktop proof-of-concept comparisons, not endorsements or confirmed
compatible embedded packages. No model is selected for production.

## Benchmark protocol

- Freeze a consented, locally held corpus manifest. Each row contains a stable
  clip key, a pseudonymous speaker label supplied by the dataset owner, a
  session/group key for leakage-safe splitting, optional reference transcript,
  and the audio path. Do not derive labels from audio or resolve labels to
  outside identities.
- Split by full session/recording group before tuning thresholds. Keep one
  development partition for threshold/model decisions and a separate held-out
  partition for reported results.
- Run the same raw and FRS-prepared versions through each adapter. Record exact
  preprocessing settings, model hash/version, host CPU, wall time, warm/cold
  status, peak process RSS, and output/error status.
- ASR metrics: word error rate and character error rate, plus a small declared
  field metric for numerals/callsigns if the dataset has those labels. Report
  real-time factor and memory as well as accuracy.
- Embedding metrics: cosine-similarity same/different ROC/EER and false-match
  rate at the selected operating point; optionally report cluster ARI/NMI.
  Select thresholds on development data only. Preserve an `unknown` outcome and
  report coverage versus accuracy so short/noisy clips do not force a match.
- Do not use the synthetic speech-like fixture for model accuracy. It tests
  input rates, adapter calls, serialization, deterministic impairments, and
  pipeline plumbing only.

## Common Voice caution

Some Common Voice releases include pseudonymous `client_id` values, but they
are imperfect clip-group labels, not verified single-speaker truth. One ID
may include multiple speakers and the same contributor can have multiple IDs.
Before any use, check the terms for the exact downloaded release and confirm
that the proposed use of these labels is allowed. If used, keep IDs local and
anonymous; never try to map them to a real person or account.
