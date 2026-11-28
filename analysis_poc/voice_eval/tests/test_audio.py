import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from voice_eval.audio import FRS_AUDIO_RATE, bandlimit_frs, prepare_audio, read_wav_mono, resample_audio


def tone(frequency: float, sample_rate: int, seconds: float, amplitude: float = 0.5) -> list[float]:
    return [amplitude * math.sin(2 * math.pi * frequency * i / sample_rate) for i in range(round(sample_rate * seconds))]


def rms(values: list[float]) -> float:
    return math.sqrt(sum(x * x for x in values) / max(1, len(values)))


class AudioPreparationTests(unittest.TestCase):
    def test_resampling_preserves_duration_and_passband_tone(self):
        source = tone(1_000, 48_000, 0.4)
        converted = resample_audio(source, 48_000, FRS_AUDIO_RATE)
        self.assertEqual(len(converted), 5_000)
        self.assertAlmostEqual(rms(converted[200:-200]), 0.5 / math.sqrt(2), delta=0.015)

    def test_downsampling_rejects_above_target_nyquist(self):
        source = tone(10_000, 48_000, 0.4)
        converted = resample_audio(source, 48_000, FRS_AUDIO_RATE)
        self.assertLess(rms(converted[200:-200]), 0.015)

    def test_frs_bandlimit_passes_speech_band_and_rejects_outside(self):
        sample_rate = FRS_AUDIO_RATE
        signal = [
            0.25 * math.sin(2 * math.pi * 100 * i / sample_rate)
            + 0.25 * math.sin(2 * math.pi * 1_000 * i / sample_rate)
            + 0.25 * math.sin(2 * math.pi * 4_000 * i / sample_rate)
            for i in range(sample_rate)
        ]
        filtered = bandlimit_frs(signal, sample_rate, taps=401)
        interior = filtered[500:-500]
        self.assertAlmostEqual(rms(interior), 0.25 / math.sqrt(2), delta=0.025)

    def test_prepare_audio_resamples_before_optional_bandlimit(self):
        source = tone(1_000, 48_000, 0.2)
        prepared = prepare_audio(source, 48_000, frs_bandlimit=True)
        self.assertEqual(len(prepared), 2_500)
        self.assertAlmostEqual(rms(prepared[300:-300]), 0.5 / math.sqrt(2), delta=0.03)

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            resample_audio([0.0], 0)
        with self.assertRaises(ValueError):
            resample_audio([float("nan")], 48_000)
        with self.assertRaises(ValueError):
            bandlimit_frs([0.0] * 10, FRS_AUDIO_RATE, high_hz=7_000)

    def test_read_pcm_wav_downmixes_stereo_to_normalized_float(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "stereo.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(16_000)
                # Left 0.5, right -0.25, expected mono mean 0.125.
                output.writeframes(struct.pack("<hh", 16_384, -8_192))
            wav = read_wav_mono(path)
        self.assertEqual(wav.sample_rate, 16_000)
        self.assertEqual(len(wav.samples), 1)
        self.assertAlmostEqual(wav.samples[0], 0.125, places=5)


if __name__ == "__main__":
    unittest.main()
