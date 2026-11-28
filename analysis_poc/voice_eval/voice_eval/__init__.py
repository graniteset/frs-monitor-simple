"""Dependency-light audio preparation and backend interfaces for the FRS POC."""

from .adapters import (
    AnalysisResult,
    SpeakerEmbedder,
    Transcriber,
    analyze_clip,
)
from .audio import FRS_AUDIO_RATE, WavAudio, bandlimit_frs, prepare_audio, read_wav_mono, resample_audio
from .metrics import AudioMetrics, audio_metrics
from .preprocessing import (
    AudioPreprocessor,
    AsIs,
    GuardedEnergyTrim,
    PeakLevel,
)
from .scenarios import (
    ENGINEERING_AUDIO_SINAD_TEST_POINTS_DB,
    FRS_MAX_PEAK_DEVIATION_HZ,
    FRS_MAX_SUBSTANTIAL_AUDIO_HZ,
    FrontendCoverageSample,
    NFMScenario,
    compliance_reference_scenario,
    legacy_exploratory_impairments,
    sample_frontend_coverage,
)
from .signals import synthetic_speech
from .simulation import (
    ChannelImpairments,
    FMChannelConfig,
    FMChannelResult,
    IQSNRCalibration,
    apply_impairments,
    calibrate_iq_snr_for_output_sinad,
    deemphasize,
    fm_demodulate,
    fm_modulate,
    preemphasize,
    simulate_frs_link,
)

__all__ = [
    "AnalysisResult",
    "AudioMetrics",
    "AudioPreprocessor",
    "AsIs",
    "ChannelImpairments",
    "FRS_AUDIO_RATE",
    "FMChannelConfig",
    "FMChannelResult",
    "IQSNRCalibration",
    "FrontendCoverageSample",
    "FRS_MAX_PEAK_DEVIATION_HZ",
    "FRS_MAX_SUBSTANTIAL_AUDIO_HZ",
    "GuardedEnergyTrim",
    "NFMScenario",
    "PeakLevel",
    "ENGINEERING_AUDIO_SINAD_TEST_POINTS_DB",
    "SpeakerEmbedder",
    "Transcriber",
    "WavAudio",
    "apply_impairments",
    "calibrate_iq_snr_for_output_sinad",
    "analyze_clip",
    "audio_metrics",
    "bandlimit_frs",
    "deemphasize",
    "compliance_reference_scenario",
    "fm_demodulate",
    "fm_modulate",
    "prepare_audio",
    "legacy_exploratory_impairments",
    "preemphasize",
    "read_wav_mono",
    "resample_audio",
    "simulate_frs_link",
    "sample_frontend_coverage",
    "synthetic_speech",
]
