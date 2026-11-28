"""Prepare private, split-separated Common Voice manifests for Moonshine LoRA.

The output defaults to /tmp and contains decoded audio plus transcript text for
training only. This ASR preparation path never reads contributor or demographic
columns, and it deliberately excludes Common Voice's test split.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import subprocess
from collections import Counter
from pathlib import Path


REQUIRED_COLUMNS = ("split", "audio_file", "duration_ms", "transcription")
ALLOWED_SPLITS = ("train", "dev")


def _iter_asr_rows(tsv_path: Path, min_duration_s: float, max_duration_s: float):
    """Yield only split, audio filename and transcript for supported durations."""

    with tsv_path.open(encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream, delimiter="\t")
        try:
            header = next(rows)
        except StopIteration as exc:
            raise ValueError(f"Common Voice metadata is empty: {tsv_path}") from exc
        columns = {
            name: header.index(name)
            for name in REQUIRED_COLUMNS
            if name in header
        }
        missing = set(REQUIRED_COLUMNS) - columns.keys()
        if missing:
            raise ValueError(f"Common Voice metadata missing columns: {sorted(missing)}")
        for row in rows:
            split = row[columns["split"]]
            if split not in ALLOWED_SPLITS:
                continue
            duration_s = int(row[columns["duration_ms"]]) / 1000.0
            if not min_duration_s <= duration_s <= max_duration_s:
                continue
            transcript = row[columns["transcription"]].strip()
            if transcript:
                yield split, row[columns["audio_file"]], transcript


def _decode_to_wav(source: Path, destination: Path) -> None:
    """Decode one MP3 to the 16-kHz mono PCM format expected by the trainer."""

    destination.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-n", "-v", "error", "-i", str(source),
            "-map_metadata", "-1", "-ac", "1", "-ar", "16000",
            "-c:a", "pcm_s16le", str(destination),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    if not destination.is_file() or destination.stat().st_size <= 44:
        raise RuntimeError(f"ffmpeg did not produce audio: {destination}")


def prepare(
    dataset_root: Path,
    output_dir: Path,
    limit_per_split: int | None = None,
    seed: int = 20261004,
    min_duration_s: float = 2.0,
    max_duration_s: float = 18.0,
) -> dict:
    """Create train/dev JSONL manifests and decoded WAVs; never consume test."""

    if limit_per_split is not None and limit_per_split < 1:
        raise ValueError("limit_per_split must be positive")
    if min_duration_s < 0 or max_duration_s <= min_duration_s:
        raise ValueError("require 0 <= min_duration_s < max_duration_s")
    tsv_path = dataset_root / "ss-corpus-en.tsv"
    source_root = (dataset_root / "audios").resolve()
    output_dir = output_dir.resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(
            f"output directory is not empty: {output_dir}; choose a new directory"
        )
    output_dir.mkdir(parents=True, exist_ok=True)

    rows_by_split: dict[str, list[tuple[str, str]]] = {split: [] for split in ALLOWED_SPLITS}
    for split, audio_name, text in _iter_asr_rows(tsv_path, min_duration_s, max_duration_s):
        rows_by_split[split].append((audio_name, text))
    random.Random(seed).shuffle(rows_by_split["train"])

    counts: Counter[str] = Counter()
    transcripts: dict[str, list[dict[str, str]]] = {split: [] for split in ALLOWED_SPLITS}
    for split in ALLOWED_SPLITS:
        for audio_name, text in rows_by_split[split]:
            if limit_per_split is not None and counts[split] >= limit_per_split:
                break
            source = (source_root / audio_name).resolve()
            if not source.is_relative_to(source_root):
                raise ValueError(f"audio path escapes dataset audio directory: {audio_name}")
            if not source.is_file():
                raise FileNotFoundError(f"missing Common Voice audio: {source}")
            counts[split] += 1
            wave_rel = Path(split) / f"clip_{counts[split]:06d}.wav"
            _decode_to_wav(source, output_dir / wave_rel)
            transcripts[split].append({"audio": wave_rel.as_posix(), "text": text})

    result: dict[str, dict[str, int]] = {}
    for split in ALLOWED_SPLITS:
        manifest = output_dir / f"{split}.jsonl"
        with manifest.open("x", encoding="utf-8") as stream:
            for row in transcripts[split]:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        result[split] = {"clips": counts[split]}
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-root",
        type=Path,
        default=Path("/tmp/frs-analysis-data/mozilla/sps-corpus-5.0-2026-09-11-en"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("/tmp/frs-analysis-data/moonshine-cv-asr-train-dev"),
    )
    parser.add_argument(
        "--limit-per-split",
        type=int,
        help="optional small smoke-test cap; omit to prepare all train and dev clips",
    )
    parser.add_argument("--seed", type=int, default=20261004)
    parser.add_argument("--min-duration", type=float, default=2.0)
    parser.add_argument("--max-duration", type=float, default=18.0)
    args = parser.parse_args()
    counts = prepare(
        args.dataset_root,
        args.output_dir,
        args.limit_per_split,
        args.seed,
        args.min_duration,
        args.max_duration,
    )
    print(json.dumps({
        "output_dir": str(args.output_dir.resolve()),
        "splits": counts,
        "test_split_used": False,
        "train_order_seed": args.seed,
        "duration_seconds": [args.min_duration, args.max_duration],
        "retained_fields": ["relative audio path", "transcript"],
    }, indent=2))


if __name__ == "__main__":
    main()
