import math
import unittest

from voice_eval.preprocessing import AsIs, GuardedEnergyTrim, PeakLevel


class PreprocessingAblationTests(unittest.TestCase):
    def test_as_is_is_a_copy_and_does_not_modify_values(self):
        source = [0.1, -0.2, 0.0]
        result = AsIs()(source, 16_000)
        self.assertEqual(result, source)
        self.assertIsNot(result, source)

    def test_peak_level_is_bounded_below_full_scale(self):
        source = [0.1, -0.05]
        result = PeakLevel(target_dbfs=-3.0, max_gain_db=12.0)(source, 16_000)
        self.assertAlmostEqual(max(map(abs, result)), 0.1 * 10 ** (12 / 20))
        self.assertLess(max(map(abs, result)), 1.0)

    def test_peak_level_preserves_silence_and_does_not_clip(self):
        self.assertEqual(PeakLevel()([0.0, 0.0], 16_000), [0.0, 0.0])
        clipped_input = [2.0, -1.0]
        result = PeakLevel()(clipped_input, 16_000)
        self.assertAlmostEqual(max(map(abs, result)), 10 ** (-3 / 20))
        self.assertTrue(all(math.isfinite(value) for value in result))

    def test_guarded_trim_keeps_context_and_returns_silence_unchanged(self):
        rate = 1_000
        source = [0.0] * 500 + [0.5] * 200 + [0.0] * 500
        result = GuardedEnergyTrim(frame_ms=20, guard_ms=100)(source, rate)
        self.assertLess(len(result), len(source))
        self.assertGreaterEqual(len(result), 400)
        self.assertEqual(GuardedEnergyTrim()([0.0] * 100, rate), [0.0] * 100)

    def test_invalid_audio_and_rate_are_rejected(self):
        with self.assertRaises(ValueError):
            AsIs()([float("nan")], 16_000)
        with self.assertRaises(ValueError):
            AsIs()([0.0], 0)


if __name__ == "__main__":
    unittest.main()
