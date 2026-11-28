"""Run aggregate-only Common Voice ASR checks over synthetic NFM audio.

Run from the repository root with the isolated POC venv and local model cache.
The report contains aggregate metrics only; no sample audio, paths, transcript,
or contributor/speaker labels are written.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import resource
import time
from pathlib import Path

from analysis_poc.benchmark.common_voice_asr import decode_mp3_16k_mono, select_items
from analysis_poc.benchmark.run_speech_benchmark import (
    Clip,
    _make_conditioned_audio,
    _run_asr_models,
)
from analysis_poc.voice_eval.voice_eval.preprocessing import DEFAULT_PREPROCESSORS, AudioPreprocessor, AsIs


def main() -> None:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-root",
        type=Path,
        default=Path("/tmp/frs-analysis-data/mozilla/sps-corpus-5.0-2026-09-11-en"),
    )
    parser.add_argument("--model-root", type=Path, default=Path("/tmp/frs-analysis-data"))
    parser.add_argument("--split", choices=("train", "dev", "test"), default="dev")
    parser.add_argument("--clips", type=int, default=16)
    parser.add_argument("--seed", type=int, default=20261004)
    parser.add_argument("--min-duration", type=float, default=2.0)
    parser.add_argument("--max-duration", type=float, default=30.0)
    parser.add_argument(
        "--preprocessing",
        choices=("as_is", "peak_level", "guarded_energy_trim", "all"),
        default="as_is",
        help="Use dev for selecting a variant; test is for frozen-model evaluation.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("/tmp/frs-analysis-data/common-voice-asr-results.json"),
    )
    args = parser.parse_args()

    items = select_items(
        args.dataset_root,
        split=args.split,
        limit=args.clips,
        seed=args.seed,
        min_duration_s=args.min_duration,
        max_duration_s=args.max_duration,
    )
    clips: list[Clip] = []
    for item in items:
        clips.append(Clip(
            key=item.key,
            speaker="",  # This ASR-only flow neither reads nor uses speaker labels.
            chapter="",
            samples=decode_mp3_16k_mono(item.audio_path),
            transcript=item.reference,
        ))

    if args.preprocessing == "all":
        preprocessors: tuple[AudioPreprocessor, ...] = DEFAULT_PREPROCESSORS
    else:
        preprocessors = tuple(
            preprocessor for preprocessor in DEFAULT_PREPROCESSORS
            if preprocessor.name == args.preprocessing
        )
    print(f"Preparing synthetic NFM audio for {len(clips)} clips from {args.split} split.", flush=True)
    conditioned = _make_conditioned_audio(clips, seed=args.seed)
    asr = _run_asr_models(
        args.model_root,
        clips,
        conditioned,
        ["source_clean", "nfm_ideal", "nfm_mild", "nfm_stress"],
        preprocessors=preprocessors,
    )
    report = {
        "schema_version": 1,
        "dataset": "Mozilla Common Voice Spontaneous Speech 5.0 English",
        "task": "ASR only; no contributor or speaker fields loaded",
        "split": args.split,
        "selection": {
            "clips": len(clips),
            "seed": args.seed,
            "min_duration_seconds": args.min_duration,
            "max_duration_seconds": args.max_duration,
        },
        "preprocessing_variants": [item.name for item in preprocessors],
        "nfm_condition_names": ["source_clean", "nfm_ideal", "nfm_mild", "nfm_stress"],
        "asr_aggregate": asr,
        "runtime_versions": {
            name: importlib.metadata.version(name)
            for name in ("torch", "openai-whisper", "vosk", "moonshine-voice", "numpy", "scipy")
        },
        "peak_process_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "wall_seconds": round(time.perf_counter() - started, 3),
        "retention": "aggregate metrics only; clip audio/references/hypotheses and paths not serialized",
        "limits": [
            "Synthetic mild/stress conditions are exploratory assumptions, not measured FRS field distributions.",
            "No settings should be selected from test-split scores; use dev for tuning.",
            "An ASR report does not establish speaker-independent generalization or Zynq throughput.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(args.output),
        "clip_count": len(clips),
        "aggregate_rows": len(asr),
        "preprocessing_variants": len(preprocessors),
        "condition_count": 4,
    }, indent=2))


if __name__ == "__main__":
    main()
