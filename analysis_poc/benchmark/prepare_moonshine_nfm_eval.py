"""Prepare a fixed, aggregate-only-compatible synthetic NFM dev subset."""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
import soundfile as sf

from analysis_poc.benchmark.prepare_moonshine_nfm_train import (
    IQ_SAMPLE_RATE,
    QUALITY_TARGETS_DB,
    _read_manifest,
)
from analysis_poc.voice_eval.voice_eval.scenarios import sample_frontend_coverage
from analysis_poc.voice_eval.voice_eval.simulation import ChannelImpairments, simulate_frs_link


def prepare(
    source_manifest: Path,
    data_root: Path,
    calibration_summary: Path,
    output_dir: Path,
    *,
    clip_count: int = 64,
    seed: int = 20261005,
) -> dict:
    """Generate one randomized NFM coverage draw per selected dev utterance."""

    if clip_count < 1:
        raise ValueError("clip_count must be positive")
    output_dir = output_dir.resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"output directory is not empty: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    calibration = json.loads(calibration_summary.read_text(encoding="utf-8"))
    snr_map = {
        float(level): float(values["iq_snr_db"])
        for level, values in calibration["channel_coverage_labels"]["iq_noise_snr_calibration"].items()
    }
    if set(snr_map) != set(QUALITY_TARGETS_DB):
        raise ValueError("calibration summary does not contain all expected training-only quality levels")

    rows = _read_manifest(source_manifest, data_root.resolve())
    if len(rows) < clip_count:
        raise ValueError(f"requested {clip_count} dev clips, only {len(rows)} available")
    rng = random.Random(seed)
    rng.shuffle(rows)
    chosen = rows[:clip_count]
    target_counts: Counter[str] = Counter()
    deviation_counts: Counter[str] = Counter()
    emphasis_counts: Counter[str] = Counter()
    manifest_rows = []
    for index, row in enumerate(chosen, 1):
        audio_path = data_root / str(row["audio"])
        audio, sr = sf.read(audio_path, dtype="float32")
        level = rng.choice(QUALITY_TARGETS_DB)
        item_seed = rng.randrange(2**31)
        config = replace(sample_frontend_coverage(item_seed).config, iq_sample_rate=IQ_SAMPLE_RATE)
        linked = simulate_frs_link(
            audio,
            audio_rate=sr,
            config=config,
            impairments=ChannelImpairments(
                snr_db=snr_map[level],
                adc_bits=12,
                seed=item_seed,
            ),
        )
        relative = output_dir.relative_to(data_root.resolve()) / "nfm" / f"dev_{index:05d}.wav"
        destination = data_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        sf.write(destination, np.asarray(linked.recovered_audio, dtype=np.float32), 16_000, subtype="PCM_16")
        manifest_rows.append({"audio": relative.as_posix(), "text": str(row["text"])})
        target_counts[str(level)] += 1
        deviation_counts[str(config.deviation_hz)] += 1
        emphasis_counts[str(config.preemphasis_us)] += 1

    manifest = output_dir / "dev_nfm.jsonl"
    with manifest.open("x", encoding="utf-8") as stream:
        for row in manifest_rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary = {
        "source_split": "Common Voice dev only; no gradient updates",
        "seed": seed,
        "clips": len(chosen),
        "coverage_label": "engineering_coverage_not_field_distribution",
        "target_audio_quality_db_counts": dict(sorted(target_counts.items())),
        "peak_deviation_hz_counts": dict(sorted(deviation_counts.items())),
        "preemphasis_us_counts": dict(sorted(emphasis_counts.items())),
        "iq_sample_rate": IQ_SAMPLE_RATE,
        "calibration_source": "training-split calibration summary only",
    }
    (output_dir / "coverage_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--calibration-summary", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--clips", type=int, default=64)
    parser.add_argument("--seed", type=int, default=20261005)
    args = parser.parse_args()
    summary = prepare(
        args.source_manifest,
        args.data_root,
        args.calibration_summary,
        args.output_dir,
        clip_count=args.clips,
        seed=args.seed,
    )
    print(json.dumps({"output_dir": str(args.output_dir.resolve()), **summary}, indent=2))


if __name__ == "__main__":
    main()
