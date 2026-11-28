"""Bounded, aggregate-only evaluation on official TidyVoiceX2 ASV trials.

This runner is intentionally verification-only. It reads the official same/
different trial lists, samples trials by class with a fixed seed, embeds the
referenced WAVs in memory, and writes only aggregate EER/AUC metrics. It never
prints or persists utterance paths, pair scores, labels, embeddings, or audio.
Do not use this corpus for ASR, speaker identification, or cross-dataset
matching.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np


@dataclass(frozen=True)
class Trial:
    left: Path
    right: Path
    same_speaker: bool


def sample_official_trials(
    lines: Iterable[str], *, data_root: Path, pairs_per_class: int, seed: int
) -> list[Trial]:
    """Reservoir-sample official targets and non-targets without retaining all rows."""
    if pairs_per_class < 1:
        raise ValueError("pairs_per_class must be positive")

    root = data_root.resolve(strict=True)
    reservoirs: dict[bool, list[tuple[str, str]]] = {True: [], False: []}
    seen = {True: 0, False: 0}
    rng = random.Random(seed)

    for line in lines:
        fields = line.split()
        if len(fields) != 3:
            raise ValueError("official trial rows must have three fields")
        left_rel, right_rel, label = fields
        if label not in {"target", "nontarget"}:
            raise ValueError("unexpected official trial label")
        same = label == "target"
        seen[same] += 1
        bucket = reservoirs[same]
        item = (left_rel, right_rel)
        if len(bucket) < pairs_per_class:
            bucket.append(item)
        else:
            slot = rng.randrange(seen[same])
            if slot < pairs_per_class:
                bucket[slot] = item

    if not reservoirs[True] or not reservoirs[False]:
        raise ValueError("official trial list must contain targets and non-targets")

    trials: list[Trial] = []
    for same, pairs in reservoirs.items():
        for left_rel, right_rel in pairs:
            paths = []
            for relative in (left_rel, right_rel):
                candidate = (root / relative).resolve()
                if not candidate.is_relative_to(root) or not candidate.is_file():
                    raise ValueError("trial reference is outside data root or not a file")
                paths.append(candidate)
            trials.append(Trial(paths[0], paths[1], same))
    random.Random(seed).shuffle(trials)
    return trials


def aggregate_metrics(scores: Sequence[float], labels: Sequence[bool]) -> dict[str, float | int]:
    """Calculate EER and ROC AUC in memory; return aggregate scalars only."""
    score_array = np.asarray(scores, dtype=np.float64)
    label_array = np.asarray(labels, dtype=bool)
    positives = int(label_array.sum())
    negatives = int((~label_array).sum())
    if positives == 0 or negatives == 0 or score_array.size != label_array.size:
        raise ValueError("metrics require paired scores from both trial classes")

    order = np.argsort(-score_array, kind="stable")
    ordered_labels = label_array[order]
    tp = np.cumsum(ordered_labels, dtype=np.int64)
    fp = np.cumsum(~ordered_labels, dtype=np.int64)
    # Evaluate at each distinct score, preserving tied-score groups.
    ends = np.r_[np.flatnonzero(np.diff(score_array[order])) , len(order) - 1]
    tpr = np.r_[0.0, tp[ends] / positives]
    fpr = np.r_[0.0, fp[ends] / negatives]
    fnr = 1.0 - tpr
    crossing = int(np.argmin(np.abs(fpr - fnr)))
    eer = float((fpr[crossing] + fnr[crossing]) / 2.0)
    auc = float(np.trapezoid(tpr, fpr))
    return {"trial_count": int(score_array.size), "target_count": positives,
            "nontarget_count": negatives, "eer": eer, "roc_auc": auc}


class SpeechBrainEmbedder:
    def __init__(self, model_id: str, cache_dir: Path):
        from speechbrain.inference.speaker import EncoderClassifier

        self.model_id = model_id
        self.model = EncoderClassifier.from_hparams(
            source=model_id,
            savedir=str(cache_dir),
            run_opts={"device": "cpu"},
        )

    def embed(self, samples: np.ndarray) -> np.ndarray:
        import torch

        with torch.inference_mode():
            vector = self.model.encode_batch(torch.from_numpy(samples).float().unsqueeze(0))
        result = vector[0, 0].detach().cpu().numpy().astype(np.float32, copy=True)
        return result / max(float(np.linalg.norm(result)), 1e-12)


def _read_mono_16k(path: Path) -> np.ndarray:
    import soundfile as sf
    from scipy.signal import resample_poly
    from math import gcd

    samples, rate = sf.read(path, dtype="float32", always_2d=True)
    mono = samples.mean(axis=1)
    if rate != 16_000:
        common = gcd(rate, 16_000)
        mono = resample_poly(mono, 16_000 // common, rate // common).astype(np.float32)
    if mono.size < 1600:
        raise ValueError("an official trial refers to an audio clip shorter than 0.1 s")
    return np.ascontiguousarray(mono, dtype=np.float32)


def evaluate_trials(trials: Sequence[Trial], model_id: str, cache_dir: Path) -> dict[str, float | int]:
    embedder = SpeechBrainEmbedder(model_id, cache_dir)
    embeddings: dict[Path, np.ndarray] = {}
    scores: list[float] = []
    labels: list[bool] = []

    def get_embedding(path: Path) -> np.ndarray:
        if path not in embeddings:
            embeddings[path] = embedder.embed(_read_mono_16k(path))
        return embeddings[path]

    try:
        for trial in trials:
            left = get_embedding(trial.left)
            right = get_embedding(trial.right)
            scores.append(float(np.dot(left, right)))
            labels.append(trial.same_speaker)
        return aggregate_metrics(scores, labels) | {"unique_audio_clips": len(embeddings)}
    finally:
        # Drop all per-utterance vectors before the next model; process exit
        # releases decoded waveforms and the in-memory pair scores as well.
        embeddings.clear()
        scores.clear()
        labels.clear()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--trials-dir", type=Path, required=True,
                        help="Directory containing official tv26_eval-A.txt and -U.txt")
    parser.add_argument("--model-cache", type=Path, required=True)
    parser.add_argument("--hf-home", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True,
                        help="Aggregate-only JSON outside the repository")
    parser.add_argument("--pairs-per-class", type=int, default=500,
                        help="Uniform reservoir sample per class per official list")
    parser.add_argument("--seed", type=int, default=20261004)
    args = parser.parse_args()
    os.environ["HF_HOME"] = str(args.hf_home)
    os.environ["HF_HUB_OFFLINE"] = "1"

    reports: dict[str, dict[str, dict[str, float | int]]] = {}
    model_specs = {
        "ecapa_tdnn_voxceleb_pretrained": "speechbrain/spkrec-ecapa-voxceleb",
        "xvector_tdnn_voxceleb_pretrained": "speechbrain/spkrec-xvect-voxceleb",
    }
    for list_name in ("tv26_eval-A.txt", "tv26_eval-U.txt"):
        path = args.trials_dir / list_name
        with path.open(encoding="utf-8") as source:
            trials = sample_official_trials(
                source, data_root=args.data_root,
                pairs_per_class=args.pairs_per_class,
                seed=args.seed + (0 if list_name.endswith("-A.txt") else 1),
            )
        list_results: dict[str, dict[str, float | int]] = {}
        for name, model_id in model_specs.items():
            started = time.monotonic()
            metrics = evaluate_trials(trials, model_id, args.model_cache / name)
            metrics["elapsed_seconds"] = round(time.monotonic() - started, 2)
            list_results[name] = metrics
            print(f"Completed {name} on {list_results[name]['trial_count']} official trials", flush=True)
        reports[list_name] = list_results
        del trials

    output = {
        "dataset": "TidyVoiceX2_ASV",
        "task": "official within-dataset speaker verification only",
        "trial_sampling": "uniform reservoir sample, balanced by official target label",
        "pairs_per_class_per_list": args.pairs_per_class,
        "seed": args.seed,
        "models": "public pretrained SpeechBrain ECAPA-TDNN and x-vector VoxCeleb checkpoints; no fine-tuning",
        "retention": "aggregate metrics only; no paths, clips, labels, pair scores, embeddings, or key persisted",
        "results": reports,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    os.chmod(args.output, 0o600)
    print(f"Saved aggregate-only report: {args.output}")


if __name__ == "__main__":
    main()
