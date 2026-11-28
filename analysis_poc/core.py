"""Small, dependency-light contracts and evidence fusion for the FRS POC.

Labels here are anonymous model clusters, never real-world identities.  This
module does not claim that either modality can identify a person or radio.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
import math
from typing import Any


class FusionState(StrEnum):
    CORROBORATED = "corroborated"
    PROVISIONAL = "provisional"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class TransmissionEvent:
    """A single squelch-opened transmission; audio contains one speaker ideally."""

    event_id: str
    channel: int
    frequency_hz: int
    start_seconds: float
    end_seconds: float | None
    audio_path: str | None
    audio_rate_hz: int = 12_500
    iq_path: str | None = None
    iq_rate_hz: int | None = None
    iq_center_hz: int | None = None
    session_id: str | None = None

    def __post_init__(self) -> None:
        if not self.event_id:
            raise ValueError("event_id must be non-empty")
        if not 1 <= self.channel <= 22:
            raise ValueError("channel must be in [1, 22]")
        if self.frequency_hz <= 0 or self.audio_rate_hz <= 0:
            raise ValueError("frequency and audio sample rate must be positive")
        if not math.isfinite(self.start_seconds) or self.start_seconds < 0:
            raise ValueError("start_seconds must be finite and non-negative")
        if self.end_seconds is not None:
            if not math.isfinite(self.end_seconds) or self.end_seconds < self.start_seconds:
                raise ValueError("end_seconds must be finite and >= start_seconds")
        if self.iq_rate_hz is not None and self.iq_rate_hz <= 0:
            raise ValueError("iq_rate_hz must be positive when supplied")


@dataclass(frozen=True, slots=True)
class ModalityEvidence:
    """One modality's anonymous cluster observation for a transmission."""

    cluster_id: str | None = None
    confidence: float | None = None
    model: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        if self.cluster_id is None and self.confidence is not None:
            raise ValueError("confidence requires a cluster id")
        if self.cluster_id is not None and not self.cluster_id:
            raise ValueError("cluster_id must be non-empty when supplied")
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be in [0, 1]")


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """Stored result; `operator_cluster` is only a local anonymous grouping."""

    event_id: str
    voice: ModalityEvidence
    radio: ModalityEvidence
    fusion: FusionState
    operator_cluster: str | None = None
    created_utc: str = ""
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["fusion"] = self.fusion.value
        return value


def fuse_evidence(
    voice: ModalityEvidence,
    radio: ModalityEvidence,
    *,
    minimum_confidence: float = 0.70,
    minimum_repeated_pairs: int = 3,
    matching_pair_observations: int = 0,
    radio_pair_purity: float = 0.0,
    voice_pair_purity: float = 0.0,
    conflicting_radio_pair: bool = False,
    conflicting_voice_pair: bool = False,
) -> FusionState:
    """Fuse modality clusters only after observing their co-occurrence history.

    Voice and radio cluster IDs are different namespaces and cannot be compared
    directly. This rule uses repeated co-occurrence and association purity; its
    defaults are conservative POC heuristics, not calibrated probabilities.
    """
    if not 0.0 <= minimum_confidence <= 1.0:
        raise ValueError("minimum_confidence must be in [0, 1]")
    good_voice = (
        voice.cluster_id is not None and voice.confidence is not None
        and voice.confidence >= minimum_confidence
    )
    good_radio = (
        radio.cluster_id is not None and radio.confidence is not None
        and radio.confidence >= minimum_confidence
    )
    if not good_voice and not good_radio:
        return FusionState.UNKNOWN
    if good_voice != good_radio:
        return FusionState.PROVISIONAL
    if conflicting_radio_pair or conflicting_voice_pair:
        return FusionState.CONFLICT
    if (matching_pair_observations >= minimum_repeated_pairs
            and radio_pair_purity >= 0.80 and voice_pair_purity >= 0.80):
        return FusionState.CORROBORATED
    return FusionState.PROVISIONAL


class IdentityLinker:
    """Accumulate anonymous voice↔radio co-occurrence evidence in a session."""

    def __init__(self, minimum_confidence: float = 0.70,
                 minimum_repeated_pairs: int = 3):
        if not 0.0 <= minimum_confidence <= 1.0:
            raise ValueError("minimum_confidence must be in [0, 1]")
        if minimum_repeated_pairs < 2:
            raise ValueError("minimum_repeated_pairs must be at least 2")
        self.minimum_confidence = minimum_confidence
        self.minimum_repeated_pairs = minimum_repeated_pairs
        self.radio_to_voice: dict[str, dict[str, int]] = {}
        self.voice_to_radio: dict[str, dict[str, int]] = {}
        self.operator_ids: dict[tuple[str, str], str] = {}
        self._next_operator = 1

    @staticmethod
    def _increment(table: dict[str, dict[str, int]], key: str, value: str) -> None:
        counts = table.setdefault(key, {})
        counts[value] = counts.get(value, 0) + 1

    def observe(self, event_id: str, voice: ModalityEvidence,
                radio: ModalityEvidence) -> AnalysisResult:
        good_voice = (voice.cluster_id is not None and voice.confidence is not None
                      and voice.confidence >= self.minimum_confidence)
        good_radio = (radio.cluster_id is not None and radio.confidence is not None
                      and radio.confidence >= self.minimum_confidence)
        if not (good_voice and good_radio):
            fusion = fuse_evidence(
                voice, radio, minimum_confidence=self.minimum_confidence)
            return AnalysisResult(event_id, voice, radio, fusion)

        voice_id = voice.cluster_id
        radio_id = radio.cluster_id
        assert voice_id is not None and radio_id is not None
        previous_radio_voices = self.radio_to_voice.get(radio_id, {})
        previous_voice_radios = self.voice_to_radio.get(voice_id, {})
        conflict_r = bool(previous_radio_voices and voice_id not in previous_radio_voices)
        conflict_v = bool(previous_voice_radios and radio_id not in previous_voice_radios)
        self._increment(self.radio_to_voice, radio_id, voice_id)
        self._increment(self.voice_to_radio, voice_id, radio_id)
        pair_count = self.radio_to_voice[radio_id][voice_id]
        radio_total = sum(self.radio_to_voice[radio_id].values())
        voice_total = sum(self.voice_to_radio[voice_id].values())
        radio_purity = pair_count / radio_total
        voice_purity = pair_count / voice_total
        fusion = fuse_evidence(
            voice,
            radio,
            minimum_confidence=self.minimum_confidence,
            minimum_repeated_pairs=self.minimum_repeated_pairs,
            matching_pair_observations=pair_count,
            radio_pair_purity=radio_purity,
            voice_pair_purity=voice_purity,
            conflicting_radio_pair=conflict_r,
            conflicting_voice_pair=conflict_v,
        )
        operator_cluster = None
        if fusion == FusionState.CORROBORATED:
            pair = (radio_id, voice_id)
            if pair not in self.operator_ids:
                self.operator_ids[pair] = f"operator_{self._next_operator:03d}"
                self._next_operator += 1
            operator_cluster = self.operator_ids[pair]
        return AnalysisResult(event_id, voice, radio, fusion, operator_cluster)
