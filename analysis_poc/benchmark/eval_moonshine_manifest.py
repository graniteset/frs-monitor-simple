"""Evaluate a Moonshine Streaming checkpoint on a manifest; write aggregates only."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import resource
import time
from pathlib import Path


def evaluate(
    model_id: str,
    manifest_path: Path,
    data_root: Path,
    *,
    batch_size: int = 2,
    device: str = "cpu",
) -> dict:
    """Return aggregate dev WER without retaining hypotheses or per-clip output."""

    import torch
    from moonshine_voice.lora.data import load_wave
    from moonshine_voice.lora.manifest import load_manifest
    from moonshine_voice.lora.train import corpus_wer, transcribe
    from transformers import AutoProcessor, MoonshineStreamingForConditionalGeneration

    rows = load_manifest(str(manifest_path), str(data_root))
    refs = [row.text for row in rows]
    waves = [load_wave(row.audio) for row in rows]
    model = MoonshineStreamingForConditionalGeneration.from_pretrained(
        model_id, dtype=torch.float32
    ).to(device)
    processor = AutoProcessor.from_pretrained(model_id)
    hyps = transcribe(model, processor, waves, device, batch_size=batch_size)
    wer = corpus_wer(refs, hyps) / 100.0
    return {
        "model": model_id,
        "clips": len(rows),
        "wer": float(wer),
        "normalizer": "Moonshine LoRA trainer EnglishTextNormalizer",
        "runtime_versions": {
            name: importlib.metadata.version(name)
            for name in ("torch", "transformers", "moonshine-voice", "jiwer", "numpy")
        },
        "device": device,
        "batch_size": batch_size,
        "peak_process_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="Hub ID or local save_pretrained checkpoint")
    parser.add_argument("--manifest", type=Path, required=True, help="ASR-only eval manifest")
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    args = parser.parse_args()
    started = time.perf_counter()
    result = evaluate(
        args.model,
        args.manifest,
        args.data_root,
        batch_size=args.batch_size,
        device=args.device,
    )
    result["wall_seconds"] = round(time.perf_counter() - started, 3)
    result["retention"] = "aggregate metrics only; no references, hypotheses, audio, or paths serialized"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "runtime_versions"}, indent=2))


if __name__ == "__main__":
    main()
