"""Named NFM test profiles and reproducible coverage-only augmentation.

Profile names carry evidence labels on purpose: regulatory limits, repeatable
engineering test points, and exploratory legacy assumptions are not conflated
with a measured statistical distribution of real FRS links.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Literal

from .simulation import ChannelImpairments, FMChannelConfig


EvidenceClass = Literal["regulatory_bound", "engineering_reference", "exploratory_assumption"]


@dataclass(frozen=True)
class NFMScenario:
    name: str
    evidence_class: EvidenceClass
    config: FMChannelConfig
    impairments: ChannelImpairments
    rationale: str


@dataclass(frozen=True)
class FrontendCoverageSample:
    """One seeded front-end profile; choices are coverage points, not priors."""

    seed: int
    config: FMChannelConfig
    caveat: str = "uniformly sampled engineering coverage points; not a field distribution"


# The FRS rules set maxima, not distributions of actual radio settings.
FRS_MAX_PEAK_DEVIATION_HZ = 2_500.0
FRS_MAX_SUBSTANTIAL_AUDIO_HZ = 3_125.0

# Repeatable receiver-quality sweeps suggested for calibration. These are
# output-audio SINAD targets, not complex-IQ SNR settings.
ENGINEERING_AUDIO_SINAD_TEST_POINTS_DB = (30.0, 20.0, 14.0)


def compliance_reference_scenario(seed: int = 1) -> NFMScenario:
    """Clean NFM reference constrained to FRS modulation maxima.

    The 300-us matched emphasis and 300–3000-Hz filter remain explicit model
    assumptions; only deviation/audio upper bounds are regulatory constraints.
    """

    config = FMChannelConfig(
        audio_sample_rate=12_500,
        iq_sample_rate=250_000,
        deviation_hz=FRS_MAX_PEAK_DEVIATION_HZ,
        preemphasis_us=300.0,
        voice_low_hz=300.0,
        voice_high_hz=3_000.0,
    )
    return NFMScenario(
        name="frs_clean_reference",
        evidence_class="engineering_reference",
        config=config,
        impairments=ChannelImpairments(adc_bits=12, seed=seed),
        rationale=(
            "Uses FCC-compatible peak deviation/audio bandwidth ceilings and an "
            "idealized 12-bit IQ path; 300-us emphasis is a provisional profile, "
            "not an asserted FRS-wide standard."
        ),
    )


def legacy_exploratory_impairments(seed: int = 1) -> dict[str, ChannelImpairments | None]:
    """Return the old pilot's deterministic effects, explicitly non-typical.

    Kept for exact reproduction of the existing LibriSpeech and Common Voice
    pilot WERs. In particular, 35/20-dB values are complex-IQ SNR, 2/4-ms
    echoes and sinusoidal fades are arbitrary stress assumptions, and the
    current 50-ksample/s pilot path cannot resolve microsecond multipath.
    """

    return {
        "source_clean": None,
        "nfm_ideal": ChannelImpairments(adc_bits=12, seed=seed),
        "nfm_mild": ChannelImpairments(
            snr_db=35.0,
            frequency_offset_hz=150.0,
            iq_q_gain_db=0.2,
            iq_q_phase_error_deg=0.5,
            phase_jitter_std_deg=0.08,
            attack_time_s=0.008,
            echo_delay_s=0.002,
            echo_level_db=-25.0,
            slow_fade_depth=0.10,
            slow_fade_rate_hz=0.4,
            adc_bits=12,
            seed=seed,
        ),
        "nfm_stress": ChannelImpairments(
            snr_db=20.0,
            frequency_offset_hz=500.0,
            iq_q_gain_db=0.5,
            iq_q_phase_error_deg=1.0,
            phase_jitter_std_deg=0.25,
            attack_time_s=0.020,
            echo_delay_s=0.004,
            echo_level_db=-15.0,
            slow_fade_depth=0.35,
            slow_fade_rate_hz=0.8,
            adc_bits=12,
            seed=seed,
        ),
    }


def sample_frontend_coverage(seed: int) -> FrontendCoverageSample:
    """Sample a repeatable radio-audio front-end for augmentation ablations.

    The discrete axes are intentionally unweighted coverage points: peak
    deviation is bounded by the FRS rule; filter edges and emphasis constants
    are profile variations to test, not claimed population probabilities.
    RF noise, fading, interference and key-up are kept out until each can be
    calibrated or independently labeled as an engineering stress case.
    """

    rng = random.Random(seed)
    config = FMChannelConfig(
        audio_sample_rate=12_500,
        iq_sample_rate=250_000,
        deviation_hz=float(rng.choice((1_000, 1_500, 2_000, 2_500))),
        preemphasis_us=float(rng.choice((0, 300, 750))),
        voice_low_hz=float(rng.choice((250, 300, 350))),
        voice_high_hz=float(rng.choice((2_700, 2_850, 3_000, 3_125))),
    )
    config.validate()
    return FrontendCoverageSample(seed=seed, config=config)

