"""Build a Common Voice train-only clean/NFM LoRA manifest under /tmp.

This is a reproducible engineering-coverage augmentation, not a measured model
of typical FRS propagation. It uses randomized legal front-end settings and
seeded IQ AWGN calibrated approximately against output-audio error targets.
No Common Voice test data or contributor fields are read.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
import soundfile as sf

from analysis_poc.voice_eval.voice_eval.scenarios import sample_frontend_coverage
from analysis_poc.voice_eval.voice_eval.simulation import (
    ChannelImpairments,
    calibrate_iq_snr_for_output_sinad,
    simulate_frs_link,
)


QUALITY_TARGETS_DB = (20.0, 17.0, 14.0)
IQ_SAMPLE_RATE = 50_000  # 4x 12.5-kHz audio-rate test path


def _read_manifest(path: Path, data_root: Path) -> list[dict[str, str | float]]:
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if set(row) != {"audio", "text"}:
            raise ValueError(f"{path}:{line_number}: expected only audio and text fields")
        audio = (data_root / row["audio"]).resolve()
        if not audio.is_relative_to(data_root.resolve()) or not audio.is_file():
            raise ValueError(f"invalid training audio path in {path}:{line_number}")
        info = sf.info(audio)
        if info.samplerate != 16_000 or info.channels != 1:
            raise ValueError(f"expected mono 16-kHz audio: {audio}")
        rows.append({"audio": row["audio"], "text": row["text"], "seconds": info.duration})
    return rows


def _take_hours(rows: list[dict], hours: float) -> tuple[list[dict], float]:
    chosen, total = [], 0.0
    for row in rows:
        if total >= hours * 3600.0:
            break
        chosen.append(row)
        total += float(row["seconds"])
    if total + 1e-6 < hours * 3600.0:
        raise ValueError(f"not enough eligible clips: requested {hours:.2f} h, found {total / 3600:.2f} h")
    return chosen, total


def prepare(
    source_manifest: Path,
    data_root: Path,
    output_dir: Path,
    *,
    train_audio_hours: float = 0.5,
    internal_validation_hours: float = 0.25,
    seed: int = 20261004,
) -> dict:
    """Pair clean/NFM versions for train items, then append disjoint clean validation."""

    if train_audio_hours <= 0 or internal_validation_hours <= 0:
        raise ValueError("train and internal-validation hours must be positive")
    output_dir = output_dir.resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"output directory is not empty: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    rows = _read_manifest(source_manifest, data_root.resolve())
    rng.shuffle(rows)
    train_rows, train_source_seconds = _take_hours(rows, train_audio_hours)
    remaining = rows[len(train_rows):]
    validation_rows, validation_seconds = _take_hours(remaining, internal_validation_hours)

    calibration_row = train_rows[0]
    calibration_audio, sample_rate = sf.read(
        data_root / str(calibration_row["audio"]), dtype="float32"
    )
    calibration_audio = calibration_audio[: min(len(calibration_audio), sample_rate * 5)]
    reference_config = replace(
        sample_frontend_coverage(seed).config,
        iq_sample_rate=IQ_SAMPLE_RATE,
        deviation_hz=2_500.0,
        preemphasis_us=300.0,
        voice_low_hz=300.0,
        voice_high_hz=3_000.0,
    )
    calibration_map: dict[float, float] = {}
    calibration_results: dict[str, dict] = {}
    for target_db in QUALITY_TARGETS_DB:
        result = calibrate_iq_snr_for_output_sinad(
            calibration_audio,
            target_sinad_db=target_db,
            audio_rate=sample_rate,
            config=reference_config,
            seed=seed,
            tolerance_db=1.5,
            max_iterations=12,
        )
        calibration_map[target_db] = result.iq_snr_db
        calibration_results[str(target_db)] = {
            "iq_snr_db": result.iq_snr_db,
            "measured_simulation_audio_quality_db": result.measured_output_sinad_db,
            "iterations": result.iterations,
        }

    rng.shuffle(train_rows)
    target_counts: Counter[str] = Counter()
    deviation_counts: Counter[str] = Counter()
    emphasis_counts: Counter[str] = Counter()
    train_manifest_rows: list[dict[str, str]] = []
    radio_dir = output_dir / "nfm"
    radio_dir.mkdir(parents=True, exist_ok=True)
    for index, row in enumerate(train_rows, 1):
        clean_path = data_root / str(row["audio"])
        audio, sr = sf.read(clean_path, dtype="float32")
        target_db = rng.choice(QUALITY_TARGETS_DB)
        item_seed = rng.randrange(2**31)
        sampled = sample_frontend_coverage(item_seed)
        config = replace(sampled.config, iq_sample_rate=IQ_SAMPLE_RATE)
        impairments = ChannelImpairments(
            snr_db=calibration_map[target_db],
            adc_bits=12,
            seed=item_seed,
        )
        linked = simulate_frs_link(
            audio,
            audio_rate=sr,
            config=config,
            impairments=impairments,
        )
        nfm_rel = output_dir.relative_to(data_root.resolve()) / "nfm" / f"clip_{index:06d}.wav"
        destination = data_root.resolve() / nfm_rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        sf.write(destination, np.asarray(linked.recovered_audio, dtype=np.float32), 16_000, subtype="PCM_16")
        transcript = str(row["text"])
        clean_rel = Path(str(row["audio"]))
        # Keep source/augmented partners adjacent so the trainer's tail holdout
        # cannot put a clean clip in train and its radio version in validation.
        train_manifest_rows.extend((
            {"audio": clean_rel.as_posix(), "text": transcript},
            {"audio": nfm_rel.as_posix(), "text": transcript},
        ))
        target_counts[str(target_db)] += 1
        deviation_counts[str(config.deviation_hz)] += 1
        emphasis_counts[str(config.preemphasis_us)] += 1

    # Unique source clips, not the clean/augmented training items, are held out
    # from gradient updates for the trainer's early-stopping loss.
    train_manifest_rows.extend(
        {"audio": str(row["audio"]), "text": str(row["text"])}
        for row in validation_rows
    )
    manifest = output_dir / "train_nfm.jsonl"
    with manifest.open("x", encoding="utf-8") as stream:
        for row in train_manifest_rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = {
        "seed": seed,
        "source_split": "Common Voice train only",
        "unique_clean_train_hours": round(train_source_seconds / 3600, 4),
        "clean_internal_validation_hours": round(validation_seconds / 3600, 4),
        "paired_train_examples": len(train_rows) * 2,
        "internal_validation_examples": len(validation_rows),
        "channel_coverage_labels": {
            "class": "engineering_coverage_not_field_distribution",
            "target_audio_quality_db_counts": dict(sorted(target_counts.items())),
            "peak_deviation_hz_counts": dict(sorted(deviation_counts.items())),
            "preemphasis_us_counts": dict(sorted(emphasis_counts.items())),
            "iq_sample_rate": IQ_SAMPLE_RATE,
            "iq_noise_snr_calibration": calibration_results,
            "excluded_effects": ["multipath", "co-channel interference", "key-up ramp", "receiver-specific response"],
        },
    }
    (output_dir / "coverage_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--train-audio-hours", type=float, default=0.5)
    parser.add_argument("--internal-validation-hours", type=float, default=0.25)
    parser.add_argument("--seed", type=int, default=20261004)
    args = parser.parse_args()
    summary = prepare(
        args.source_manifest,
        args.data_root,
        args.output_dir,
        train_audio_hours=args.train_audio_hours,
        internal_validation_hours=args.internal_validation_hours,
        seed=args.seed,
    )
    print(json.dumps({
        "output_dir": str(args.output_dir.resolve()),
        "manifest": str((args.output_dir / "train_nfm.jsonl").resolve()),
        **summary,
    }, indent=2))


if __name__ == "__main__":
    main()
