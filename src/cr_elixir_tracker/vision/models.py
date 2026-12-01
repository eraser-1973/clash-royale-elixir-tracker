"""Immutable data contracts for the pure Vision core."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from types import MappingProxyType
from typing import Mapping

import numpy as np


def _nonempty(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _nonnegative_int(value: int, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")
    if value < 0:
        raise ValueError(f"{name} must be non-negative")


def _confidence(value: float, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")
    if not isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{name} must be finite and between zero and one")


def _session(session_id: str | None, generation: int | None) -> None:
    if (session_id is None) != (generation is None):
        raise ValueError("session_id and generation must be supplied together")
    if session_id is not None:
        _nonempty(session_id, "session_id")
        _nonnegative_int(generation, "generation")


def _freeze(value: object) -> object:
    """Detach diagnostic containers from their mutable caller-owned inputs."""
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze(item) for item in value)
    if isinstance(value, np.generic):
        return _freeze(value.item())
    if value is None or isinstance(value, (str, bytes, bool, int, float)):
        return value
    raise TypeError("diagnostics must contain immutable scalar or container values")


def _freeze_scores(scores: object) -> tuple[tuple[str, float], ...]:
    if not isinstance(scores, (tuple, list)):
        raise TypeError("top_scores must be a sequence")
    frozen = []
    for entry in scores:
        if not isinstance(entry, (tuple, list)) or len(entry) != 2:
            raise ValueError("each top score must be a card ID and numeric score")
        card_id, score = entry
        _nonempty(card_id, "top score card_id")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise TypeError("top score must be numeric")
        if not isfinite(score):
            raise ValueError("top score must be finite")
        frozen.append((card_id, float(score)))
    return tuple(frozen)


def _validate_candidate_times(
    first_observed: int, onset: int, last_evidence: int, capture: int, duration: int
) -> None:
    for name, value in (
        ("first_observed_at_monotonic_ns", first_observed),
        ("candidate_onset_monotonic_ns", onset),
        ("last_evidence_captured_at_monotonic_ns", last_evidence),
        ("captured_at_monotonic_ns", capture),
        ("evidence_duration_ns", duration),
    ):
        _nonnegative_int(value, name)
    if not first_observed <= onset <= last_evidence <= capture:
        raise ValueError("candidate capture times must be ordered")
    if duration != last_evidence - onset:
        raise ValueError("evidence_duration_ns must equal last evidence minus onset")


@dataclass(frozen=True, slots=True)
class FramePacket:
    """A BGR frame whose pixels cannot be changed through any NumPy alias."""

    frame_id: str
    session_id: str | None
    generation: int | None
    captured_at_monotonic_ns: int
    source_sequence: int
    image: np.ndarray
    profile_id: str

    @classmethod
    def create(
        cls,
        frame_id: str,
        session_id: str | None,
        generation: int | None,
        captured_at_monotonic_ns: int,
        source_sequence: int,
        image: np.ndarray,
        profile_id: str,
    ) -> FramePacket:
        return cls(
            frame_id, session_id, generation, captured_at_monotonic_ns,
            source_sequence, image, profile_id,
        )

    def __post_init__(self) -> None:
        _nonempty(self.frame_id, "frame_id")
        _nonempty(self.profile_id, "profile_id")
        _session(self.session_id, self.generation)
        _nonnegative_int(self.captured_at_monotonic_ns, "captured_at_monotonic_ns")
        _nonnegative_int(self.source_sequence, "source_sequence")
        if (
            not isinstance(self.image, np.ndarray)
            or self.image.dtype != np.uint8
            or self.image.ndim != 3
            or self.image.shape[2] != 3
            or self.image.shape[0] == 0
            or self.image.shape[1] == 0
        ):
            raise ValueError("image must be a non-empty HxWx3 BGR uint8 array")
        # Bytes own the copied pixels and are intrinsically immutable. A NumPy
        # writeable flag alone can be toggled back on by a downstream consumer.
        owned = np.frombuffer(self.image.tobytes(order="C"), dtype=np.uint8)
        object.__setattr__(self, "image", owned.reshape(self.image.shape))


@dataclass(frozen=True, slots=True)
class CandidateEvidence:
    """Candidate state and event evidence, expressed only in capture time."""

    candidate_id: str
    frame_id: str
    session_id: str | None
    generation: int | None
    source_sequence: int
    profile_id: str
    first_observed_at_monotonic_ns: int
    candidate_onset_monotonic_ns: int
    last_evidence_captured_at_monotonic_ns: int
    captured_at_monotonic_ns: int
    evidence_duration_ns: int
    lifecycle_outcome: str
    event_confidence: float
    diagnostics: Mapping[str, object]

    def __post_init__(self) -> None:
        _nonempty(self.candidate_id, "candidate_id")
        _nonempty(self.frame_id, "frame_id")
        _session(self.session_id, self.generation)
        _nonnegative_int(self.source_sequence, "source_sequence")
        _nonempty(self.profile_id, "profile_id")
        _nonempty(self.lifecycle_outcome, "lifecycle_outcome")
        _confidence(self.event_confidence, "event_confidence")
        _validate_candidate_times(
            self.first_observed_at_monotonic_ns,
            self.candidate_onset_monotonic_ns,
            self.last_evidence_captured_at_monotonic_ns,
            self.captured_at_monotonic_ns,
            self.evidence_duration_ns,
        )
        object.__setattr__(self, "diagnostics", _freeze(self.diagnostics))


@dataclass(frozen=True, slots=True)
class RecognitionResult:
    """Card recognition independent of event detection and acceptance policy."""

    predicted_card_id: str | None
    card_confidence: float
    top_scores: tuple[tuple[str, float], ...]
    margin: float
    diagnostics: Mapping[str, object]

    @property
    def top1_score(self) -> float | None:
        return self.top_scores[0][1] if self.top_scores else None

    @property
    def top2_score(self) -> float | None:
        return self.top_scores[1][1] if len(self.top_scores) > 1 else None

    def __post_init__(self) -> None:
        if self.predicted_card_id is not None:
            _nonempty(self.predicted_card_id, "predicted_card_id")
        _confidence(self.card_confidence, "card_confidence")
        if isinstance(self.margin, bool) or not isinstance(self.margin, (int, float)):
            raise TypeError("margin must be numeric")
        if not isfinite(self.margin):
            raise ValueError("margin must be finite")
        object.__setattr__(self, "top_scores", _freeze_scores(self.top_scores))
        object.__setattr__(self, "diagnostics", _freeze(self.diagnostics))


@dataclass(frozen=True, slots=True)
class VisionOutput:
    """Final Vision observation for an external application adapter."""

    @property
    def insufficient_patch_quality(self) -> bool:
        return (self.predicted_card_id is None and
                self.diagnostics.get("recognition", {}).get("reason") == "insufficient_patch_quality")

    frame_id: str
    candidate_id: str
    session_id: str | None
    generation: int | None
    source_sequence: int
    profile_id: str
    first_observed_at_monotonic_ns: int
    candidate_onset_monotonic_ns: int
    estimated_play_at_monotonic_ns: int
    last_evidence_captured_at_monotonic_ns: int
    captured_at_monotonic_ns: int
    emitted_at_monotonic_ns: int
    evidence_duration_ns: int
    lifecycle_outcome: str
    predicted_card_id: str | None
    event_confidence: float
    card_confidence: float
    combined_confidence: float
    top_scores: tuple[tuple[str, float], ...]
    diagnostics: Mapping[str, object]

    def __post_init__(self) -> None:
        _nonempty(self.frame_id, "frame_id")
        _nonempty(self.candidate_id, "candidate_id")
        _nonempty(self.profile_id, "profile_id")
        _session(self.session_id, self.generation)
        _nonnegative_int(self.source_sequence, "source_sequence")
        _nonempty(self.lifecycle_outcome, "lifecycle_outcome")
        if self.predicted_card_id is not None:
            _nonempty(self.predicted_card_id, "predicted_card_id")
        for name in ("event_confidence", "card_confidence", "combined_confidence"):
            _confidence(getattr(self, name), name)
        _validate_candidate_times(
            self.first_observed_at_monotonic_ns,
            self.candidate_onset_monotonic_ns,
            self.last_evidence_captured_at_monotonic_ns,
            self.captured_at_monotonic_ns,
            self.evidence_duration_ns,
        )
        _nonnegative_int(self.estimated_play_at_monotonic_ns, "estimated_play_at_monotonic_ns")
        _nonnegative_int(self.emitted_at_monotonic_ns, "emitted_at_monotonic_ns")
        if self.estimated_play_at_monotonic_ns > self.last_evidence_captured_at_monotonic_ns:
            raise ValueError("estimated play must not follow the last evidence")
        if self.emitted_at_monotonic_ns < self.captured_at_monotonic_ns:
            raise ValueError("emitted time must not precede capture time")
        object.__setattr__(self, "top_scores", _freeze_scores(self.top_scores))
        object.__setattr__(self, "diagnostics", _freeze(self.diagnostics))
