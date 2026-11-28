"""Small dependency-free signal metrics for simulated link checks."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class AudioMetrics:
    rms: float
    correlation: float
    best_fit_snr_db: float
    best_fit_gain: float
    compared_samples: int


def audio_metrics(reference: Sequence[float], estimate: Sequence[float], *, margin_samples: int = 0) -> AudioMetrics:
    """Compare aligned clips after best-fit gain and DC offset removal.

    This metric is useful for link-path regression, not perceptual quality or
    ASR/speaker scoring. The optional margin excludes FIR/startup edges.
    """
    if len(reference) != len(estimate):
        raise ValueError("reference and estimate lengths must match")
    if margin_samples < 0 or 2 * margin_samples >= len(reference):
        raise ValueError("margin_samples leaves no comparison samples")
    ref = [float(x) for x in reference[margin_samples : len(reference) - margin_samples if margin_samples else None]]
    est = [float(x) for x in estimate[margin_samples : len(estimate) - margin_samples if margin_samples else None]]
    if not ref:
        raise ValueError("at least one comparison sample is required")
    ref_mean = sum(ref) / len(ref)
    est_mean = sum(est) / len(est)
    ref_centered = [x - ref_mean for x in ref]
    est_centered = [x - est_mean for x in est]
    ref_power = sum(x * x for x in ref_centered)
    est_power = sum(x * x for x in est_centered)
    cross = sum(x * y for x, y in zip(ref_centered, est_centered))
    gain = cross / est_power if est_power > 1e-24 else 0.0
    residual = [x - gain * y for x, y in zip(ref_centered, est_centered)]
    noise_power = sum(x * x for x in residual)
    correlation = cross / math.sqrt(ref_power * est_power) if ref_power > 0 and est_power > 0 else 0.0
    snr = math.inf if noise_power <= 1e-24 else 10.0 * math.log10(max(ref_power, 1e-24) / noise_power)
    return AudioMetrics(
        rms=math.sqrt(ref_power / len(ref)),
        correlation=correlation,
        best_fit_snr_db=snr,
        best_fit_gain=gain,
        compared_samples=len(ref),
    )
