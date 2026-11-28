import math
import unittest

from voice_eval.adapters import SpeakerEmbedder, Transcriber, analyze_clip


class FakeEmbedder:
    def __init__(self):
        self.called_with = None

    def embed(self, samples, sample_rate):
        self.called_with = (len(samples), sample_rate)
        return [0.25, 0.75]


class FakeTranscriber:
    def __init__(self):
        self.called_with = None

    def transcribe(self, samples, sample_rate):
        self.called_with = (len(samples), sample_rate)
        return "synthetic test phrase"


class AdapterTests(unittest.TestCase):
    def test_protocol_adapters_receive_12_5_khz_prepared_audio(self):
        source = [0.2 * math.sin(2 * math.pi * 800 * i / 48_000) for i in range(4_800)]
        embedder = FakeEmbedder()
        transcriber = FakeTranscriber()
        self.assertIsInstance(embedder, SpeakerEmbedder)
        self.assertIsInstance(transcriber, Transcriber)

        result = analyze_clip(
            clip_id="clip_001",
            samples=source,
            source_rate=48_000,
            embedder=embedder,
            transcriber=transcriber,
            pseudonymous_label="spk_a",
            frs_bandlimit=False,
        )
        self.assertEqual(result.sample_rate, 12_500)
        self.assertEqual(result.sample_count, 1_250)
        self.assertEqual(embedder.called_with, (1_250, 12_500))
        self.assertEqual(transcriber.called_with, (1_250, 12_500))
        self.assertEqual(result.embedding, (0.25, 0.75))
        self.assertEqual(result.transcript, "synthetic test phrase")
        self.assertEqual(result.pseudonymous_label, "spk_a")

    def test_no_backend_means_no_model_result(self):
        result = analyze_clip(clip_id="clip_synth", samples=[0.0] * 125, source_rate=12_500)
        self.assertIsNone(result.embedding)
        self.assertIsNone(result.transcript)
        self.assertIsNone(result.pseudonymous_label)

    def test_does_not_accept_blank_label_or_empty_clip_id(self):
        with self.assertRaises(ValueError):
            analyze_clip(clip_id="", samples=[0.0], source_rate=12_500)
        with self.assertRaises(ValueError):
            analyze_clip(clip_id="clip", samples=[0.0], source_rate=12_500, pseudonymous_label=" ")


if __name__ == "__main__":
    unittest.main()
