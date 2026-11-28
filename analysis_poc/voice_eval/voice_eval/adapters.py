"""Backend-neutral interfaces and one-clip evaluation orchestration."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .audio import FRS_AUDIO_RATE, prepare_audio


@runtime_checkable
class SpeakerEmbedder(Protocol):
    """A backend that maps one mono clip to a speaker embedding."""

    def embed(self, samples: Sequence[float], sample_rate: int) -> Sequence[float]: ...


@runtime_checkable
class Transcriber(Protocol):
    """A backend that returns text for one mono clip."""

    def transcribe(self, samples: Sequence[float], sample_rate: int) -> str: ...


@dataclass(frozen=True)
class AnalysisResult:
    clip_id: str
    sample_rate: int
    sample_count: int
    pseudonymous_label: str | None
    embedding: tuple[float, ...] | None
    transcript: str | None


def analyze_clip(
    *,
    clip_id: str,
    samples: Sequence[float],
    source_rate: int,
    embedder: SpeakerEmbedder | None = None,
    transcriber: Transcriber | None = None,
    pseudonymous_label: str | None = None,
    frs_bandlimit: bool = True,
) -> AnalysisResult:
    """Prepare a clip and pass it to optional model adapters.

    The label is only copied from caller-supplied, authorized metadata. This
    function does not infer, search for, or resolve an identity. Applications
    should use local pseudonyms such as ``spk_001`` rather than names/accounts.
    """
    if not clip_id:
        raise ValueError("clip_id must not be empty")
    if pseudonymous_label is not None and not pseudonymous_label.strip():
        raise ValueError("pseudonymous_label must be non-empty when supplied")

    prepared = prepare_audio(
        samples,
        source_rate,
        target_rate=FRS_AUDIO_RATE,
        frs_bandlimit=frs_bandlimit,
    )
    embedding = None if embedder is None else tuple(float(x) for x in embedder.embed(prepared, FRS_AUDIO_RATE))
    transcript = None if transcriber is None else transcriber.transcribe(prepared, FRS_AUDIO_RATE)
    return AnalysisResult(
        clip_id=clip_id,
        sample_rate=FRS_AUDIO_RATE,
        sample_count=len(prepared),
        pseudonymous_label=pseudonymous_label,
        embedding=embedding,
        transcript=transcript,
    )
