"""Optional, independently switchable post-radio ASR preprocessing ablations.

The baseline deliberately performs no signal modification. Model documentation
does not recommend blanket denoising, loudness normalization, or external VAD;
these helpers exist to measure those hypotheses on development data, not to
silently impose them on every recognizer.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


class AudioPreprocessor(Protocol):
    """Pure mono-audio transform; implementations must preserve the sample rate."""

    name: str

    def __call__(self, samples: Sequence[float], sample_rate: int) -> list[float]: ...


def _validated(samples: Sequence[float], sample_rate: int) -> list[float]:
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    values = [float(value) for value in samples]
    if any(not math.isfinite(value) for value in values):
        raise ValueError("samples must be finite")
    return values


@dataclass(frozen=True)
class AsIs:
    """Reference path: copy the receiver output without additional DSP."""

    name: str = "as_is"

    def __call__(self, samples: Sequence[float], sample_rate: int) -> list[float]:
        return _validated(samples, sample_rate)


@dataclass(frozen=True)
class PeakLevel:
    """Peak-level ablation, with bounded gain and a target below full scale."""

    target_dbfs: float = -3.0
    max_gain_db: float = 12.0
    name: str = "peak_level"

    def __post_init__(self) -> None:
        if not math.isfinite(self.target_dbfs) or self.target_dbfs >= 0:
            raise ValueError("target_dbfs must be finite and below 0 dBFS")
        if not math.isfinite(self.max_gain_db) or self.max_gain_db < 0:
            raise ValueError("max_gain_db must be finite and non-negative")

    def __call__(self, samples: Sequence[float], sample_rate: int) -> list[float]:
        values = _validated(samples, sample_rate)
        peak = max((abs(value) for value in values), default=0.0)
        if peak <= 1e-12:
            return values
        target = 10.0 ** (self.target_dbfs / 20.0)
        max_gain = 10.0 ** (self.max_gain_db / 20.0)
        gain = min(target / peak, max_gain)
        return [value * gain for value in values]


@dataclass(frozen=True)
class GuardedEnergyTrim:
    """Experimental energy trim that retains context around detected activity.

    This is intentionally a simple ablation, not a production VAD. It finds
    frames whose RMS is within ``threshold_db`` of the loudest frame and keeps
    ``guard_ms`` on both sides so initial/final phonemes are less likely to be
    cut. Audio is returned unchanged if no activity is found.
    """

    threshold_db: float = 40.0
    frame_ms: float = 20.0
    guard_ms: float = 200.0
    name: str = "guarded_energy_trim"

    def __post_init__(self) -> None:
        if not math.isfinite(self.threshold_db) or self.threshold_db <= 0:
            raise ValueError("threshold_db must be finite and positive")
        if not math.isfinite(self.frame_ms) or self.frame_ms <= 0:
            raise ValueError("frame_ms must be finite and positive")
        if not math.isfinite(self.guard_ms) or self.guard_ms < 0:
            raise ValueError("guard_ms must be finite and non-negative")

    def __call__(self, samples: Sequence[float], sample_rate: int) -> list[float]:
        values = _validated(samples, sample_rate)
        if not values:
            return values
        frame_size = max(1, round(sample_rate * self.frame_ms / 1000.0))
        frame_rms: list[float] = []
        for start in range(0, len(values), frame_size):
            frame = values[start : start + frame_size]
            frame_rms.append(math.sqrt(sum(value * value for value in frame) / len(frame)))
        peak_rms = max(frame_rms, default=0.0)
        if peak_rms <= 1e-12:
            return values
        threshold = peak_rms * 10.0 ** (-self.threshold_db / 20.0)
        active = [index for index, rms in enumerate(frame_rms) if rms >= threshold]
        if not active:
            return values
        guard = round(sample_rate * self.guard_ms / 1000.0)
        first = max(0, active[0] * frame_size - guard)
        last = min(len(values), (active[-1] + 1) * frame_size + guard)
        return values[first:last]


DEFAULT_PREPROCESSORS: tuple[AudioPreprocessor, ...] = (
    AsIs(),
    PeakLevel(),
    GuardedEnergyTrim(),
)

