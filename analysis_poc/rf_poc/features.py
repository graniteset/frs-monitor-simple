"""Transparent descriptors for labeled IQ clips; not a fingerprint classifier."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from collections.abc import Sequence


@dataclass(frozen=True, slots=True)
class IQTransientFeatures:
    sample_rate_hz: int
    keyup_sample: int
    noise_power: float
    steady_power: float
    onset_relative_db: float | None
    ramp_to_90_seconds: float | None
    mean_phase_rate_hz: float | None
    dc_i: float
    dc_q: float
    i_q_power_ratio_db: float | None
    ramp_profile: tuple[float, ...]

    def to_dict(self):
        return asdict(self)


def _power(samples: Sequence[complex]) -> float:
    if not samples:
        return 0.0
    return sum(abs(value) ** 2 for value in samples) / len(samples)


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _db_ratio(numerator: float, denominator: float) -> float | None:
    if numerator <= 0.0 or denominator <= 0.0:
        return None
    return 10.0 * math.log10(numerator / denominator)


def extract_iq_transient_features(
    iq: Sequence[complex],
    *,
    sample_rate_hz: int,
    keyup_sample: int,
    pretrigger_seconds: float = 0.050,
    onset_seconds: float = 0.020,
    steady_offset_seconds: float = 0.050,
    steady_duration_seconds: float = 0.050,
    ramp_bin_seconds: float = 0.0005,
) -> IQTransientFeatures:
    """Summarize pre-key-up noise, onset envelope, and steady IQ moments.

    `keyup_sample` must come from capture metadata or a validated detector. This
    function deliberately does not guess it. Phase-rate and I/Q ratios are
    diagnostic descriptors only; FM voice and the RX chain confound them.
    """
    if sample_rate_hz <= 0:
        raise ValueError("sample_rate_hz must be positive")
    if not 0 <= keyup_sample < len(iq):
        raise ValueError("keyup_sample must point inside the IQ clip")
    for name, value in (("pretrigger_seconds", pretrigger_seconds),
                        ("onset_seconds", onset_seconds),
                        ("steady_offset_seconds", steady_offset_seconds),
                        ("steady_duration_seconds", steady_duration_seconds),
                        ("ramp_bin_seconds", ramp_bin_seconds)):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")

    pre_count = max(1, round(pretrigger_seconds * sample_rate_hz))
    pre = iq[max(0, keyup_sample - pre_count):keyup_sample]
    # A capture may begin exactly at key-up. Use zero noise estimate in that
    # case rather than pretending a pretrigger measurement exists.
    noise_power = _power(pre)
    onset_count = max(1, round(onset_seconds * sample_rate_hz))
    onset = iq[keyup_sample:min(len(iq), keyup_sample + onset_count)]
    if not onset:
        raise ValueError("clip has no samples after key-up")
    steady_first = keyup_sample + round(steady_offset_seconds * sample_rate_hz)
    steady_count = max(1, round(steady_duration_seconds * sample_rate_hz))
    steady = iq[steady_first:min(len(iq), steady_first + steady_count)]
    if len(steady) < max(8, steady_count // 2):
        raise ValueError("clip is too short for the requested steady-state window")

    bin_count = max(1, round(ramp_bin_seconds * sample_rate_hz))
    profile = tuple(
        _power(onset[first:first + bin_count])
        for first in range(0, len(onset), bin_count)
        if onset[first:first + bin_count]
    )
    steady_power = _power(steady)
    baseline = _median([_power(pre[i:i + bin_count])
                        for i in range(0, len(pre), bin_count)
                        if pre[i:i + bin_count]])
    onset_relative_db = _db_ratio(steady_power, baseline) if baseline > 0 else None

    ramp_to_90 = None
    if steady_power > 0:
        for index, value in enumerate(profile):
            if value >= 0.9 * steady_power:
                ramp_to_90 = min(onset_seconds, (index + 1) * bin_count / sample_rate_hz)
                break

    phase_real = phase_imag = 0.0
    phase_pairs = 0
    for previous, current in zip(steady, steady[1:]):
        product = current * previous.conjugate()
        phase_real += product.real
        phase_imag += product.imag
        phase_pairs += 1
    mean_phase_rate = None
    if phase_pairs and (phase_real != 0.0 or phase_imag != 0.0):
        mean_phase_rate = (math.atan2(phase_imag, phase_real) / (2.0 * math.pi)
                           * sample_rate_hz)

    mean_i = sum(value.real for value in steady) / len(steady)
    mean_q = sum(value.imag for value in steady) / len(steady)
    centered_i = sum((value.real - mean_i) ** 2 for value in steady) / len(steady)
    centered_q = sum((value.imag - mean_q) ** 2 for value in steady) / len(steady)
    return IQTransientFeatures(
        sample_rate_hz=sample_rate_hz,
        keyup_sample=keyup_sample,
        noise_power=noise_power,
        steady_power=steady_power,
        onset_relative_db=onset_relative_db,
        ramp_to_90_seconds=ramp_to_90,
        mean_phase_rate_hz=mean_phase_rate,
        dc_i=mean_i,
        dc_q=mean_q,
        i_q_power_ratio_db=_db_ratio(centered_i, centered_q),
        ramp_profile=profile,
    )
