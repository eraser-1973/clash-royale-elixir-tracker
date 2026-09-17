"""Immutable, continuous mappings from monotonic time to match time."""

from dataclasses import dataclass
from enum import Enum
from math import isfinite

from cr_elixir_tracker.domain.ids import ClockDecisionId, ClockObservationId


def _require_integer(value: int, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")


@dataclass(frozen=True, slots=True)
class ClockSegment:
    """A positive rational rate, active until the next segment's anchor."""

    monotonic_anchor_ns: int
    match_anchor_ns: int
    rate_numerator: int
    rate_denominator: int

    def __post_init__(self) -> None:
        for name in (
            "monotonic_anchor_ns", "match_anchor_ns",
            "rate_numerator", "rate_denominator",
        ):
            _require_integer(getattr(self, name), name)
        if self.rate_numerator <= 0 or self.rate_denominator <= 0:
            raise ValueError("rate numerator and denominator must be positive")


def _project_segment(segment: ClockSegment, monotonic_ns: int) -> int:
    return segment.match_anchor_ns + (
        (monotonic_ns - segment.monotonic_anchor_ns)
        * segment.rate_numerator
        // segment.rate_denominator
    )


@dataclass(frozen=True, slots=True)
class ClockModelState:
    """Ordered half-open segments with exactly continuous integer anchors."""

    segments: tuple[ClockSegment, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "segments", tuple(self.segments))
        if not self.segments:
            raise ValueError("at least one clock segment is required")
        if any(not isinstance(segment, ClockSegment) for segment in self.segments):
            raise TypeError("segments must contain ClockSegment values")
        for previous, current in zip(self.segments, self.segments[1:]):
            if current.monotonic_anchor_ns <= previous.monotonic_anchor_ns:
                raise ValueError("segment anchors must be strictly increasing")
            if current.match_anchor_ns != _project_segment(
                previous, current.monotonic_anchor_ns
            ):
                raise ValueError("segment mappings must be continuous")

    @classmethod
    def initial(cls, started_at_monotonic_ns: int) -> "ClockModelState":
        return cls((ClockSegment(started_at_monotonic_ns, 0, 1, 1),))

    def project(self, monotonic_ns: int) -> int:
        """Project using integer floor division; reject time before the start."""
        _require_integer(monotonic_ns, "monotonic_ns")
        if monotonic_ns < self.segments[0].monotonic_anchor_ns:
            raise ValueError("cannot project before the first segment anchor")
        for segment in reversed(self.segments):
            if monotonic_ns >= segment.monotonic_anchor_ns:
                return _project_segment(segment, monotonic_ns)
        raise AssertionError("validated clock must have an active segment")

    def append_continuous_segment(
        self, update_ns: int, rate_numerator: int, rate_denominator: int
    ) -> "ClockModelState":
        """Return a new clock preserving the old projection at the new anchor."""
        _require_integer(update_ns, "update_ns")
        if update_ns <= self.segments[-1].monotonic_anchor_ns:
            raise ValueError("segment anchors must be strictly increasing")
        segment = ClockSegment(
            update_ns, self.project(update_ns), rate_numerator, rate_denominator
        )
        return ClockModelState((*self.segments, segment))


@dataclass(frozen=True, slots=True)
class OcrObservationFact:
    """Raw timer observation without an asserted effective match time."""

    observation_id: ClockObservationId
    captured_monotonic_ns: int
    displayed_seconds: int | None
    confidence: float
    phase_hint: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.observation_id, ClockObservationId):
            raise TypeError("observation_id must be a ClockObservationId")
        _require_integer(self.captured_monotonic_ns, "captured_monotonic_ns")
        if self.captured_monotonic_ns < 0:
            raise ValueError("captured_monotonic_ns must be non-negative")
        if self.displayed_seconds is not None:
            _require_integer(self.displayed_seconds, "displayed_seconds")
            if self.displayed_seconds < 0:
                raise ValueError("displayed_seconds must be non-negative")
        if type(self.confidence) not in (int, float):
            raise TypeError("confidence must be a finite number")
        if not isfinite(self.confidence) or not 0 <= self.confidence <= 1:
            raise ValueError("confidence must be finite and between zero and one")
        if self.phase_hint is not None and type(self.phase_hint) is not str:
            raise TypeError("phase_hint must be a string or None")


class TimeSyncDisposition(str, Enum):
    """Stable outcomes that the synchronization policy may record."""

    ACCEPT = "accept"
    ACCEPT_WITH_LIMIT = "accept_with_limit"
    REJECT = "reject"


@dataclass(frozen=True, slots=True)
class TimeSyncDecisionFact:
    """Immutable synchronization decision with its complete resulting state."""

    decision_id: ClockDecisionId
    observation_id: ClockObservationId
    disposition: TimeSyncDisposition
    reason: str
    residual_ns: int
    requested_correction_ns: int
    applied_correction_ns: int
    previous_clock_revision: int
    resulting_clock_revision: int
    resulting_clock_state: ClockModelState

    def __post_init__(self) -> None:
        if not isinstance(self.decision_id, ClockDecisionId):
            raise TypeError("decision_id must be a ClockDecisionId")
        if not isinstance(self.observation_id, ClockObservationId):
            raise TypeError("observation_id must be a ClockObservationId")
        if not isinstance(self.disposition, TimeSyncDisposition):
            raise TypeError("disposition must be a TimeSyncDisposition")
        if type(self.reason) is not str:
            raise TypeError("reason must be a string")
        for name in (
            "residual_ns",
            "requested_correction_ns",
            "applied_correction_ns",
            "previous_clock_revision",
            "resulting_clock_revision",
        ):
            _require_integer(getattr(self, name), name)
        if self.previous_clock_revision < 0 or self.resulting_clock_revision < 0:
            raise ValueError("clock revisions must be non-negative")
        if not isinstance(self.resulting_clock_state, ClockModelState):
            raise TypeError("resulting_clock_state must be a ClockModelState")
