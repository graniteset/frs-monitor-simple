"""Common Voice Spontaneous Speech ASR-only data access.

This module deliberately accesses only split, audio filename, duration and
transcription. It does not map ``client_id`` or demographic columns into row
objects, retain their values, or write clip-level results.
"""

from __future__ import annotations

import csv
import random
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


@dataclass(frozen=True)
class CommonVoiceASRItem:
    key: str
    audio_path: Path
    reference: str
    duration_ms: int


def select_items(
    dataset_root: Path,
    *,
    split: str,
    limit: int,
    seed: int,
    min_duration_s: float = 2.0,
    max_duration_s: float = 30.0,
) -> list[CommonVoiceASRItem]:
    """Select a deterministic, transcribed subset without reading identity fields."""

    if split not in {"train", "dev", "test"}:
        raise ValueError("split must be train, dev or test; unassigned rows are excluded")
    if limit < 1:
        raise ValueError("limit must be positive")
    if min_duration_s < 0 or max_duration_s <= min_duration_s:
        raise ValueError("require 0 <= min_duration_s < max_duration_s")

    tsv_path = dataset_root / "ss-corpus-en.tsv"
    audio_root = dataset_root / "audios"
    eligible: list[tuple[str, str, int]] = []
    # Resolve just the required columns. csv.reader avoids creating a mapping
    # containing unrelated client/demographic values for each row.
    with tsv_path.open(encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream, delimiter="\t")
        try:
            header = next(rows)
        except StopIteration as exc:
            raise ValueError(f"Common Voice metadata is empty: {tsv_path}") from exc
        columns = {name: header.index(name) for name in (
            "split", "audio_file", "duration_ms", "transcription",
        ) if name in header}
        required = {"split", "audio_file", "duration_ms", "transcription"}
        missing = required - columns.keys()
        if missing:
            raise ValueError(f"Common Voice metadata missing columns: {sorted(missing)}")
        for row in rows:
            duration_ms = int(row[columns["duration_ms"]])
            duration_s = duration_ms / 1000.0
            transcript = row[columns["transcription"]].strip()
            if row[columns["split"]] != split or not transcript:
                continue
            if not min_duration_s <= duration_s <= max_duration_s:
                continue
            eligible.append((row[columns["audio_file"]], transcript, duration_ms))

    if len(eligible) < limit:
        raise ValueError(f"requested {limit} clips but only {len(eligible)} qualify in {split}")
    selected = random.Random(seed).sample(eligible, limit)
    items: list[CommonVoiceASRItem] = []
    for index, (audio_name, transcript, duration_ms) in enumerate(selected):
        audio_path = audio_root / audio_name
        if not audio_path.is_file():
            raise FileNotFoundError(f"missing Common Voice audio file: {audio_path}")
        items.append(CommonVoiceASRItem(
            key=f"cv_{index:05d}",
            audio_path=audio_path,
            reference=transcript,
            duration_ms=duration_ms,
        ))
    return items


def decode_mp3_16k_mono(path: Path) -> np.ndarray:
    """Decode one MP3 to in-memory float32 mono at 16 kHz via local ffmpeg."""

    completed = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le",
            "-ac", "1", "-ar", "16000", "pipe:1",
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    samples = np.frombuffer(completed.stdout, dtype="<f4").copy()
    if samples.size == 0 or not np.isfinite(samples).all():
        raise ValueError(f"decoded audio is empty or non-finite: {path.name}")
    return samples
