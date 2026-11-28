"""Small train-only Whisper Tiny.en LoRA experiment on a JSONL manifest.

Manifest rows must contain only audio and text. The last --validation-items
rows are reserved before any gradient updates; adapter and aggregate logs are
written to an explicit output directory, normally outside the repository.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torch.nn.functional as F
from peft import LoraConfig, get_peft_model
from torch.utils.data import DataLoader, Dataset
from transformers import WhisperForConditionalGeneration, WhisperProcessor


class ManifestAudio(Dataset):
    def __init__(self, rows: list[dict], root: Path, processor: WhisperProcessor):
        self.rows = rows
        self.root = root.resolve()
        self.processor = processor

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict[str, torch.Tensor]:
        row = self.rows[index]
        path = (self.root / row["audio"]).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("manifest audio path escapes data root")
        audio, rate = sf.read(path, dtype="float32")
        if rate != 16_000 or audio.ndim != 1:
            raise ValueError("Whisper training expects mono 16-kHz audio")
        features = self.processor.feature_extractor(
            audio, sampling_rate=rate, padding="max_length", max_length=30 * rate,
            truncation=True, return_tensors="pt"
        ).input_features[0]
        labels = self.processor.tokenizer(row["text"], return_tensors="pt").input_ids[0]
        return {"input_features": features, "labels": labels}


def collate(items: list[dict[str, torch.Tensor]], pad_token_id: int) -> dict[str, torch.Tensor]:
    max_frames = max(item["input_features"].shape[-1] for item in items)
    features = torch.stack([
        F.pad(item["input_features"], (0, max_frames - item["input_features"].shape[-1]))
        for item in items
    ])
    max_tokens = max(item["labels"].numel() for item in items)
    labels = torch.stack([
        F.pad(item["labels"], (0, max_tokens - item["labels"].numel()), value=pad_token_id)
        for item in items
    ])
    labels[labels == pad_token_id] = -100
    return {"input_features": features, "labels": labels}


def train(
    manifest: Path,
    data_root: Path,
    model_id: str,
    output: Path,
    *,
    validation_items: int = 136,
    steps: int = 100,
    batch_size: int = 2,
    seed: int = 20261006,
) -> dict:
    rows = [json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows or any(set(row) != {"audio", "text"} for row in rows):
        raise ValueError("manifest must contain only audio and text fields")
    if validation_items < 1 or validation_items >= len(rows):
        raise ValueError("validation-items must reserve some, but not all, manifest rows")
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"output directory is not empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.set_num_threads(max(1, min(4, torch.get_num_threads())))

    train_rows, validation_rows = rows[:-validation_items], rows[-validation_items:]
    processor = WhisperProcessor.from_pretrained(model_id, language="english", task="transcribe")
    base = WhisperForConditionalGeneration.from_pretrained(model_id, torch_dtype=torch.float32)
    base.config.forced_decoder_ids = None
    base.generation_config.forced_decoder_ids = None
    base.generation_config.language = "english"
    base.generation_config.task = "transcribe"
    model = get_peft_model(base, LoraConfig(
        r=8, lora_alpha=16, lora_dropout=0.05,
        target_modules=["q_proj", "v_proj"],
    ))
    model.train()
    optimizer = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=1e-4)
    train_data = ManifestAudio(train_rows, data_root, processor)
    validation_data = ManifestAudio(validation_rows, data_root, processor)
    collator = lambda batch: collate(batch, processor.tokenizer.pad_token_id)
    loader = DataLoader(train_data, batch_size=batch_size, shuffle=True, collate_fn=collator)
    validation_loader = DataLoader(validation_data, batch_size=batch_size, shuffle=False, collate_fn=collator)
    start = time.perf_counter()
    losses: list[float] = []
    validation_losses: list[dict[str, float | int]] = []
    iterator = iter(loader)
    model.zero_grad(set_to_none=True)
    for step in range(1, steps + 1):
        try:
            batch = next(iterator)
        except StopIteration:
            iterator = iter(loader)
            batch = next(iterator)
        result = model(**batch)
        loss = result.loss
        loss.backward()
        torch.nn.utils.clip_grad_norm_((p for p in model.parameters() if p.requires_grad), 1.0)
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        losses.append(float(loss.detach()))
        if step % 25 == 0 or step == steps:
            model.eval()
            with torch.no_grad():
                val_losses = [float(model(**batch).loss) for batch in validation_loader]
            validation_losses.append({"step": step, "loss": float(np.mean(val_losses))})
            model.train()
            print(f"step {step}/{steps} loss={losses[-1]:.4f} val_loss={validation_losses[-1]['loss']:.4f}", flush=True)

    adapter_dir = output / "adapter"
    model.save_pretrained(adapter_dir)
    summary = {
        "base_model": model_id,
        "manifest_rows": len(rows),
        "train_rows": len(train_rows),
        "internal_validation_rows": len(validation_rows),
        "steps": steps,
        "batch_size": batch_size,
        "learning_rate": 1e-4,
        "lora_rank": 8,
        "target_modules": ["q_proj", "v_proj"],
        "trainable_parameters": sum(p.numel() for p in model.parameters() if p.requires_grad),
        "train_loss_first_10_mean": float(np.mean(losses[: min(10, len(losses))])),
        "train_loss_last_10_mean": float(np.mean(losses[-min(10, len(losses)) :])),
        "validation_losses": validation_losses,
        "training_seconds": round(time.perf_counter() - start, 3),
        "retention": "LoRA adapter and aggregate losses only; base model is referenced, not duplicated",
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--model", default="openai/whisper-tiny.en")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--validation-items", type=int, default=136)
    parser.add_argument("--steps", type=int, default=100)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20261006)
    args = parser.parse_args()
    print(json.dumps(train(
        args.manifest, args.data_root, args.model, args.output,
        validation_items=args.validation_items, steps=args.steps,
        batch_size=args.batch_size, seed=args.seed,
    ), indent=2))


if __name__ == "__main__":
    main()
