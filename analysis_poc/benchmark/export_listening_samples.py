"""Export a small, attributed set of matched LibriSpeech/NFM listening WAVs."""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

import numpy as np
import soundfile as sf

from analysis_poc.benchmark.run_speech_benchmark import _select_clips
from analysis_poc.voice_eval.voice_eval import (
    ChannelImpairments,
    FMChannelConfig,
    resample_audio,
    simulate_frs_link,
)


def _write_wav(path: Path, samples: np.ndarray) -> None:
    pcm = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    sf.write(path, pcm, 16_000, subtype="PCM_16")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("/tmp/frs-analysis-data/librispeech/LibriSpeech"))
    parser.add_argument("--output-dir", type=Path, default=Path("/tmp/frs-analysis-data/listening-samples"))
    parser.add_argument("--seed", type=int, default=20261003)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    clips = _select_clips(args.data_root / "test-clean", speakers=4, clips_per_speaker=2, seed=args.seed)
    by_speaker = {}
    for clip in clips:
        by_speaker.setdefault(clip.speaker, clip)
    selected = list(by_speaker.values())
    if len(selected) != 4:
        raise RuntimeError(f"expected four distinct source voices; selected {len(selected)}")

    conditions = {
        "source_clean": None,
        "nfm_ideal": ChannelImpairments(adc_bits=12, seed=args.seed),
        "nfm_mild_rf": ChannelImpairments(
            snr_db=35.0,
            frequency_offset_hz=150.0,
            iq_q_gain_db=0.2,
            iq_q_phase_error_deg=0.5,
            phase_jitter_std_deg=0.08,
            attack_time_s=0.008,
            echo_delay_s=0.002,
            echo_level_db=-25.0,
            slow_fade_depth=0.10,
            slow_fade_rate_hz=0.4,
            adc_bits=12,
            seed=args.seed,
        ),
        "nfm_stress_rf": ChannelImpairments(
            snr_db=20.0,
            frequency_offset_hz=500.0,
            iq_q_gain_db=0.5,
            iq_q_phase_error_deg=1.0,
            phase_jitter_std_deg=0.25,
            attack_time_s=0.020,
            echo_delay_s=0.004,
            echo_level_db=-15.0,
            slow_fade_depth=0.35,
            slow_fade_rate_hz=0.8,
            adc_bits=12,
            seed=args.seed,
        ),
    }
    config = FMChannelConfig(audio_sample_rate=12_500, iq_sample_rate=50_000, deviation_hz=2_500)
    generated: list[Path] = []
    mixes: dict[str, list[np.ndarray]] = {name: [] for name in conditions}
    timeline: list[tuple[int, float, float]] = []
    cursor_seconds = 0.0
    silence = np.zeros(12_800, dtype=np.float32)  # 0.8 s at 16 kHz.
    for sample_index, clip in enumerate(selected, start=1):
        clip_duration = len(clip.samples) / 16_000
        timeline.append((sample_index, cursor_seconds, clip_duration))
        audio_12k5 = resample_audio(clip.samples, 16_000, 12_500)
        for condition, impairments in conditions.items():
            if condition == "source_clean":
                recovered = clip.samples
            else:
                assert impairments is not None
                clip_impairments = ChannelImpairments(
                    **{**impairments.__dict__, "seed": args.seed + sample_index * 97}
                )
                link = simulate_frs_link(
                    audio_12k5,
                    audio_rate=12_500,
                    config=config,
                    impairments=clip_impairments,
                )
                recovered = resample_audio(link.recovered_audio, 12_500, 16_000)
            output = args.output_dir / f"sample{sample_index:02d}_{condition}.wav"
            _write_wav(output, np.asarray(recovered, dtype=np.float32))
            generated.append(output)
            mixes[condition].append(np.asarray(recovered, dtype=np.float32))
        cursor_seconds += clip_duration + len(silence) / 16_000

    for condition, segments in mixes.items():
        combined: list[np.ndarray] = []
        for index, segment in enumerate(segments):
            combined.append(segment)
            if index + 1 < len(segments):
                combined.append(silence)
        collection = args.output_dir / f"collection_{condition}.wav"
        _write_wav(collection, np.concatenate(combined))
        generated.append(collection)

    readme = args.output_dir / "README.txt"
    readme.write_text(
        "Matched listening samples\n"
        "=========================\n\n"
        "There are four source speech excerpts. For each sample number, the four WAVs\n"
        "contain the same speech under source-clean, idealized NFM, mild synthetic RF,\n"
        "and stress synthetic RF conditions. Individual files are mono PCM16 at 16 kHz.\n"
        "The four collection_*.wav files concatenate the same four utterances in the\n"
        "same order, separated by 0.8 s silence. Segment positions in those files:\n"
        + "".join(f"  sample{index:02d}: start {start:.2f}s, duration {duration:.2f}s\n" for index, start, duration in timeline)
        + "\n"
        "The source is LibriSpeech test-clean (OpenSLR SLR12), licensed CC BY 4.0.\n"
        "The numeric sample numbers are local comparison labels only; no speaker IDs,\n"
        "transcripts, paths, or real identities are included. Attribution: Vassil\n"
        "Panayotov, Guoguo Chen, Daniel Povey, and Sanjeev Khudanpur, LibriSpeech:\n"
        "An ASR corpus based on public domain audio books, ICASSP 2015.\n"
        "Dataset info/license: https://www.openslr.org/12/\n\n"
        "Synthetic link: 300-3000 Hz filtering; 300-us pre/de-emphasis; 12.5-kHz audio;\n"
        "50-ksample/s complex baseband; +/-2.5-kHz deviation; quadrature demodulation;\n"
        "idealized signed 12-bit I/Q quantization. Mild RF adds 35-dB AWGN SNR, 150-Hz\n"
        "CFO, 0.2-dB Q gain error, 0.5-degree Q phase error, 0.08-degree phase jitter,\n"
        "8-ms key-up ramp, -25-dB echo at 2 ms, and 10% slow cosine-envelope fading.\n"
        "Stress RF uses 20-dB SNR, 500-Hz CFO, 0.5-dB/1-degree I/Q errors, 0.25-degree\n"
        "jitter, 20-ms ramp, -15-dB echo at 4 ms, and 35% slow fading. These settings\n"
        "are synthetic assumptions, not measurements of a real radio or FRS channel.\n",
        encoding="utf-8",
    )
    archive = args.output_dir.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in [readme, *generated]:
            bundle.write(path, arcname=path.name)
    print(f"Wrote {len(generated)} WAVs to {args.output_dir}")
    print(f"Created {archive}")


if __name__ == "__main__":
    main()
