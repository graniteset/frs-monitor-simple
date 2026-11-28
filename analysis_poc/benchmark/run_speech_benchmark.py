"""Compare ASR and anonymous voice-verification baselines over simulated FRS audio.

The script writes only aggregate metrics; sample paths, numeric corpus speaker
labels, audio, and per-clip transcripts remain in the input/temp environment.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import itertools
import json
import math
import os
import platform
import random
import re
import resource
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
import torch
from scipy.fft import dct
from scipy.signal import stft

from analysis_poc.metrics import cosine_similarity, same_different_error_rates
from analysis_poc.voice_eval.voice_eval import (
    ChannelImpairments,
    FMChannelConfig,
    resample_audio,
    simulate_frs_link,
)
from analysis_poc.voice_eval.voice_eval.scenarios import legacy_exploratory_impairments
from analysis_poc.voice_eval.voice_eval.preprocessing import AudioPreprocessor, AsIs


@dataclass(frozen=True)
class Clip:
    key: str
    speaker: str  # Corpus-provided anonymous label; never written to aggregate output.
    chapter: str
    samples: np.ndarray
    transcript: str


def _parse_transcripts(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for transcript_file in sorted(root.glob("*/*/*.trans.txt")):
        for line in transcript_file.read_text(encoding="utf-8").splitlines():
            key, _, text = line.partition(" ")
            if key and text:
                result[key] = text
    return result


def _corpus_speakers(root: Path) -> set[str]:
    """Return every speaker represented by audio in one corpus split."""
    return {path.parts[-3] for path in root.glob("*/*/*.flac")}


def _select_clips(root: Path, *, speakers: int, clips_per_speaker: int, seed: int) -> list[Clip]:
    if speakers < 2 or clips_per_speaker < 2:
        raise ValueError("speaker and per-speaker clip counts must each be at least 2")
    transcripts = _parse_transcripts(root)
    available: dict[str, list[tuple[str, Path, str]]] = {}
    for path in sorted(root.glob("*/*/*.flac")):
        info = sf.info(path)
        if not 2.0 <= info.duration <= 8.0:
            continue
        key = path.stem
        if key not in transcripts:
            continue
        available.setdefault(path.parts[-3], []).append((key, path, transcripts[key]))

    eligible = sorted(
        key for key, files in available.items()
        if len(files) >= clips_per_speaker and len({item[1].parts[-2] for item in files}) >= 2
    )
    if len(eligible) < speakers:
        raise ValueError(f"only {len(eligible)} eligible speakers in {root}")
    # Spread selections over speakers, then use deterministic duration-stratified
    # picks: short (2-3s), middle (3-5s), and longer (5-8s) clips when available.
    randomizer = random.Random(seed)
    chosen_speakers = sorted(randomizer.sample(eligible, speakers))
    selected: list[Clip] = []
    for speaker in chosen_speakers:
        files = available[speaker]
        buckets = [
            [item for item in files if 2.0 <= sf.info(item[1]).duration < 3.0],
            [item for item in files if 3.0 <= sf.info(item[1]).duration < 5.0],
            [item for item in files if 5.0 <= sf.info(item[1]).duration <= 8.0],
        ]
        picked: list[tuple[str, Path, str]] = []
        picked_chapters: set[str] = set()
        for bucket in buckets:
            if bucket and len(picked) < clips_per_speaker:
                candidates = [item for item in bucket if item[1].parts[-2] not in picked_chapters]
                if not candidates:
                    candidates = bucket
                choice = candidates[randomizer.randrange(len(candidates))]
                picked.append(choice)
                picked_chapters.add(choice[1].parts[-2])
        remaining = [item for item in files if item not in picked]
        remaining_from_new_chapters = [item for item in remaining if item[1].parts[-2] not in picked_chapters]
        randomizer.shuffle(remaining_from_new_chapters)
        picked.extend(remaining_from_new_chapters[: clips_per_speaker - len(picked)])
        remaining = [item for item in remaining if item not in picked]
        randomizer.shuffle(remaining)
        picked.extend(remaining[: clips_per_speaker - len(picked)])
        if len({item[1].parts[-2] for item in picked}) < 2:
            raise ValueError(f"speaker {speaker} selection did not span multiple chapters")
        for key, path, transcript in picked:
            audio, rate = sf.read(path, dtype="float32", always_2d=False)
            if audio.ndim != 1 or rate != 16_000:
                raise ValueError(f"expected mono 16-kHz LibriSpeech audio: {path}")
            selected.append(Clip(
                key=key,
                speaker=speaker,
                chapter=path.parts[-2],
                samples=audio,
                transcript=transcript,
            ))
    return selected


def _conditions(seed: int) -> dict[str, ChannelImpairments | None]:
    """Legacy exploratory conditions retained so previous scores reproduce."""
    return legacy_exploratory_impairments(seed)


def _make_conditioned_audio(clips: list[Clip], seed: int) -> dict[str, dict[str, np.ndarray]]:
    conditions = _conditions(seed)
    result: dict[str, dict[str, np.ndarray]] = {name: {} for name in conditions}
    # 50 kcomplex-samples/s is a 4x audio-rate oversampling for this model.
    # The scalar reference modulator is intentionally simple but CPU-heavy;
    # 250 ksps is retained as the default in the reusable simulation API.
    config = FMChannelConfig(audio_sample_rate=12_500, iq_sample_rate=50_000, deviation_hz=2_500)
    for clip_index, clip in enumerate(clips):
        result["source_clean"][clip.key] = clip.samples
        audio_12k5 = resample_audio(clip.samples, 16_000, 12_500)
        for name, impairments in conditions.items():
            if name == "source_clean":
                continue
            assert impairments is not None
            # Different deterministic noise realization per clip; profile settings stay fixed.
            per_clip = ChannelImpairments(**{**impairments.__dict__, "seed": seed + clip_index * 97})
            link = simulate_frs_link(audio_12k5, audio_rate=12_500, config=config, impairments=per_clip)
            result[name][clip.key] = np.asarray(
                resample_audio(link.recovered_audio, 12_500, 16_000), dtype=np.float32
            )
        if (clip_index + 1) % 4 == 0 or clip_index + 1 == len(clips):
            print(f"  simulated {clip_index + 1}/{len(clips)} clips", flush=True)
    return result


def _normalize_text(text: str) -> list[str]:
    # Common Voice Spontaneous Speech includes bracket/angle-bracket editorial
    # markers such as [disfluency] and <noise>; these are not spoken words.
    text = re.sub(r"\[[^\]]*\]|<[^>]*>", " ", text)
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", text.lower())


def _edit_distance(left: list[str], right: list[str]) -> int:
    previous = list(range(len(right) + 1))
    for i, token in enumerate(left, 1):
        current = [i]
        for j, candidate in enumerate(right, 1):
            current.append(min(
                current[-1] + 1,
                previous[j] + 1,
                previous[j - 1] + (token != candidate),
            ))
        previous = current
    return previous[-1]


def _eer_threshold(pairs: list[tuple[float, bool]]) -> tuple[float, float]:
    if not pairs or not any(same for _, same in pairs) or not any(not same for _, same in pairs):
        raise ValueError("threshold calibration requires both same- and different-speaker pairs")
    scores = sorted({score for score, _ in pairs})
    candidates = [-1.0, 1.0]
    candidates.extend((a + b) / 2.0 for a, b in zip(scores, scores[1:]))
    same_count = sum(same for _, same in pairs)
    different_count = sum(not same for _, same in pairs)

    def rates(threshold: float) -> tuple[float, float]:
        false_reject = sum(score < threshold for score, same in pairs if same) / same_count
        false_accept = sum(score >= threshold for score, same in pairs if not same) / different_count
        return false_reject, false_accept

    threshold = min(candidates, key=lambda value: (abs(rates(value)[0] - rates(value)[1]), sum(rates(value)) / 2))
    false_reject, false_accept = rates(threshold)
    return threshold, (false_reject + false_accept) / 2.0


def _pairs(clips: list[Clip], embeddings: dict[str, list[float]], seed: int) -> list[tuple[float, bool]]:
    by_speaker: dict[str, list[Clip]] = {}
    for clip in clips:
        by_speaker.setdefault(clip.speaker, []).append(clip)
    same: list[tuple[float, bool, float]] = []
    different_by_speaker_pair: list[list[tuple[float, bool, float]]] = []
    for group in by_speaker.values():
        for left, right in itertools.combinations(group, 2):
            if left.chapter == right.chapter:
                continue
            same.append((
                cosine_similarity(embeddings[left.key], embeddings[right.key]),
                True,
                (len(left.samples) + len(right.samples)) / (2.0 * 16_000),
            ))
    for left_group, right_group in itertools.combinations(by_speaker.values(), 2):
        group_pairs: list[tuple[float, bool]] = []
        for left in left_group:
            for right in right_group:
                group_pairs.append((
                    cosine_similarity(embeddings[left.key], embeddings[right.key]),
                    False,
                    (len(left.samples) + len(right.samples)) / (2.0 * 16_000),
                ))
        random.Random(seed + len(different_by_speaker_pair)).shuffle(group_pairs)
        different_by_speaker_pair.append(group_pairs)
    if not same:
        raise ValueError("no cross-chapter same-speaker pairs available")

    # Match the negative examples to positive-pair durations and cycle across
    # speaker-pair groups so duration or a prolific group cannot dominate.
    target = min(len(same), sum(map(len, different_by_speaker_pair)))
    randomizer = random.Random(seed)
    randomizer.shuffle(same)
    same = same[:target]
    chosen_different: list[tuple[float, bool]] = []
    chosen_per_group = [0] * len(different_by_speaker_pair)
    for same_score, is_same, duration in same:
        candidates = [
            (abs(candidate[2] - duration), group_index, candidate_index, candidate)
            for group_index, group in enumerate(different_by_speaker_pair)
            for candidate_index, candidate in enumerate(group)
        ]
        if not candidates:
            break
        best_duration_delta = min(item[0] for item in candidates)
        nearest = [item for item in candidates if item[0] <= best_duration_delta + 1e-9]
        least_used = min(chosen_per_group[item[1]] for item in nearest)
        nearest = [item for item in nearest if chosen_per_group[item[1]] == least_used]
        _, group_index, candidate_index, candidate = randomizer.choice(nearest)
        chosen_different.append((candidate[0], False))
        chosen_per_group[group_index] += 1
        different_by_speaker_pair[group_index].pop(candidate_index)
    same_scores = [(score, label) for score, label, _ in same[: len(chosen_different)]]
    return same_scores + chosen_different


def _clean_enroll_pairs(
    clips: list[Clip],
    clean_enrollment: dict[str, list[float]],
    impaired_queries: dict[str, list[float]],
    seed: int,
) -> list[tuple[float, bool]]:
    """Create clean-enrollment/impaired-query trials using distinct utterances."""
    by_speaker: dict[str, list[Clip]] = {}
    for clip in clips:
        by_speaker.setdefault(clip.speaker, []).append(clip)
    enrollments = {speaker: sorted(group, key=lambda item: item.key)[0] for speaker, group in by_speaker.items()}
    queries = {
        speaker: [
            clip for clip in group
            if clip.key != enrollments[speaker].key and clip.chapter != enrollments[speaker].chapter
        ]
        for speaker, group in by_speaker.items()
    }

    same: list[tuple[float, bool, float]] = []
    for speaker, query_clips in queries.items():
        enrollment = enrollments[speaker]
        for query in query_clips:
            same.append((
                cosine_similarity(clean_enrollment[enrollment.key], impaired_queries[query.key]),
                True,
                len(query.samples) / 16_000,
            ))
    if not same:
        raise ValueError("clean-enrollment trials require distinct-chapter query clips")

    different_groups: dict[tuple[str, str], list[tuple[float, bool, float]]] = {}
    for enrollment_speaker, enrollment in enrollments.items():
        for query_speaker, query_clips in queries.items():
            if enrollment_speaker == query_speaker:
                continue
            different_groups[(enrollment_speaker, query_speaker)] = [
                (
                    cosine_similarity(clean_enrollment[enrollment.key], impaired_queries[query.key]),
                    False,
                    len(query.samples) / 16_000,
                )
                for query in query_clips
            ]

    randomizer = random.Random(seed)
    randomizer.shuffle(same)
    target = min(len(same), sum(map(len, different_groups.values())))
    same = same[:target]
    chosen_different: list[tuple[float, bool]] = []
    chosen_per_group = {key: 0 for key in different_groups}
    for _, _, duration in same:
        candidates = [
            (abs(candidate[2] - duration), group_key, candidate_index, candidate)
            for group_key, group in different_groups.items()
            for candidate_index, candidate in enumerate(group)
        ]
        if not candidates:
            break
        best_delta = min(item[0] for item in candidates)
        nearest = [item for item in candidates if item[0] <= best_delta + 1e-9]
        least_used = min(chosen_per_group[item[1]] for item in nearest)
        nearest = [item for item in nearest if chosen_per_group[item[1]] == least_used]
        _, group_key, candidate_index, candidate = randomizer.choice(nearest)
        chosen_different.append((candidate[0], False))
        chosen_per_group[group_key] += 1
        different_groups[group_key].pop(candidate_index)

    return ([(score, label) for score, label, _ in same[: len(chosen_different)]]
            + chosen_different)


class SpeechBrainEmbedder:
    def __init__(self, model_id: str, savedir: Path):
        from speechbrain.inference.speaker import EncoderClassifier

        self.model_id = model_id
        self.model = EncoderClassifier.from_hparams(
            source=model_id,
            savedir=str(savedir),
            run_opts={"device": "cpu"},
        )

    def embed(self, samples: np.ndarray) -> list[float]:
        with torch.inference_mode():
            vector = self.model.encode_batch(torch.from_numpy(samples.astype(np.float32)).unsqueeze(0))
        return vector[0, 0].detach().cpu().numpy().astype(float).tolist()


class MFCCTimbreBaseline:
    """Lightweight handcrafted log-mel/MFCC utterance-statistics baseline."""

    @staticmethod
    def embed(samples: np.ndarray, rate: int = 16_000) -> list[float]:
        _, _, spectrum = stft(samples, fs=rate, nperseg=400, noverlap=240, nfft=512, boundary=None)
        power = np.abs(spectrum) ** 2
        frequencies = np.fft.rfftfreq(512, d=1 / rate)
        mel_min = 2595.0 * math.log10(1.0 + 0.0 / 700.0)
        mel_max = 2595.0 * math.log10(1.0 + (rate / 2.0) / 700.0)
        points_mel = np.linspace(mel_min, mel_max, 28)
        points_hz = 700.0 * (10.0 ** (points_mel / 2595.0) - 1.0)
        filters = np.zeros((26, len(frequencies)), dtype=np.float64)
        for index in range(26):
            lower, center, upper = points_hz[index : index + 3]
            filters[index] = np.maximum(0.0, np.minimum(
                (frequencies - lower) / max(center - lower, 1e-9),
                (upper - frequencies) / max(upper - center, 1e-9),
            ))
        log_mel = np.log(np.maximum(filters @ power, 1e-10))
        coefficients = dct(log_mel, type=2, axis=0, norm="ortho")[1:14]
        # Coefficients 1..13 discard overall log energy, then summarize temporal shape.
        features = np.concatenate((coefficients.mean(axis=1), coefficients.std(axis=1)))
        norm = np.linalg.norm(features)
        if norm <= 1e-12:
            raise ValueError("MFCC baseline produced a zero embedding")
        return (features / norm).tolist()


def _run_asr_models(
    model_root: Path,
    test_clips: list[Clip],
    conditioned: dict[str, dict[str, np.ndarray]],
    conditions: list[str],
    preprocessors: Sequence[AudioPreprocessor] | None = None,
) -> dict[str, Any]:
    from moonshine_voice import ModelArch, Transcriber
    from vosk import Model as VoskModel
    import whisper

    torch.set_num_threads(max(1, min(4, torch.get_num_threads())))
    whisper_file = model_root / "whisper" / "tiny.en.pt"
    if not whisper_file.is_file():
        raise FileNotFoundError(f"Expected local Whisper checkpoint at {whisper_file}; benchmark does not auto-download weights")
    whisper_model = whisper.load_model(str(whisper_file), device="cpu")
    vosk_model = VoskModel(str(model_root / "vosk-models" / "vosk-model-small-en-us-0.15"))
    moonshine = Transcriber(
        str(model_root / "moonshine" / "download.moonshine.ai/model/tiny-en/quantized/tiny-en"),
        model_arch=ModelArch.TINY,
    )
    models = {
        "whisper_tiny_en": lambda samples: whisper_model.transcribe(samples, fp16=False, language="en", verbose=False)["text"],
        "vosk_small_en_us": lambda samples: _vosk_transcribe(vosk_model, samples),
        "moonshine_tiny_en": lambda samples: _moonshine_transcribe(moonshine, samples),
    }
    summary: dict[str, Any] = {}
    selected_preprocessors = tuple(preprocessors) if preprocessors is not None else (AsIs(),)
    if not selected_preprocessors or len({item.name for item in selected_preprocessors}) != len(selected_preprocessors):
        raise ValueError("preprocessors must be non-empty and have unique names")
    for model_name, infer in models.items():
        for preprocessor in selected_preprocessors:
            for condition in conditions:
                total_words = total_errors = 0
                seconds = audio_seconds = 0.0
                for clip in test_clips:
                    samples = conditioned[condition][clip.key]
                    prepared = np.asarray(preprocessor(samples, 16_000), dtype=np.float32)
                    start = time.perf_counter()
                    hypothesis = str(infer(prepared)).strip()
                    seconds += time.perf_counter() - start
                    reference = _normalize_text(clip.transcript)
                    output = _normalize_text(hypothesis)
                    total_words += len(reference)
                    total_errors += _edit_distance(reference, output)
                    audio_seconds += len(prepared) / 16_000
                key = f"{model_name}/{condition}" if preprocessors is None else f"{model_name}/{preprocessor.name}/{condition}"
                summary[key] = {
                    "clips": len(test_clips),
                    "reference_words": total_words,
                    "word_errors": total_errors,
                    "wer": total_errors / total_words if total_words else None,
                    "model_wall_seconds": round(seconds, 3),
                    "real_time_factor": round(seconds / audio_seconds, 4) if audio_seconds else None,
                }
    return summary


def _vosk_transcribe(model: Any, samples: np.ndarray) -> str:
    from vosk import KaldiRecognizer

    recognizer = KaldiRecognizer(model, 16_000)
    pcm = np.clip(samples * 32768.0, -32768, 32767).astype("<i2").tobytes()
    utterances: list[str] = []
    chunk_bytes = 8_000  # 250 ms of mono 16-kHz signed 16-bit PCM.
    for offset in range(0, len(pcm), chunk_bytes):
        if recognizer.AcceptWaveform(pcm[offset : offset + chunk_bytes]):
            text = json.loads(recognizer.Result()).get("text", "")
            if text:
                utterances.append(text)
    final_text = json.loads(recognizer.FinalResult()).get("text", "")
    if final_text:
        utterances.append(final_text)
    return " ".join(utterances)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _model_manifest(model_root: Path) -> dict[str, Any]:
    """Record exact local model artifacts/revisions without copying any weights."""
    manifest: dict[str, Any] = {
        "whisper_tiny_en": {},
        "vosk_small_en_us": {},
        "moonshine_tiny_en": {},
        "speechbrain_ecapa_tdnn": {},
        "speechbrain_xvector_tdnn": {},
    }
    whisper_file = model_root / "whisper" / "tiny.en.pt"
    if whisper_file.is_file():
        manifest["whisper_tiny_en"]["sha256"] = _sha256_file(whisper_file)
    vosk_archive = model_root / "vosk-small-en.zip"
    if vosk_archive.is_file():
        manifest["vosk_small_en_us"]["archive_sha256"] = _sha256_file(vosk_archive)
    moonshine_dir = model_root / "moonshine" / "download.moonshine.ai/model/tiny-en/quantized/tiny-en"
    if moonshine_dir.is_dir():
        manifest["moonshine_tiny_en"]["files_sha256"] = {
            path.name: _sha256_file(path) for path in sorted(moonshine_dir.iterdir()) if path.is_file()
        }
    hf_home = Path(os.environ.get("HF_HOME", Path.home() / ".cache/huggingface"))
    for name, model_id in (
        ("speechbrain_ecapa_tdnn", "models--speechbrain--spkrec-ecapa-voxceleb"),
        ("speechbrain_xvector_tdnn", "models--speechbrain--spkrec-xvect-voxceleb"),
    ):
        ref = hf_home / "hub" / model_id / "refs" / "main"
        if ref.is_file():
            manifest[name]["huggingface_revision"] = ref.read_text(encoding="utf-8").strip()
    for package in ("numpy", "scipy", "soundfile", "torch", "torchaudio", "speechbrain", "openai-whisper", "vosk", "moonshine-voice"):
        try:
            manifest.setdefault("runtime_packages", {})[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            manifest.setdefault("runtime_packages", {})[package] = None
    manifest.setdefault("runtime", {})["python"] = platform.python_version()
    return manifest


def _moonshine_transcribe(model: Any, samples: np.ndarray) -> str:
    transcript = model.transcribe_without_streaming(samples.astype(np.float32).tolist(), sample_rate=16_000)
    return " ".join(line.text for line in transcript.lines)


def _embedding_benchmark(dev: list[Clip], test: list[Clip], dev_audio: dict[str, dict[str, np.ndarray]], test_audio: dict[str, dict[str, np.ndarray]], model_root: Path, conditions: list[str]) -> dict[str, Any]:
    model_specs = {
        "ecapa_tdnn": "speechbrain/spkrec-ecapa-voxceleb",
        "xvector_tdnn": "speechbrain/spkrec-xvect-voxceleb",
    }
    result: dict[str, Any] = {}
    for short_name, model_id in model_specs.items():
        embedder = SpeechBrainEmbedder(model_id, model_root / "speaker_models" / short_name)
        dev_embeddings: dict[str, dict[str, list[float]]] = {}
        test_embeddings: dict[str, dict[str, list[float]]] = {}
        for split_clips, audio_set, target in ((dev, dev_audio, dev_embeddings), (test, test_audio, test_embeddings)):
            for condition in conditions:
                target[condition] = {
                    clip.key: embedder.embed(audio_set[condition][clip.key])
                    for clip in split_clips
                }
        # MFCC is a classical, dependency-light feature baseline. It uses the same audio conditions.
        result[short_name] = {}
        for condition in conditions:
            dev_pairs = _pairs(dev, dev_embeddings[condition], seed=30)
            threshold, dev_balanced_error = _eer_threshold(dev_pairs)
            test_pairs = _pairs(test, test_embeddings[condition], seed=31)
            rates = same_different_error_rates(test_pairs, threshold)
            result[short_name][condition] = {
                "threshold_selected_on_dev": round(threshold, 6),
                "dev_balanced_error_at_threshold": round(dev_balanced_error, 6),
                "test_same_pairs": rates["same_pairs"],
                "test_different_pairs": rates["different_pairs"],
                "test_false_accept_rate": round(float(rates["false_accept_rate"]), 6),
                "test_false_reject_rate": round(float(rates["false_reject_rate"]), 6),
            }
        result[short_name]["clean_enrollment"] = {}
        for condition in conditions:
            if condition == "source_clean":
                continue
            dev_pairs = _clean_enroll_pairs(
                dev, dev_embeddings["source_clean"], dev_embeddings[condition], seed=32
            )
            threshold, dev_balanced_error = _eer_threshold(dev_pairs)
            test_pairs = _clean_enroll_pairs(
                test, test_embeddings["source_clean"], test_embeddings[condition], seed=33
            )
            rates = same_different_error_rates(test_pairs, threshold)
            result[short_name]["clean_enrollment"][condition] = {
                "threshold_selected_on_dev": round(threshold, 6),
                "dev_balanced_error_at_threshold": round(dev_balanced_error, 6),
                "test_same_pairs": rates["same_pairs"],
                "test_different_pairs": rates["different_pairs"],
                "test_false_accept_rate": round(float(rates["false_accept_rate"]), 6),
                "test_false_reject_rate": round(float(rates["false_reject_rate"]), 6),
            }
        del embedder

    for short_name in ("mfcc_stats",):
        result[short_name] = {}
        dev_embeddings = {
            condition: {clip.key: MFCCTimbreBaseline.embed(dev_audio[condition][clip.key]) for clip in dev}
            for condition in conditions
        }
        test_embeddings = {
            condition: {clip.key: MFCCTimbreBaseline.embed(test_audio[condition][clip.key]) for clip in test}
            for condition in conditions
        }
        for condition in conditions:
            dev_pairs = _pairs(dev, dev_embeddings[condition], seed=30)
            threshold, dev_balanced_error = _eer_threshold(dev_pairs)
            test_pairs = _pairs(test, test_embeddings[condition], seed=31)
            rates = same_different_error_rates(test_pairs, threshold)
            result[short_name][condition] = {
                "threshold_selected_on_dev": round(threshold, 6),
                "dev_balanced_error_at_threshold": round(dev_balanced_error, 6),
                "test_same_pairs": rates["same_pairs"],
                "test_different_pairs": rates["different_pairs"],
                "test_false_accept_rate": round(float(rates["false_accept_rate"]), 6),
                "test_false_reject_rate": round(float(rates["false_reject_rate"]), 6),
            }
        result[short_name]["clean_enrollment"] = {}
        for condition in conditions:
            if condition == "source_clean":
                continue
            dev_pairs = _clean_enroll_pairs(
                dev, dev_embeddings["source_clean"], dev_embeddings[condition], seed=32
            )
            threshold, dev_balanced_error = _eer_threshold(dev_pairs)
            test_pairs = _clean_enroll_pairs(
                test, test_embeddings["source_clean"], test_embeddings[condition], seed=33
            )
            rates = same_different_error_rates(test_pairs, threshold)
            result[short_name]["clean_enrollment"][condition] = {
                "threshold_selected_on_dev": round(threshold, 6),
                "dev_balanced_error_at_threshold": round(dev_balanced_error, 6),
                "test_same_pairs": rates["same_pairs"],
                "test_different_pairs": rates["different_pairs"],
                "test_false_accept_rate": round(float(rates["false_accept_rate"]), 6),
                "test_false_reject_rate": round(float(rates["false_reject_rate"]), 6),
            }
    return result


def main() -> None:
    run_started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("/tmp/frs-analysis-data/librispeech/LibriSpeech"))
    parser.add_argument("--model-root", type=Path, default=Path("/tmp/frs-analysis-data"))
    parser.add_argument("--output", type=Path, default=Path("/tmp/frs-analysis-data/benchmark-results.json"))
    parser.add_argument("--speakers", type=int, default=8, help="anonymous corpus speakers per split")
    parser.add_argument("--clips-per-speaker", type=int, default=4)
    parser.add_argument("--asr-speakers", type=int, default=6)
    parser.add_argument("--asr-clips-per-speaker", type=int, default=2)
    parser.add_argument("--skip-asr", action="store_true", help="run voice-matching only")
    parser.add_argument("--seed", type=int, default=20261003)
    args = parser.parse_args()

    dev_root = args.data_root / "dev-clean"
    test_root = args.data_root / "test-clean"
    dev_corpus_speakers = _corpus_speakers(dev_root)
    test_corpus_speakers = _corpus_speakers(test_root)
    corpus_overlap = dev_corpus_speakers & test_corpus_speakers
    if corpus_overlap:
        raise ValueError(f"full dev/test corpus speaker overlap detected: {len(corpus_overlap)}")
    dev = _select_clips(dev_root, speakers=args.speakers, clips_per_speaker=args.clips_per_speaker, seed=args.seed)
    test = _select_clips(test_root, speakers=args.speakers, clips_per_speaker=args.clips_per_speaker, seed=args.seed + 1)
    dev_speakers = {clip.speaker for clip in dev}
    test_speakers = {clip.speaker for clip in test}
    if dev_speakers & test_speakers:
        raise ValueError("dev/test speaker leakage detected")
    asr_test = [] if args.skip_asr else _select_clips(
        args.data_root / "test-clean", speakers=args.asr_speakers,
        clips_per_speaker=args.asr_clips_per_speaker, seed=args.seed + 2,
    )

    print(f"Simulating channel conditions for {len(dev) + len(test) + len(asr_test)} clips", flush=True)
    torch.set_num_threads(max(1, min(4, torch.get_num_threads())))
    dev_audio = _make_conditioned_audio(dev, args.seed)
    test_audio = _make_conditioned_audio(test, args.seed + 1)
    asr_audio = _make_conditioned_audio(asr_test, args.seed + 2)
    embed_conditions = ["source_clean", "nfm_ideal", "nfm_mild", "nfm_stress"]
    asr_conditions = ["source_clean", "nfm_ideal", "nfm_mild", "nfm_stress"]

    print("Running speaker-embedding baselines", flush=True)
    embeddings = _embedding_benchmark(dev, test, dev_audio, test_audio, args.model_root, embed_conditions)
    if args.skip_asr:
        print("Skipping ASR baselines", flush=True)
        asr = {}
    else:
        print("Running ASR baselines", flush=True)
        asr = _run_asr_models(args.model_root, asr_test, asr_audio, asr_conditions)

    result = {
        "schema_version": 1,
        "dataset": "LibriSpeech dev-clean/test-clean, CC BY 4.0; anonymized speaker IDs used only as evaluation class labels",
        "split": {
            "dev_corpus_speakers": len(dev_corpus_speakers),
            "test_corpus_speakers": len(test_corpus_speakers),
            "corpus_speaker_overlap": len(corpus_overlap),
            "dev_selected_speakers": len(dev_speakers),
            "test_selected_speakers": len(test_speakers),
            "speaker_overlap": 0,
            "embedding_clips_per_split": len(dev),
            "asr_test_clips": len(asr_test),
        },
        "conditions": {
            name: (None if value is None else value.__dict__)
            for name, value in _conditions(args.seed).items()
        },
        "seed_policy": {
            "base_seed": args.seed,
            "split_seeds": {"dev_embeddings": args.seed, "test_embeddings": args.seed + 1, "test_asr": args.seed + 2},
            "per_clip_impairment_seed": "split_seed + selection_index * 97",
        },
        "models_and_runtime": _model_manifest(args.model_root),
        "embedding_verification": embeddings,
        "asr": asr,
        "memory_peak_kib_process": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "total_wall_seconds": round(time.perf_counter() - run_started, 3),
        "limits": [
            "LibriSpeech is read audiobook speech, not FRS conversation or radio microphone audio.",
            "The NFM chain and RF impairment levels are synthetic assumptions, not validated against a real radio.",
            "Verification pairs use cross-chapter positives and round-robin negative speaker-pair groups; pair scores are correlated and do not replace event/session-disjoint field validation.",
            "Speaker IDs are numeric corpus labels only; no identity resolution or naming was attempted.",
            "This pilot uses a small deterministic subset; results are exploratory, not population claims.",
            "Peak RSS is process-wide and includes all loaded models; it is not a per-model ARM estimate.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    asr_families = len({key.split("/", 1)[0] for key in asr})
    print(json.dumps({"output": str(args.output), "asr_model_families": asr_families, "asr_model_condition_results": len(asr), "embedding_models": len(embeddings)}, indent=2))


if __name__ == "__main__":
    main()
