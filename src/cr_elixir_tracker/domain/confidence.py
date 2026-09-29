"""Pure confidence policy for routing raw detections."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from uuid import UUID

from cr_elixir_tracker.domain.ids import DecisionId, EventId
from cr_elixir_tracker.domain.timeline_facts import (
    DetectionDecisionFact,
    RawDetectionFact,
)


class DecisionRoute(StrEnum):
    """Routes supported by :class:`DetectionDecisionFact`."""

    AUTO_ACCEPTED = "AUTO_ACCEPTED"
    PENDING_REVIEW = "PENDING_REVIEW"
    RECORD_ONLY = "RECORD_ONLY"


def _require_non_empty_string(value: object, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _require_confidence(value: object, name: str) -> None:
    if type(value) is not Fraction:
        raise TypeError(f"{name} must be a Fraction")
    if not Fraction(0) <= value <= Fraction(1):
        raise ValueError(f"{name} must be between zero and one")


def _require_typed_id(value: object, expected_type: type, name: str) -> None:
    if not isinstance(value, expected_type):
        raise TypeError(f"{name} must be a {expected_type.__name__}")
    if type(value.value) is not UUID:
        raise TypeError(f"{name} must contain an exact UUID value")


def _require_integer(value: object, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")


@dataclass(frozen=True, slots=True)
class ConfidencePolicy:
    """Exact shared thresholds applied independently to every score."""

    policy_ref: str
    auto_accept_threshold: Fraction
    review_threshold: Fraction

    def __post_init__(self) -> None:
        _require_non_empty_string(self.policy_ref, "policy_ref")
        _require_confidence(
            self.auto_accept_threshold, "auto_accept_threshold"
        )
        _require_confidence(self.review_threshold, "review_threshold")
        if self.review_threshold > self.auto_accept_threshold:
            raise ValueError(
                "review_threshold must not exceed auto_accept_threshold"
            )


@dataclass(frozen=True, slots=True)
class DecisionContext:
    """Coordinator-owned identity, ordering, and time for a decision fact."""

    decision_id: DecisionId
    event_id: EventId
    runtime_sequence: int
    decided_at_monotonic_ns: int

    def __post_init__(self) -> None:
        _require_typed_id(self.decision_id, DecisionId, "decision_id")
        _require_typed_id(self.event_id, EventId, "event_id")
        _require_integer(self.runtime_sequence, "runtime_sequence")
        if self.runtime_sequence <= 0:
            raise ValueError("runtime_sequence must be positive")
        _require_integer(
            self.decided_at_monotonic_ns, "decided_at_monotonic_ns"
        )
        if self.decided_at_monotonic_ns < 0:
            raise ValueError("decided_at_monotonic_ns must be non-negative")


def _route_detection(
    raw: RawDetectionFact, policy: ConfidencePolicy
) -> DecisionRoute:
    if raw.event_confidence < policy.review_threshold:
        return DecisionRoute.RECORD_ONLY

    scores = (
        raw.event_confidence,
        raw.card_confidence,
        raw.combined_confidence,
    )
    if any(score < policy.review_threshold for score in scores):
        return DecisionRoute.RECORD_ONLY

    if raw.predicted_card_id is None:
        return DecisionRoute.PENDING_REVIEW

    auto_blocked = (
        not raw.structural_valid
        or bool(raw.auto_blocking_warnings)
        or raw.duplicate_of_detection_id is not None
    )
    if (
        all(score >= policy.auto_accept_threshold for score in scores)
        and not auto_blocked
    ):
        return DecisionRoute.AUTO_ACCEPTED

    return DecisionRoute.PENDING_REVIEW


def decide_detection(
    raw: RawDetectionFact,
    policy: ConfidencePolicy,
    context: DecisionContext,
) -> DetectionDecisionFact:
    """Return the deterministic policy decision for one immutable detection."""

    if not isinstance(raw, RawDetectionFact):
        raise TypeError("raw must be a RawDetectionFact")
    if not isinstance(policy, ConfidencePolicy):
        raise TypeError("policy must be a ConfidencePolicy")
    if not isinstance(context, DecisionContext):
        raise TypeError("context must be a DecisionContext")

    return DetectionDecisionFact(
        session_id=raw.session_id,
        generation=raw.generation,
        runtime_sequence=context.runtime_sequence,
        decision_id=context.decision_id,
        detection_id=raw.detection_id,
        event_id=context.event_id,
        decided_at_monotonic_ns=context.decided_at_monotonic_ns,
        route=_route_detection(raw, policy),
        event_confidence=raw.event_confidence,
        card_confidence=raw.card_confidence,
        combined_confidence=raw.combined_confidence,
        policy_ref=policy.policy_ref,
        auto_accept_threshold=policy.auto_accept_threshold,
        review_threshold=policy.review_threshold,
        structural_valid=raw.structural_valid,
        auto_blocking_warnings=raw.auto_blocking_warnings,
        duplicate_of_detection_id=raw.duplicate_of_detection_id,
        source_command_id=raw.source_command_id,
    )
