"""Dependency-light audio preparation for offline FRS-model experiments.

The windowed-sinc resampler and FIR design are self-contained. The FIR uses
SciPy's FFT convolution when SciPy is already available and otherwise falls
back to the dependency-free direct implementation. Neither path is a real-time
DSP block.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from math import gcd
import wave
from dataclasses import dataclass
from pathlib import Path

FRS_AUDIO_RATE = 12_500


@dataclass(frozen=True)
class WavAudio:
    samples: tuple[float, ...]
    sample_rate: int


def read_wav_mono(path: str | Path) -> WavAudio:
    """Read integer-PCM WAV and downmix channels by arithmetic mean.

    Supported sample widths are unsigned 8-bit and signed little-endian
    16/24/32-bit PCM. Float-encoded WAV and compressed codecs are intentionally
    rejected; callers may decode those with an already-approved local library
    and pass the resulting float sequence to :func:`prepare_audio`.
    """
    with wave.open(str(path), "rb") as stream:
        channels = stream.getnchannels()
        rate = stream.getframerate()
        width = stream.getsampwidth()
        frames = stream.readframes(stream.getnframes())
    if channels <= 0 or rate <= 0:
        raise ValueError("WAV must contain at least one channel and a positive sample rate")
    if width not in (1, 2, 3, 4):
        raise ValueError(f"unsupported integer PCM sample width: {width} bytes")
    frame_width = channels * width
    if len(frames) % frame_width:
        raise ValueError("WAV frame data is truncated")

    def decode_one(raw: bytes) -> float:
        if width == 1:
            return (raw[0] - 128) / 128.0
        value = int.from_bytes(raw, byteorder="little", signed=False)
        bits = width * 8
        if value & (1 << (bits - 1)):
            value -= 1 << bits
        return value / float(1 << (bits - 1))

    mono: list[float] = []
    for offset in range(0, len(frames), frame_width):
        mono.append(sum(decode_one(frames[offset + c * width : offset + (c + 1) * width]) for c in range(channels)) / channels)
    return WavAudio(tuple(mono), rate)


def _validate_audio(samples: Sequence[float], sample_rate: int) -> None:
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    if any(not math.isfinite(float(value)) for value in samples):
        raise ValueError("audio samples must all be finite")


def _sinc(value: float) -> float:
    if abs(value) < 1e-12:
        return 1.0
    return math.sin(math.pi * value) / (math.pi * value)


def _blackman_window(position: float) -> float:
    """Blackman window for normalized position in [-1, 1]."""
    if abs(position) >= 1.0:
        return 0.0
    return 0.42 + 0.5 * math.cos(math.pi * position) + 0.08 * math.cos(2.0 * math.pi * position)


def resample_audio(
    samples: Sequence[float],
    source_rate: int,
    target_rate: int = FRS_AUDIO_RATE,
    *,
    half_width: int = 24,
) -> list[float]:
    """Resample mono float audio using a Blackman-windowed sinc low-pass.

    The low-pass cutoff is limited to the lower Nyquist frequency, so
    downsampling includes anti-alias filtering. Output length is rounded to
    the nearest sample while preserving the input duration. Values are
    returned as floating-point samples in the input's amplitude scale.

    ``half_width`` controls the sinc support in cutoff-scaled lobes; increase
    it for a narrower transition band at additional offline compute cost.
    """
    _validate_audio(samples, source_rate)
    if target_rate <= 0:
        raise ValueError("target_rate must be positive")
    if half_width < 4:
        raise ValueError("half_width must be at least 4")
    if len(samples) == 0:
        return []
    if source_rate == target_rate:
        return [float(value) for value in samples]

    ratio = target_rate / source_rate
    output_count = max(1, int(math.floor(len(samples) * ratio + 0.5)))

    # Use polyphase FIR resampling when SciPy is already installed. It is an
    # efficient implementation of the same anti-aliased conversion; preserve
    # this package's round-to-nearest duration convention at its edge.
    try:
        from scipy.signal import resample_poly

        common = gcd(source_rate, target_rate)
        converted = resample_poly(
            samples,
            target_rate // common,
            source_rate // common,
            window=("kaiser", 8.6),
        )
        converted = [float(value) for value in converted[:output_count]]
        if len(converted) < output_count:
            converted.extend([0.0] * (output_count - len(converted)))
        return converted
    except ImportError:
        pass

    cutoff = 0.5 * min(1.0, ratio) * 0.94  # leave a small practical transition band
    support = half_width / cutoff
    result: list[float] = []

    for out_index in range(output_count):
        center = out_index / ratio
        first = max(0, int(math.floor(center - support)))
        last = min(len(samples) - 1, int(math.ceil(center + support)))
        weighted_sum = 0.0
        weight_sum = 0.0
        for in_index in range(first, last + 1):
            distance = in_index - center
            window = _blackman_window(distance / support)
            weight = 2.0 * cutoff * _sinc(2.0 * cutoff * distance) * window
            weighted_sum += float(samples[in_index]) * weight
            weight_sum += weight
        # Local normalization avoids a DC-amplitude drop at zero-padded edges.
        result.append(weighted_sum / weight_sum if abs(weight_sum) > 1e-15 else 0.0)
    return result


def bandlimit_frs(
    samples: Sequence[float],
    sample_rate: int = FRS_AUDIO_RATE,
    *,
    low_hz: float = 300.0,
    high_hz: float = 3_000.0,
    taps: int = 401,
) -> list[float]:
    """Apply an offline, centered Blackman-window FIR band-pass.

    This approximates narrowband-radio speech bandwidth for model evaluation;
    it is not intended to emulate a particular radio's compressor, deviation,
    pre/de-emphasis, squelch, or multipath behavior. Samples at either edge use
    zero padding, so callers should ignore roughly half the filter length when
    measuring frequency response.
    """
    _validate_audio(samples, sample_rate)
    nyquist = sample_rate / 2.0
    if not (0.0 < low_hz < high_hz < nyquist):
        raise ValueError("require 0 < low_hz < high_hz < Nyquist")
    if taps < 7 or taps % 2 == 0:
        raise ValueError("taps must be an odd integer of at least 7")
    if len(samples) == 0:
        return []

    center = taps // 2
    low = low_hz / sample_rate
    high = high_hz / sample_rate
    coeffs: list[float] = []
    for index in range(taps):
        offset = index - center
        ideal = 2.0 * high * _sinc(2.0 * high * offset) - 2.0 * low * _sinc(2.0 * low * offset)
        window = 0.42 - 0.5 * math.cos(2.0 * math.pi * index / (taps - 1)) + 0.08 * math.cos(4.0 * math.pi * index / (taps - 1))
        coeffs.append(ideal * window)

    # Normalize passband gain at its geometric center.
    passband_center = (low_hz + high_hz) / (2.0 * sample_rate)
    response_real = sum(c * math.cos(2.0 * math.pi * passband_center * (i - center)) for i, c in enumerate(coeffs))
    response_imag = sum(c * math.sin(2.0 * math.pi * passband_center * (i - center)) for i, c in enumerate(coeffs))
    gain = math.hypot(response_real, response_imag)
    if gain <= 1e-15:
        raise ValueError("filter design has negligible passband gain")
    coeffs = [coefficient / gain for coefficient in coeffs]

    # Optional acceleration for longer clips; SciPy remains an optional
    # optimization and is not required to import or use this package.
    try:
        from scipy.signal import fftconvolve

        return [float(value) for value in fftconvolve(samples, coeffs, mode="same")]
    except ImportError:
        pass

    result = [0.0] * len(samples)
    for out_index in range(len(samples)):
        total = 0.0
        for tap_index, coefficient in enumerate(coeffs):
            in_index = out_index + tap_index - center
            if 0 <= in_index < len(samples):
                total += float(samples[in_index]) * coefficient
        result[out_index] = total
    return result
def prepare_audio(
    samples: Sequence[float],
    source_rate: int,
    *,
    target_rate: int = FRS_AUDIO_RATE,
    frs_bandlimit: bool = False,
) -> list[float]:
    """Resample first (with anti-aliasing), then optionally apply FRS bandlimit."""
    prepared = resample_audio(samples, source_rate, target_rate)
    if frs_bandlimit:
        prepared = bandlimit_frs(prepared, target_rate)
    return prepared
