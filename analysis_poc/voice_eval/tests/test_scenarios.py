import unittest

from voice_eval.scenarios import (
    ENGINEERING_AUDIO_SINAD_TEST_POINTS_DB,
    FRS_MAX_PEAK_DEVIATION_HZ,
    FRS_MAX_SUBSTANTIAL_AUDIO_HZ,
    compliance_reference_scenario,
    legacy_exploratory_impairments,
    sample_frontend_coverage,
)


class ScenarioTests(unittest.TestCase):
    def test_reference_profile_is_within_frs_transmitter_maxima(self):
        profile = compliance_reference_scenario(seed=7)
        self.assertLessEqual(profile.config.deviation_hz, FRS_MAX_PEAK_DEVIATION_HZ)
        self.assertLessEqual(profile.config.voice_high_hz, FRS_MAX_SUBSTANTIAL_AUDIO_HZ)
        self.assertEqual(profile.evidence_class, "engineering_reference")

    def test_frontend_coverage_sampling_is_seeded_and_bounded(self):
        first = sample_frontend_coverage(99)
        repeated = sample_frontend_coverage(99)
        self.assertEqual(first, repeated)
        self.assertLessEqual(first.config.deviation_hz, FRS_MAX_PEAK_DEVIATION_HZ)
        self.assertLessEqual(first.config.voice_high_hz, FRS_MAX_SUBSTANTIAL_AUDIO_HZ)
        self.assertIn(first.config.preemphasis_us, (0.0, 300.0, 750.0))
        self.assertIn("not a field distribution", first.caveat)

    def test_receiver_quality_points_are_not_iq_snr_settings(self):
        self.assertEqual(ENGINEERING_AUDIO_SINAD_TEST_POINTS_DB, (30.0, 20.0, 14.0))
        # These values are a calibration/evaluation contract, not configured as
        # ChannelImpairments.snr_db, which is explicitly complex-IQ SNR.
        self.assertTrue(all(value > 0 for value in ENGINEERING_AUDIO_SINAD_TEST_POINTS_DB))

    def test_legacy_profiles_remain_exactly_labeled_as_assumptions(self):
        profiles = legacy_exploratory_impairments(seed=13)
        self.assertIsNone(profiles["source_clean"])
        self.assertEqual(profiles["nfm_mild"].snr_db, 35.0)
        self.assertEqual(profiles["nfm_mild"].echo_delay_s, 0.002)
        self.assertEqual(profiles["nfm_stress"].echo_delay_s, 0.004)
        self.assertEqual(profiles["nfm_mild"].seed, 13)


if __name__ == "__main__":
    unittest.main()
