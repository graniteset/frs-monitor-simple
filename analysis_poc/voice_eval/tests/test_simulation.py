import math
import importlib.util
import unittest

from voice_eval import (
    ChannelImpairments,
    FMChannelConfig,
    audio_metrics,
    apply_impairments,
    calibrate_iq_snr_for_output_sinad,
    fm_demodulate,
    fm_modulate,
    simulate_frs_link,
    synthetic_speech,
)


class FmSimulationTests(unittest.TestCase):
    def test_direct_fm_mod_demod_recovers_deviation_normalized_audio(self):
        sample_rate = 250_000
        message = [
            0.6 * math.sin(2 * math.pi * 1_000 * i / sample_rate)
            + 0.2 * math.sin(2 * math.pi * 2_200 * i / sample_rate)
            for i in range(20_000)
        ]
        recovered = fm_demodulate(fm_modulate(message, sample_rate, 2_500), sample_rate, 2_500)
        metrics = audio_metrics(message[:-1], recovered)
        self.assertGreater(metrics.correlation, 0.999999)
        self.assertGreater(metrics.best_fit_snr_db, 90.0)

    def test_full_clean_link_recovers_synthetic_speech_like_signal(self):
        source = synthetic_speech(duration_s=0.8, seed=7)
        result = simulate_frs_link(source)
        metrics = audio_metrics(result.tx_audio, result.recovered_audio, margin_samples=500)
        self.assertEqual(result.audio_rate, 12_500)
        self.assertEqual(result.iq_rate, 250_000)
        self.assertEqual(len(result.ideal_iq), 20 * len(source))
        self.assertEqual(len(result.recovered_audio), len(source))
        self.assertGreater(metrics.correlation, 0.995)
        self.assertGreater(metrics.best_fit_snr_db, 27.0)
        self.assertAlmostEqual(result.peak_deviation_hz, 2_500.0)

    def test_seeded_rf_noise_is_reproducible_and_changes_with_seed(self):
        source = synthetic_speech(duration_s=0.4, seed=8)
        ideal = simulate_frs_link(source).ideal_iq
        first_cfg = ChannelImpairments(snr_db=25.0, seed=91)
        repeated_cfg = ChannelImpairments(snr_db=25.0, seed=91)
        different_cfg = ChannelImpairments(snr_db=25.0, seed=92)
        first = apply_impairments(ideal, 250_000, first_cfg)
        repeated = apply_impairments(ideal, 250_000, repeated_cfg)
        different = apply_impairments(ideal, 250_000, different_cfg)
        self.assertEqual(first, repeated)
        self.assertNotEqual(first, different)

        noise = [a - b for a, b in zip(first, ideal)]
        signal_power = sum(abs(z) ** 2 for z in ideal) / len(ideal)
        noise_power = sum(abs(z) ** 2 for z in noise) / len(noise)
        measured_snr = 10.0 * math.log10(signal_power / noise_power)
        self.assertAlmostEqual(measured_snr, 25.0, delta=0.25)

    def test_optional_idealized_12_bit_iq_adc_quantizes_and_clips(self):
        raw = [complex(1.2, -1.1), complex(0.12345, -0.76543), complex(0.0, 0.0)]
        quantized = apply_impairments(raw, 250_000, ChannelImpairments(adc_bits=12))
        scale = 1 << 11
        self.assertEqual(quantized[0], complex((scale - 1) / scale, -1.0))
        for sample in quantized:
            self.assertAlmostEqual(sample.real * scale, round(sample.real * scale), places=10)
            self.assertAlmostEqual(sample.imag * scale, round(sample.imag * scale), places=10)

    def test_slow_fade_is_deterministic_and_only_attenuates(self):
        carrier = [1.0 + 0.0j] * 1_000
        cfg = ChannelImpairments(slow_fade_depth=1.0, slow_fade_rate_hz=2.0, seed=5)
        faded = apply_impairments(carrier, 1_000, cfg)
        self.assertEqual(faded, apply_impairments(carrier, 1_000, cfg))
        self.assertLess(min(abs(z) for z in faded), 0.01)
        self.assertLessEqual(max(abs(z) for z in faded), 1.0)

    def test_configurable_impairments_are_repeatable_and_degrade_quality(self):
        source = synthetic_speech(duration_s=0.8, seed=9)
        clean = simulate_frs_link(source)
        impaired_config = ChannelImpairments(
            snr_db=20.0,
            frequency_offset_hz=25.0,
            iq_q_gain_db=0.5,
            iq_q_phase_error_deg=2.0,
            phase_jitter_std_deg=0.005,
            attack_time_s=0.005,
            seed=23,
        )
        impaired = simulate_frs_link(source, impairments=impaired_config)
        repeated = simulate_frs_link(source, impairments=impaired_config)
        clean_metrics = audio_metrics(clean.tx_audio, clean.recovered_audio, margin_samples=500)
        impaired_metrics = audio_metrics(impaired.tx_audio, impaired.recovered_audio, margin_samples=500)
        self.assertEqual(impaired.received_iq, repeated.received_iq)
        self.assertLess(impaired_metrics.best_fit_snr_db, clean_metrics.best_fit_snr_db)
        self.assertGreater(impaired_metrics.correlation, 0.98)
        attack_only = simulate_frs_link(
            source,
            impairments=ChannelImpairments(attack_time_s=0.005, seed=23),
        )
        self.assertAlmostEqual(abs(attack_only.received_iq[0]), 0.0, delta=1e-12)
        self.assertGreater(abs(attack_only.received_iq[2_000]), 0.9)

    def test_echo_configuration_validation(self):
        with self.assertRaises(ValueError):
            ChannelImpairments(echo_level_db=-12.0).validate()
        with self.assertRaises(ValueError):
            FMChannelConfig(iq_sample_rate=6_000).validate()

    def test_echo_supports_subsample_land_mobile_delay(self):
        sample_rate = 50_000
        tone_hz = 1_000.0
        iq = [
            complex(math.cos(2 * math.pi * tone_hz * i / sample_rate), math.sin(2 * math.pi * tone_hz * i / sample_rate))
            for i in range(100)
        ]
        delay_s = 0.8e-6  # 0.04 samples at 50 ksample/s.
        echo_level = 10 ** (-6 / 20)
        impaired = apply_impairments(iq, sample_rate, ChannelImpairments(
            echo_delay_s=delay_s,
            echo_level_db=-6.0,
            echo_phase_deg=47.0,
        ))
        index = 50
        delay_phase = -2 * math.pi * tone_hz * delay_s + math.radians(47.0)
        expected = iq[index] + echo_level * complex(math.cos(delay_phase), math.sin(delay_phase)) * iq[index]
        self.assertLess(abs(impaired[index] - expected), 1e-4)

    def test_iq_noise_is_calibrated_against_output_audio_quality(self):
        source = synthetic_speech(duration_s=0.2, seed=11)
        config = FMChannelConfig(audio_sample_rate=12_500, iq_sample_rate=50_000)
        calibration = calibrate_iq_snr_for_output_sinad(
            source,
            target_sinad_db=20.0,
            audio_rate=12_500,
            config=config,
            seed=7,
            tolerance_db=3.0,
            max_iterations=8,
        )
        self.assertLessEqual(abs(calibration.measured_output_sinad_db - 20.0), 3.0)
        self.assertGreaterEqual(calibration.iterations, 1)
        self.assertEqual(calibration.seed, 7)

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy is optional")
    def test_mono_float_array_input_is_accepted(self):
        import numpy as np

        source = np.asarray(synthetic_speech(duration_s=0.4, seed=10), dtype=np.float32)
        result = simulate_frs_link(source, audio_rate=12_500)
        self.assertEqual(len(result.source_audio), len(source))
        self.assertEqual(len(result.recovered_audio), len(source))


if __name__ == "__main__":
    unittest.main()
