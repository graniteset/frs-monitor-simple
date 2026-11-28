"""Deterministic speech-like test signals; they contain no licensed speech."""

from __future__ import annotations

import math
import random


def synthetic_speech(sample_rate: int = 12_500, duration_s: float = 1.6, seed: int = 1) -> list[float]:
    """Make a toy voiced/unvoiced pseudo-utterance for signal-path tests.

    This is not intelligible language and must not be used as evidence of ASR
    or speaker-recognition quality. It gives repeatable formant-like harmonics,
    syllabic amplitude modulation, quiet gaps, and noise-like consonant bursts.
    """
    if sample_rate <= 0 or not math.isfinite(duration_s) or duration_s <= 0:
        raise ValueError("sample_rate and duration_s must be positive")
    rng = random.Random(seed)
    total = max(1, round(sample_rate * duration_s))
    # (kind, duration, fundamental Hz, three formant centers, amplitude)
    phrase = [
        ("silence", 0.10, 0.0, (), 0.0),
        ("vowel", 0.24, 125.0, (520.0, 1_350.0, 2_500.0), 0.62),
        ("fricative", 0.07, 0.0, (), 0.20),
        ("vowel", 0.20, 142.0, (700.0, 1_600.0, 2_650.0), 0.54),
        ("silence", 0.08, 0.0, (), 0.0),
        ("vowel", 0.27, 118.0, (430.0, 1_100.0, 2_400.0), 0.65),
        ("fricative", 0.06, 0.0, (), 0.18),
        ("vowel", 0.22, 155.0, (620.0, 1_800.0, 2_700.0), 0.48),
        ("silence", 1.0, 0.0, (), 0.0),
    ]
    output = [0.0] * total
    start = 0
    phase = 0.0
    for kind, seconds, f0, formants, amplitude in phrase:
        count = min(total - start, round(seconds * sample_rate))
        if count <= 0:
            break
        for offset in range(count):
            index = start + offset
            progress = offset / max(1, count)
            # Rounded syllable envelope with 18 ms attack/release.
            edge = min(1.0, progress * seconds / 0.018, (1.0 - progress) * seconds / 0.025)
            envelope = amplitude * max(0.0, edge)
            if kind == "vowel":
                f0_now = f0 * (1.0 + 0.025 * math.sin(2.0 * math.pi * 4.2 * index / sample_rate))
                voiced = 0.0
                max_harmonic = int(min(3_000.0, sample_rate * 0.45) / f0_now)
                for harmonic in range(1, max_harmonic + 1):
                    frequency = harmonic * f0_now
                    spectral = sum(
                        math.exp(-0.5 * ((frequency - formant) / 160.0) ** 2)
                        for formant in formants
                    )
                    voiced += (spectral / harmonic) * math.sin(phase * harmonic)
                output[index] = envelope * voiced * 0.18
                phase += 2.0 * math.pi * f0_now / sample_rate
                phase = math.remainder(phase, 2.0 * math.pi)
            elif kind == "fricative":
                # A seeded noise burst is subsequently band-limited by the link.
                output[index] = envelope * rng.uniform(-1.0, 1.0)
        start += count
        if start >= total:
            break
    # Peak-normalize only the test signal, leaving silence/gap proportions.
    peak = max(abs(x) for x in output)
    return [x * (0.72 / peak) for x in output] if peak else output
