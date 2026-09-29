"""Immutable append-only facts that are folded into the event timeline."""

from dataclasses import dataclass
from fractions import Fraction
from uuid import UUID

from cr_elixir_tracker.domain.ids import (
    ActionId,
    DecisionId,
    DetectionId,
    EventId,
    SessionId,
)
from cr_elixir_tracker.domain.time_values import MatchTimeNs, MonotonicNs


_DECISION_ROUTES = frozenset({"AUTO_ACCEPTED", "PENDING_REVIEW", "RECORD_ONLY"})


def _require_typed_id(value: object, expected_type: type, name: str) -> None:
    if not isinstance(value, expected_type):
        raise TypeError(f"{name} must be an {expected_type.__name__}")
    if type(value.value) is not UUID:
        raise TypeError(f"{name} must contain an exact UUID value")


def _require_integer(value: object, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")


def _require_positive_integer(value: object, name: str) -> None:
    _require_integer(value, name)
    if value <= 0:
        raise ValueError(f"{name} must be positive")


def _require_non_negative_integer(value: object, name: str) -> None:
    _require_integer(value, name)
    if value < 0:
        raise ValueError(f"{name} must be non-negative")


def _require_optional_non_empty_string(value: object, name: str) -> None:
    if value is None:
        return
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string or None")


def _require_non_empty_string(value: object, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _require_confidence(value: object, name: str) -> None:
    if type(value) is not Fraction:
        raise TypeError(f"{name} must be a Fraction")
    if not Fraction(0) <= value <= Fraction(1):
        raise ValueError(f"{name} must be between zero and one")


def _validate_record_context(
    session_id: object, generation: object, runtime_sequence: object
) -> None:
    _require_typed_id(session_id, SessionId, "session_id")
    _require_positive_integer(generation, "generation")
    _require_positive_integer(runtime_sequence, "runtime_sequence")


def _validate_source_command_id(source_command_id: object) -> None:
    _require_optional_non_empty_string(source_command_id, "source_command_id")


def _validate_action_context(
    *,
    session_id: object,
    generation: object,
    runtime_sequence: object,
    action_id: object,
    occurred_monotonic_ns: object,
    action_config_ref: object,
    source_command_id: object,
) -> None:
    _validate_record_context(session_id, generation, runtime_sequence)
    _require_typed_id(action_id, ActionId, "action_id")
    _require_non_negative_integer(occurred_monotonic_ns, "occurred_monotonic_ns")
    _require_non_empty_string(action_config_ref, "action_config_ref")
    _validate_source_command_id(source_command_id)


def _validate_warnings(warnings: object) -> None:
    if type(warnings) is not tuple:
        raise TypeError("auto_blocking_warnings must be a tuple")
    for warning in warnings:
        _require_non_empty_string(warning, "auto_blocking_warnings item")


@dataclass(frozen=True, slots=True)
class RawDetectionFact:
    """Vision evidence exactly as observed, before any decision or correction."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    detection_id: DetectionId
    estimated_play_monotonic_ns: MonotonicNs
    emitted_monotonic_ns: MonotonicNs
    predicted_card_id: str | None
    event_confidence: Fraction
    card_confidence: Fraction
    combined_confidence: Fraction
    vision_config_ref: str
    clock_revision: int
    structural_valid: bool = True
    auto_blocking_warnings: tuple[str, ...] = ()
    duplicate_of_detection_id: DetectionId | None = None
    diagnostic_ref: str | None = None
    source_command_id: str | None = None

    def __post_init__(self) -> None:
        _validate_record_context(
            self.session_id, self.generation, self.runtime_sequence
        )
        _require_typed_id(self.detection_id, DetectionId, "detection_id")
        _require_non_negative_integer(
            self.estimated_play_monotonic_ns, "estimated_play_monotonic_ns"
        )
        _require_non_negative_integer(
            self.emitted_monotonic_ns, "emitted_monotonic_ns"
        )
        if self.emitted_monotonic_ns < self.estimated_play_monotonic_ns:
            raise ValueError(
                "emitted_monotonic_ns must not precede estimated_play_monotonic_ns"
            )
        _require_optional_non_empty_string(
            self.predicted_card_id, "predicted_card_id"
        )
        for name in (
            "event_confidence",
            "card_confidence",
            "combined_confidence",
        ):
            _require_confidence(getattr(self, name), name)
        _require_non_empty_string(self.vision_config_ref, "vision_config_ref")
        _require_non_negative_integer(self.clock_revision, "clock_revision")
        if type(self.structural_valid) is not bool:
            raise TypeError("structural_valid must be a boolean")
        _validate_warnings(self.auto_blocking_warnings)
        if self.duplicate_of_detection_id is not None:
            _require_typed_id(
                self.duplicate_of_detection_id,
                DetectionId,
                "duplicate_of_detection_id",
            )
        _require_optional_non_empty_string(self.diagnostic_ref, "diagnostic_ref")
        _validate_source_command_id(self.source_command_id)


@dataclass(frozen=True, slots=True)
class DetectionDecisionFact:
    """Recorded confidence-policy outcome and the evidence used to reach it."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    decision_id: DecisionId
    detection_id: DetectionId
    event_id: EventId
    decided_at_monotonic_ns: MonotonicNs
    route: str
    event_confidence: Fraction
    card_confidence: Fraction
    combined_confidence: Fraction
    policy_ref: str
    auto_accept_threshold: Fraction
    review_threshold: Fraction
    structural_valid: bool = True
    auto_blocking_warnings: tuple[str, ...] = ()
    duplicate_of_detection_id: DetectionId | None = None
    source_command_id: str | None = None

    def __post_init__(self) -> None:
        _validate_record_context(
            self.session_id, self.generation, self.runtime_sequence
        )
        _require_typed_id(self.decision_id, DecisionId, "decision_id")
        _require_typed_id(self.detection_id, DetectionId, "detection_id")
        _require_typed_id(self.event_id, EventId, "event_id")
        _require_non_negative_integer(
            self.decided_at_monotonic_ns, "decided_at_monotonic_ns"
        )
        if not isinstance(self.route, str):
            raise TypeError("route must be a string decision route")
        if self.route not in _DECISION_ROUTES:
            raise ValueError("route must be a known decision route")
        for name in (
            "event_confidence",
            "card_confidence",
            "combined_confidence",
            "auto_accept_threshold",
            "review_threshold",
        ):
            _require_confidence(getattr(self, name), name)
        if self.review_threshold > self.auto_accept_threshold:
            raise ValueError(
                "review_threshold must not exceed auto_accept_threshold"
            )
        _require_non_empty_string(self.policy_ref, "policy_ref")
        if type(self.structural_valid) is not bool:
            raise TypeError("structural_valid must be a boolean")
        _validate_warnings(self.auto_blocking_warnings)
        if self.duplicate_of_detection_id is not None:
            _require_typed_id(
                self.duplicate_of_detection_id,
                DetectionId,
                "duplicate_of_detection_id",
            )
        _validate_source_command_id(self.source_command_id)


@dataclass(frozen=True, slots=True)
class UserReviewActionFact:
    """A user's confirmation or rejection of one reviewable decision."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    action_id: ActionId
    event_id: EventId
    decision_id: DecisionId
    occurred_monotonic_ns: MonotonicNs
    confirmed: bool
    action_config_ref: str
    source_command_id: str | None

    def __post_init__(self) -> None:
        _validate_action_context(
            session_id=self.session_id,
            generation=self.generation,
            runtime_sequence=self.runtime_sequence,
            action_id=self.action_id,
            occurred_monotonic_ns=self.occurred_monotonic_ns,
            action_config_ref=self.action_config_ref,
            source_command_id=self.source_command_id,
        )
        _require_typed_id(self.event_id, EventId, "event_id")
        _require_typed_id(self.decision_id, DecisionId, "decision_id")
        if type(self.confirmed) is not bool:
            raise TypeError("confirmed must be a boolean")


@dataclass(frozen=True, slots=True)
class UserCorrectionFact:
    """A card and/or effective-time correction for an existing event."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    action_id: ActionId
    event_id: EventId
    occurred_monotonic_ns: MonotonicNs
    replacement_card_id: str | None
    corrected_match_time_ns: MatchTimeNs | None
    action_config_ref: str
    source_command_id: str | None

    def __post_init__(self) -> None:
        _validate_action_context(
            session_id=self.session_id,
            generation=self.generation,
            runtime_sequence=self.runtime_sequence,
            action_id=self.action_id,
            occurred_monotonic_ns=self.occurred_monotonic_ns,
            action_config_ref=self.action_config_ref,
            source_command_id=self.source_command_id,
        )
        _require_typed_id(self.event_id, EventId, "event_id")
        _require_optional_non_empty_string(
            self.replacement_card_id, "replacement_card_id"
        )
        if self.corrected_match_time_ns is not None:
            _require_non_negative_integer(
                self.corrected_match_time_ns, "corrected_match_time_ns"
            )
        if (
            self.replacement_card_id is None
            and self.corrected_match_time_ns is None
        ):
            raise ValueError(
                "a replacement card or corrected match time is required"
            )


@dataclass(frozen=True, slots=True)
class ManualEventAddedFact:
    """A user-created play event with no fabricated detection lineage."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    action_id: ActionId
    event_id: EventId
    occurred_monotonic_ns: MonotonicNs
    card_id: str
    effective_match_time_ns: MatchTimeNs
    action_config_ref: str
    source_command_id: str | None

    def __post_init__(self) -> None:
        _validate_action_context(
            session_id=self.session_id,
            generation=self.generation,
            runtime_sequence=self.runtime_sequence,
            action_id=self.action_id,
            occurred_monotonic_ns=self.occurred_monotonic_ns,
            action_config_ref=self.action_config_ref,
            source_command_id=self.source_command_id,
        )
        _require_typed_id(self.event_id, EventId, "event_id")
        _require_non_empty_string(self.card_id, "card_id")
        _require_non_negative_integer(
            self.effective_match_time_ns, "effective_match_time_ns"
        )


@dataclass(frozen=True, slots=True)
class EventWithdrawalFact:
    """A user action that makes an existing event ineffective."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    action_id: ActionId
    event_id: EventId
    occurred_monotonic_ns: MonotonicNs
    action_config_ref: str
    source_command_id: str | None

    def __post_init__(self) -> None:
        _validate_action_context(
            session_id=self.session_id,
            generation=self.generation,
            runtime_sequence=self.runtime_sequence,
            action_id=self.action_id,
            occurred_monotonic_ns=self.occurred_monotonic_ns,
            action_config_ref=self.action_config_ref,
            source_command_id=self.source_command_id,
        )
        _require_typed_id(self.event_id, EventId, "event_id")


@dataclass(frozen=True, slots=True)
class EventRestoredFact:
    """A user action that restores an existing withdrawn event."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    action_id: ActionId
    event_id: EventId
    occurred_monotonic_ns: MonotonicNs
    action_config_ref: str
    source_command_id: str | None

    def __post_init__(self) -> None:
        _validate_action_context(
            session_id=self.session_id,
            generation=self.generation,
            runtime_sequence=self.runtime_sequence,
            action_id=self.action_id,
            occurred_monotonic_ns=self.occurred_monotonic_ns,
            action_config_ref=self.action_config_ref,
            source_command_id=self.source_command_id,
        )
        _require_typed_id(self.event_id, EventId, "event_id")


@dataclass(frozen=True, slots=True)
class UserActionRevertedFact:
    """An appended request to cancel one earlier non-revert user action."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    action_id: ActionId
    target_action_id: ActionId
    occurred_monotonic_ns: MonotonicNs
    action_config_ref: str
    source_command_id: str | None

    def __post_init__(self) -> None:
        _validate_action_context(
            session_id=self.session_id,
            generation=self.generation,
            runtime_sequence=self.runtime_sequence,
            action_id=self.action_id,
            occurred_monotonic_ns=self.occurred_monotonic_ns,
            action_config_ref=self.action_config_ref,
            source_command_id=self.source_command_id,
        )
        _require_typed_id(
            self.target_action_id, ActionId, "target_action_id"
        )
