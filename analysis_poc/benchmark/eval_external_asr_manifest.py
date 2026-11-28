"""Aggregate-only evaluation of Whisper/Vosk on an ASR-only WAV manifest."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import resource
import time
from pathlib import Path


def evaluate(
    model_kind: str,
    model_path: str,
    manifest_path: Path,
    data_root: Path,
    adapter_path: Path | None = None,
) -> dict:
    """Return corpus WER; do not return or persist per-clip predictions."""

    import numpy as np
    import soundfile as sf
    from moonshine_voice.lora.manifest import load_manifest
    from moonshine_voice.lora.train import corpus_wer

    rows = load_manifest(str(manifest_path), str(data_root))
    references = [row.text for row in rows]
    if model_kind == "whisper":
        import whisper

        model = whisper.load_model(model_path, device="cpu")
        def infer(samples: np.ndarray) -> str:
            return str(model.transcribe(samples, fp16=False, language="en", verbose=False)["text"])
    elif model_kind == "whisper_hf":
        import torch
        from peft import PeftModel
        from transformers import WhisperForConditionalGeneration, WhisperProcessor

        model = WhisperForConditionalGeneration.from_pretrained(model_path, torch_dtype=torch.float32)
        if adapter_path is not None:
            model = PeftModel.from_pretrained(model, adapter_path)
        model.to("cpu").eval()
        processor = WhisperProcessor.from_pretrained(model_path, language="english", task="transcribe")

        def infer(samples: np.ndarray) -> str:
            inputs = processor.feature_extractor(
                samples, sampling_rate=16_000, padding="max_length", max_length=30 * 16_000,
                truncation=True, return_tensors="pt",
            )
            with torch.no_grad():
                tokens = model.generate(
                    input_features=inputs.input_features,
                    max_new_tokens=225,
                )
            return processor.batch_decode(tokens, skip_special_tokens=True)[0]
    elif model_kind == "vosk":
        import vosk

        model = vosk.Model(str(model_path))

        def infer(samples: np.ndarray) -> str:
            recognizer = vosk.KaldiRecognizer(model, 16_000)
            pcm = np.clip(samples * 32768.0, -32768, 32767).astype("<i2").tobytes()
            parts = []
            for offset in range(0, len(pcm), 8000):
                if recognizer.AcceptWaveform(pcm[offset : offset + 8000]):
                    text = json.loads(recognizer.Result()).get("text", "")
                    if text:
                        parts.append(text)
            text = json.loads(recognizer.FinalResult()).get("text", "")
            if text:
                parts.append(text)
            return " ".join(parts)
    else:
        raise ValueError(f"unsupported external model kind: {model_kind}")

    predictions = []
    for row in rows:
        audio, rate = sf.read(row.audio, dtype="float32")
        if rate != 16_000 or audio.ndim != 1:
            raise ValueError("manifest audio must be mono 16-kHz WAV")
        predictions.append(infer(audio))
    return {
        "model_kind": model_kind,
        "clips": len(rows),
        "wer": float(corpus_wer(references, predictions) / 100.0),
        "normalizer": "Moonshine LoRA trainer EnglishTextNormalizer",
        "runtime_versions": {
            name: importlib.metadata.version(name)
            for name in ("torch", "transformers", "moonshine-voice", "jiwer", "numpy")
        },
        "peak_process_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=("whisper", "whisper_hf", "vosk"), required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--adapter", type=Path, help="Optional PEFT adapter for whisper_hf")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    started = time.perf_counter()
    result = evaluate(args.kind, args.model, args.manifest, args.data_root, args.adapter)
    result["wall_seconds"] = round(time.perf_counter() - started, 3)
    result["retention"] = "aggregate only; references, hypotheses, audio, speaker labels, and paths not serialized"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "runtime_versions"}, indent=2))


if __name__ == "__main__":
    main()
