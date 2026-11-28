import cmath
import math
import unittest

from analysis_poc.rf_poc.features import extract_iq_transient_features


class IQFeatureTests(unittest.TestCase):
    def test_known_ramped_tone_produces_onset_profile(self):
        rate = 100_000
        keyup = 5_000
        samples = [0j] * keyup
        for index in range(20_000):
            t = index / rate
            ramp = min(1.0, index / 1_000)
            samples.append(ramp * cmath.exp(2j * math.pi * 3_000 * t))
        result = extract_iq_transient_features(
            samples,
            sample_rate_hz=rate,
            keyup_sample=keyup,
            onset_seconds=0.020,
            steady_offset_seconds=0.050,
            steady_duration_seconds=0.050,
        )
        self.assertGreater(result.steady_power, 0.8)
        self.assertGreater(len(result.ramp_profile), 10)
        self.assertIsNotNone(result.ramp_to_90_seconds)
        self.assertAlmostEqual(result.mean_phase_rate_hz, 3_000, delta=20)
        self.assertIsNone(result.onset_relative_db)  # zero pretrigger baseline

    def test_noise_to_signal_comparison_and_manifest_index_validation(self):
        rate = 50_000
        keyup = 2_000
        pre = [complex(0.01, -0.01)] * keyup
        signal = [cmath.exp(2j * math.pi * 1_200 * n / rate)
                  for n in range(8_000)]
        result = extract_iq_transient_features(
            pre + signal,
            sample_rate_hz=rate,
            keyup_sample=keyup,
            steady_offset_seconds=0.03,
            steady_duration_seconds=0.05,
        )
        self.assertGreater(result.onset_relative_db, 30)
        self.assertGreater(result.dc_i, -0.1)
        with self.assertRaises(ValueError):
            extract_iq_transient_features([0j], sample_rate_hz=rate, keyup_sample=1)


if __name__ == "__main__":
    unittest.main()
