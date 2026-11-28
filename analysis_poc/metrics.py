"""Small, auditable metrics for offline model evaluation."""

from __future__ import annotations

from collections.abc import Sequence
import math


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or len(left) != len(right):
        raise ValueError("embeddings must be non-empty and have equal dimensions")
    if any(not math.isfinite(float(value)) for value in (*left, *right)):
        raise ValueError("embedding values must be finite")
    dot = sum(float(a) * float(b) for a, b in zip(left, right))
    left_norm = math.sqrt(sum(float(value) ** 2 for value in left))
    right_norm = math.sqrt(sum(float(value) ** 2 for value in right))
    if left_norm == 0.0 or right_norm == 0.0:
        raise ValueError("zero-length embeddings have undefined cosine similarity")
    return max(-1.0, min(1.0, dot / (left_norm * right_norm)))


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Token-level Levenshtein WER; punctuation/case are normalized simply."""
    ref = reference.lower().split()
    hyp = hypothesis.lower().split()
    if not ref:
        return 0.0 if not hyp else 1.0
    previous = list(range(len(hyp) + 1))
    for i, ref_word in enumerate(ref, start=1):
        current = [i]
        for j, hyp_word in enumerate(hyp, start=1):
            current.append(min(
                current[-1] + 1,
                previous[j] + 1,
                previous[j - 1] + (ref_word != hyp_word),
            ))
        previous = current
    return previous[-1] / len(ref)


def same_different_error_rates(
    pairs: Sequence[tuple[float, bool]],
    threshold: float,
) -> dict[str, float | int]:
    """Compute false accept/reject rates for fixed threshold and labeled pairs.

    The caller must select the threshold on a development split, not on its
    held-out test pairs.
    """
    if not math.isfinite(threshold) or not -1.0 <= threshold <= 1.0:
        raise ValueError("threshold must be finite and in [-1, 1]")
    same = different = false_accepts = false_rejects = 0
    for score, is_same in pairs:
        if not math.isfinite(score) or not -1.0 <= score <= 1.0:
            raise ValueError("similarity scores must be finite and in [-1, 1]")
        predicted_same = score >= threshold
        if is_same:
            same += 1
            false_rejects += not predicted_same
        else:
            different += 1
            false_accepts += predicted_same
    return {
        "same_pairs": same,
        "different_pairs": different,
        "false_accept_rate": false_accepts / different if different else 0.0,
        "false_reject_rate": false_rejects / same if same else 0.0,
    }
