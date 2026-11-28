"""Deterministic, configurable narrowband-FM audio link simulation.

The model is deliberately an educational baseband approximation, not a
complete FRS transmitter/receiver or propagation simulator. It implements a
real phase-integrator FM modulator and quadrature-discriminator demodulator,
with configurable impairment injection for repeatable desktop experiments.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

from .audio import FRS_AUDIO_RATE, bandlimit_frs, resample_audio
from .metrics import audio_metrics


@dataclass(frozen=True)
class ChannelImpairments:
    """Impairments applied to complex baseband IQ after ideal FM modulation."""

    snr_db: float | None = None
    frequency_offset_hz: float = 0.0
    iq_q_gain_db: float = 0.0
    iq_q_phase_error_deg: float = 0.0
    phase_jitter_std_deg: float = 0.0
    attack_time_s: float = 0.0
    echo_delay_s: float = 0.0
    echo_level_db: float | None = None
    echo_phase_deg: float = 31.0
    slow_fade_depth: float = 0.0
    slow_fade_rate_hz: float = 1.0
    adc_bits: int | None = None
    seed: int = 1

    def validate(self) -> None:
        for name in (
            "frequency_offset_hz", "iq_q_gain_db", "iq_q_phase_error_deg",
            "phase_jitter_std_deg", "attack_time_s", "echo_delay_s", "echo_phase_deg",
            "slow_fade_depth", "slow_fade_rate_hz",
        ):
            if not math.isfinite(float(getattr(self, name))):
                raise ValueError(f"{name} must be finite")
        if self.snr_db is not None and not math.isfinite(self.snr_db):
            raise ValueError("snr_db must be finite when supplied")
        if self.snr_db is not None and not -100.0 <= self.snr_db <= 120.0:
            raise ValueError("snr_db must be in the supported range [-100, 120]")
        if self.echo_level_db is not None and not math.isfinite(self.echo_level_db):
            raise ValueError("echo_level_db must be finite when supplied")
        if self.phase_jitter_std_deg < 0 or self.attack_time_s < 0 or self.echo_delay_s < 0:
            raise ValueError("jitter and time impairment values cannot be negative")
        if not 0.0 <= self.slow_fade_depth <= 1.0 or self.slow_fade_rate_hz < 0:
            raise ValueError("slow fading requires depth in [0, 1] and non-negative rate")
        if self.adc_bits is not None and not 2 <= self.adc_bits <= 24:
            raise ValueError("adc_bits must be between 2 and 24")
        if self.echo_level_db is not None and self.echo_delay_s <= 0:
            raise ValueError("echo_delay_s must be positive when echo_level_db is set")


@dataclass(frozen=True)
class FMChannelConfig:
    iq_sample_rate: int = 250_000
    audio_sample_rate: int = FRS_AUDIO_RATE
    deviation_hz: float = 2_500.0
    preemphasis_us: float = 300.0
    voice_low_hz: float = 300.0
    voice_high_hz: float = 3_000.0
    filter_taps: int = 401

    def validate(self) -> None:
        if self.iq_sample_rate <= 0 or self.audio_sample_rate <= 0:
            raise ValueError("sample rates must be positive")
        if not math.isfinite(self.deviation_hz) or self.deviation_hz <= 0:
            raise ValueError("deviation_hz must be finite and positive")
        if self.deviation_hz >= self.iq_sample_rate / 2:
            raise ValueError("deviation must be below IQ Nyquist")
        if self.iq_sample_rate <= 2 * self.voice_high_hz:
            raise ValueError("IQ sample rate must be above twice voice_high_hz")
        if not math.isfinite(self.preemphasis_us) or self.preemphasis_us < 0:
            raise ValueError("preemphasis_us must be finite and non-negative")
        if self.filter_taps < 7 or self.filter_taps % 2 == 0:
            raise ValueError("filter_taps must be odd and at least 7")


@dataclass(frozen=True)
class FMChannelResult:
    audio_rate: int
    iq_rate: int
    source_audio: tuple[float, ...]
    tx_audio: tuple[float, ...]
    tx_preemphasized: tuple[float, ...]
    ideal_iq: tuple[complex, ...]
    received_iq: tuple[complex, ...]
    recovered_audio: tuple[float, ...]
    peak_deviation_hz: float
    impairments: ChannelImpairments


def _validate_samples(samples: Sequence[float], sample_rate: int) -> None:
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    if any(not math.isfinite(float(value)) for value in samples):
        raise ValueError("audio samples must all be finite")


def preemphasize(samples: Sequence[float], sample_rate: int, tau_us: float = 300.0) -> list[float]:
    """Apply a 6 dB/octave finite-difference pre-emphasis approximation."""
    _validate_samples(samples, sample_rate)
    if tau_us < 0 or not math.isfinite(tau_us):
        raise ValueError("tau_us must be finite and non-negative")
    k = tau_us * 1e-6 * sample_rate
    previous = 0.0
    result = []
    for value in samples:
        current = float(value)
        result.append((1.0 + k) * current - k * previous)
        previous = current
    return result


def deemphasize(samples: Sequence[float], sample_rate: int, tau_us: float = 300.0) -> list[float]:
    """Apply the stable inverse of :func:`preemphasize`."""
    _validate_samples(samples, sample_rate)
    if tau_us < 0 or not math.isfinite(tau_us):
        raise ValueError("tau_us must be finite and non-negative")
    k = tau_us * 1e-6 * sample_rate
    previous = 0.0
    result = []
    for value in samples:
        current = (float(value) + k * previous) / (1.0 + k)
        result.append(current)
        previous = current
    return result


def fm_modulate(samples: Sequence[float], sample_rate: int, deviation_hz: float) -> list[complex]:
    """Generate unit-amplitude complex baseband FM using phase integration."""
    _validate_samples(samples, sample_rate)
    if deviation_hz <= 0 or not math.isfinite(deviation_hz):
        raise ValueError("deviation_hz must be finite and positive")
    phase = 0.0
    result = []
    phase_step_scale = 2.0 * math.pi * deviation_hz / sample_rate
    for value in samples:
        result.append(complex(math.cos(phase), math.sin(phase)))
        phase += phase_step_scale * float(value)
        # Bound phase without changing its trigonometric value.
        if phase > math.pi or phase < -math.pi:
            phase = math.remainder(phase, 2.0 * math.pi)
    return result


def fm_demodulate(iq: Sequence[complex], sample_rate: int, deviation_hz: float) -> list[float]:
    """Recover normalized instantaneous frequency with a quadrature discriminator."""
    if sample_rate <= 0 or deviation_hz <= 0 or not math.isfinite(deviation_hz):
        raise ValueError("sample_rate and deviation_hz must be positive")
    if any(not (math.isfinite(z.real) and math.isfinite(z.imag)) for z in iq):
        raise ValueError("IQ samples must be finite")
    if len(iq) < 2:
        return []
    scale = sample_rate / (2.0 * math.pi * deviation_hz)
    output = []
    previous = iq[0]
    for current in iq[1:]:
        product = current * previous.conjugate()
        output.append(math.atan2(product.imag, product.real) * scale)
        previous = current
    return output


def apply_impairments(
    iq: Sequence[complex],
    sample_rate: int,
    impairments: ChannelImpairments,
) -> list[complex]:
    """Apply seeded AWGN, carrier offset, IQ mismatch, jitter, attack, and echo."""
    impairments.validate()
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    if len(iq) == 0:
        return []
    rng = random.Random(impairments.seed)
    iq_gain = 10.0 ** (impairments.iq_q_gain_db / 20.0)
    iq_phase = math.radians(impairments.iq_q_phase_error_deg)
    jitter_std = math.radians(impairments.phase_jitter_std_deg)
    echo_delay_samples = impairments.echo_delay_s * sample_rate
    if impairments.echo_level_db is not None and echo_delay_samples <= 0:
        raise ValueError("echo_delay_s must be positive when echo_level_db is set")
    echo_gain = 0.0 if impairments.echo_level_db is None else 10.0 ** (impairments.echo_level_db / 20.0)
    signal_power = sum(abs(z) ** 2 for z in iq) / len(iq)
    noise_power = 0.0 if impairments.snr_db is None else signal_power / (10.0 ** (impairments.snr_db / 10.0))
    noise_std = math.sqrt(noise_power / 2.0)
    cfo_step = 2.0 * math.pi * impairments.frequency_offset_hz / sample_rate
    phase = 0.0
    fade_phase = 2.0 * math.pi * rng.random()
    result: list[complex] = []

    for index, sample in enumerate(iq):
        real = sample.real
        imag = sample.imag
        # Q-channel gain and phase error represented as a simple 2x2 mismatch.
        q_real = iq_gain * imag * math.sin(iq_phase)
        q_imag = iq_gain * imag * math.cos(iq_phase)
        mismatched = complex(real - q_real, q_imag)
        elapsed = index / sample_rate
        if impairments.attack_time_s > 0:
            ramp = min(1.0, elapsed / impairments.attack_time_s)
            envelope = math.sin(0.5 * math.pi * ramp) ** 2
        else:
            envelope = 1.0
        if impairments.slow_fade_depth:
            fade = 0.5 * (1.0 - math.cos(2.0 * math.pi * impairments.slow_fade_rate_hz * elapsed + fade_phase))
            envelope *= 1.0 - impairments.slow_fade_depth * fade
        if echo_gain and index >= math.floor(echo_delay_samples):
            echo_phase = math.radians(impairments.echo_phase_deg)
            delayed = _lagrange_delayed_sample(iq, index, echo_delay_samples)
            delayed_phase = phase - cfo_step * echo_delay_samples + echo_phase
            delayed_reflection = complex(delayed.real, delayed.imag) * complex(
                math.cos(delayed_phase), math.sin(delayed_phase)
            )
            mismatched += echo_gain * delayed_reflection
        jitter = rng.gauss(0.0, jitter_std) if jitter_std else 0.0
        rotation = phase + jitter
        impaired = mismatched * envelope * complex(math.cos(rotation), math.sin(rotation))
        if noise_std:
            impaired += complex(rng.gauss(0.0, noise_std), rng.gauss(0.0, noise_std))
        if impairments.adc_bits is not None:
            quantum = float(1 << (impairments.adc_bits - 1))
            max_code = quantum - 1.0
            i_code = max(-quantum, min(max_code, round(impaired.real * quantum)))
            q_code = max(-quantum, min(max_code, round(impaired.imag * quantum)))
            impaired = complex(i_code / quantum, q_code / quantum)
        result.append(impaired)
        phase += cfo_step
        if phase > math.pi or phase < -math.pi:
            phase = math.remainder(phase, 2.0 * math.pi)
    return result


def _lagrange_delayed_sample(samples: Sequence[complex], index: int, delay_samples: float) -> complex:
    """Causal four-point Lagrange fractional delay for a complex baseband echo."""

    integer_delay = math.floor(delay_samples)
    fraction = delay_samples - integer_delay
    # Interpolate x[n - integer_delay - fraction] using four present/past points.
    weights = (
        -((fraction - 1) * (fraction - 2) * (fraction - 3)) / 6.0,
        (fraction * (fraction - 2) * (fraction - 3)) / 2.0,
        -(fraction * (fraction - 1) * (fraction - 3)) / 2.0,
        (fraction * (fraction - 1) * (fraction - 2)) / 6.0,
    )
    base = index - integer_delay
    value = 0j
    for tap, weight in enumerate(weights):
        source_index = base - tap
        if source_index >= 0:
            value += samples[source_index] * weight
    return value


@dataclass(frozen=True)
class IQSNRCalibration:
    target_output_sinad_db: float
    iq_snr_db: float
    measured_output_sinad_db: float
    iterations: int
    seed: int


def calibrate_iq_snr_for_output_sinad(
    audio: Sequence[float],
    *,
    target_sinad_db: float,
    audio_rate: int | None = None,
    config: FMChannelConfig = FMChannelConfig(),
    seed: int = 1,
    iq_snr_bounds_db: tuple[float, float] = (-5.0, 80.0),
    tolerance_db: float = 1.0,
    max_iterations: int = 18,
) -> IQSNRCalibration:
    """Empirically map complex-IQ AWGN SNR to post-demod audio error ratio.

    ``measured_output_sinad_db`` is a simulation metric from
    :func:`audio_metrics` (best-fit gain/DC removed); it is not a standards
    instrument's psophometrically weighted SINAD measurement. Calibrate on
    representative development speech, never on the held-out ASR test set.
    The same seed is used for every bisection step for repeatability.
    """

    if not math.isfinite(target_sinad_db):
        raise ValueError("target_sinad_db must be finite")
    if tolerance_db <= 0 or not math.isfinite(tolerance_db):
        raise ValueError("tolerance_db must be finite and positive")
    if max_iterations < 1:
        raise ValueError("max_iterations must be positive")
    low, high = iq_snr_bounds_db
    if not (math.isfinite(low) and math.isfinite(high) and low < high):
        raise ValueError("iq_snr_bounds_db must be finite and increasing")
    audio_rate = config.audio_sample_rate if audio_rate is None else audio_rate

    def measure(iq_snr_db: float) -> float:
        result = simulate_frs_link(
            audio,
            audio_rate=audio_rate,
            config=config,
            impairments=ChannelImpairments(snr_db=iq_snr_db, seed=seed),
        )
        # Exclude FIR boundary regions while retaining most of the utterance.
        margin = min(config.filter_taps // 2, max(0, (len(result.tx_audio) - 2) // 4))
        return audio_metrics(
            result.tx_audio,
            result.recovered_audio,
            margin_samples=margin,
        ).best_fit_snr_db

    low_quality = measure(low)
    high_quality = measure(high)
    if not low_quality <= target_sinad_db <= high_quality:
        raise ValueError(
            "target output SINAD is not bracketed by the configured IQ-SNR bounds "
            f"({low_quality:.2f} to {high_quality:.2f} dB)"
        )
    best_snr = low
    best_quality = low_quality
    iterations = 0
    for iterations in range(1, max_iterations + 1):
        midpoint = (low + high) / 2.0
        quality = measure(midpoint)
        best_snr, best_quality = midpoint, quality
        if abs(quality - target_sinad_db) <= tolerance_db:
            break
        if quality < target_sinad_db:
            low = midpoint
        else:
            high = midpoint
    return IQSNRCalibration(
        target_output_sinad_db=target_sinad_db,
        iq_snr_db=best_snr,
        measured_output_sinad_db=best_quality,
        iterations=iterations,
        seed=seed,
    )


def simulate_frs_link(
    audio: Sequence[float],
    *,
    audio_rate: int | None = None,
    config: FMChannelConfig = FMChannelConfig(),
    impairments: ChannelImpairments = ChannelImpairments(),
) -> FMChannelResult:
    """Run audio through FRS-like filtering, NBFM IQ, impairments, and recovery.

    Input/output audio uses normalized floating-point units. The TX and RX
    audio FIRs model only a configurable speech passband. Pre/de-emphasis use
    a matched digital pair. IQ sample rate should be comfortably above the
    audio bandwidth and peak deviation (250 ksample/s is the default).
    """
    config.validate()
    impairments.validate()
    audio_rate = config.audio_sample_rate if audio_rate is None else audio_rate
    _validate_samples(audio, audio_rate)
    if len(audio) == 0:
        raise ValueError("audio must contain at least one sample")
    tx_audio = bandlimit_frs(
        audio,
        audio_rate,
        low_hz=config.voice_low_hz,
        high_hz=config.voice_high_hz,
        taps=config.filter_taps,
    )
    preemphasized = preemphasize(tx_audio, audio_rate, config.preemphasis_us)
    peak = max((abs(x) for x in preemphasized), default=0.0)
    normalized = [x / peak for x in preemphasized] if peak > 1e-15 else [0.0] * len(preemphasized)
    iq_audio = resample_audio(normalized, audio_rate, config.iq_sample_rate)
    ideal_iq = fm_modulate(iq_audio, config.iq_sample_rate, config.deviation_hz)
    received_iq = apply_impairments(ideal_iq, config.iq_sample_rate, impairments)
    discriminator = fm_demodulate(received_iq, config.iq_sample_rate, config.deviation_hz)
    restored_preemphasis = [x * peak for x in discriminator]
    at_audio_rate = resample_audio(restored_preemphasis, config.iq_sample_rate, audio_rate)
    recovered = deemphasize(at_audio_rate, audio_rate, config.preemphasis_us)
    recovered = bandlimit_frs(
        recovered,
        audio_rate,
        low_hz=config.voice_low_hz,
        high_hz=config.voice_high_hz,
        taps=config.filter_taps,
    )
    if len(recovered) > len(audio):
        recovered = recovered[: len(audio)]
    elif len(recovered) < len(audio):
        recovered.extend([0.0] * (len(audio) - len(recovered)))
    return FMChannelResult(
        audio_rate=audio_rate,
        iq_rate=config.iq_sample_rate,
        source_audio=tuple(float(x) for x in audio),
        tx_audio=tuple(tx_audio),
        tx_preemphasized=tuple(preemphasized),
        ideal_iq=tuple(ideal_iq),
        received_iq=tuple(received_iq),
        recovered_audio=tuple(recovered),
        peak_deviation_hz=config.deviation_hz,
        impairments=impairments,
    )
