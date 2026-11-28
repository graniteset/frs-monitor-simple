"""CLI smoke test for the reproducible synthetic FRS/NBFM path."""

from __future__ import annotations

import argparse
import json

from .metrics import audio_metrics
from .signals import synthetic_speech
from .simulation import ChannelImpairments, simulate_frs_link


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=0.8, help="synthetic test clip duration in seconds")
    parser.add_argument("--seed", type=int, default=42, help="repeatable source/noise seed")
    parser.add_argument("--snr-db", type=float, default=None, help="optional complex-IQ AWGN SNR")
    parser.add_argument("--cfo-hz", type=float, default=0.0, help="carrier frequency offset in Hz")
    parser.add_argument("--attack-ms", type=float, default=0.0, help="smooth transmit key-up attack")
    parser.add_argument("--adc-bits", type=int, default=None, help="optional idealized signed I/Q ADC resolution")
    parser.add_argument("--fade-depth", type=float, default=0.0, help="synthetic slow-fade depth in [0, 1]")
    parser.add_argument("--fade-rate-hz", type=float, default=1.0, help="synthetic slow-fade rate")
    args = parser.parse_args()

    source = synthetic_speech(duration_s=args.duration, seed=args.seed)
    impairments = ChannelImpairments(
        snr_db=args.snr_db,
        frequency_offset_hz=args.cfo_hz,
        attack_time_s=args.attack_ms / 1_000.0,
        adc_bits=args.adc_bits,
        slow_fade_depth=args.fade_depth,
        slow_fade_rate_hz=args.fade_rate_hz,
        seed=args.seed,
    )
    result = simulate_frs_link(source, impairments=impairments)
    margin = min(500, max(0, (len(result.tx_audio) - 1) // 4))
    metrics = audio_metrics(result.tx_audio, result.recovered_audio, margin_samples=margin)
    print(json.dumps({
        "input_sample_rate_hz": result.audio_rate,
        "iq_sample_rate_hz": result.iq_rate,
        "duration_s": len(source) / result.audio_rate,
        "iq_samples": len(result.received_iq),
        "deviation_hz": result.peak_deviation_hz,
        "impairments": {
            "snr_db": impairments.snr_db,
            "frequency_offset_hz": impairments.frequency_offset_hz,
            "attack_time_s": impairments.attack_time_s,
            "adc_bits": impairments.adc_bits,
            "slow_fade_depth": impairments.slow_fade_depth,
            "slow_fade_rate_hz": impairments.slow_fade_rate_hz,
            "seed": impairments.seed,
        },
        "audio_metrics_vs_bandlimited_tx": {
            "correlation": metrics.correlation,
            "best_fit_snr_db": metrics.best_fit_snr_db,
            "best_fit_gain": metrics.best_fit_gain,
            "compared_samples": metrics.compared_samples,
        },
        "notice": "all impairment severity settings are synthetic assumptions, not radio-validated; signal is not an ASR or speaker-identity accuracy test",
    }, indent=2))


if __name__ == "__main__":
    main()
