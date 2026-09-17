"""Clock API; synchronization policy will be implemented separately."""

from dataclasses import dataclass
from enum import Enum

from cr_elixir_tracker.domain.clock_facts import (
    ClockModelState,
    ClockSegment,
    OcrObservationFact,
)


def _require_integer(value: int, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")


@dataclass(frozen=True, slots=True)
class ObservedMatchInterval:
    """A half-open match-time interval inferred from an observation."""

    start_ns: int
    end_ns: int

    def __post_init__(self) -> None:
        _require_integer(self.start_ns, "start_ns")
        _require_integer(self.end_ns, "end_ns")
        if self.end_ns <= self.start_ns:
            raise ValueError("observed interval must be non-empty")


class TimerDirection(Enum):
    """Direction in which an integer timer display changes."""

    COUNT_UP = "count_up"
    COUNT_DOWN = "count_down"


@dataclass(frozen=True, slots=True)
class TimerConvention:
    """Defines how a displayed timer integer maps to match-time buckets."""

    origin_match_ns: int
    direction: TimerDirection
    second_bucket_ns: int

    def __post_init__(self) -> None:
        _require_integer(self.origin_match_ns, "origin_match_ns")
        _require_integer(self.second_bucket_ns, "second_bucket_ns")
        if not isinstance(self.direction, TimerDirection):
            raise TypeError("direction must be a TimerDirection")
        if self.second_bucket_ns <= 0:
            raise ValueError("second_bucket_ns must be positive")


def displayed_seconds_to_interval(
    displayed_seconds: int, convention: TimerConvention
) -> ObservedMatchInterval:
    """Map an integer display value to its half-open match-time interval."""
    _require_integer(displayed_seconds, "displayed_seconds")
    if convention.direction is TimerDirection.COUNT_UP:
        start_ns = convention.origin_match_ns + (
            displayed_seconds * convention.second_bucket_ns
        )
    else:
        start_ns = convention.origin_match_ns - (
            displayed_seconds * convention.second_bucket_ns
        )
    return ObservedMatchInterval(start_ns, start_ns + convention.second_bucket_ns)


def observation_to_interval(
    observation: OcrObservationFact, convention: TimerConvention
) -> ObservedMatchInterval | None:
    """Convert a valid raw display to a bucket without assigning capture timing."""
    if observation.displayed_seconds is None:
        return None
    return displayed_seconds_to_interval(observation.displayed_seconds, convention)


def interval_residual(
    predicted_match_ns: int, interval: ObservedMatchInterval
) -> int:
    """Return signed distance to an observed half-open interval."""
    _require_integer(predicted_match_ns, "predicted_match_ns")
    if predicted_match_ns < interval.start_ns:
        return interval.start_ns - predicted_match_ns
    if predicted_match_ns >= interval.end_ns:
        return interval.end_ns - predicted_match_ns
    return 0


__all__ = [
    "ClockModelState",
    "ClockSegment",
    "ObservedMatchInterval",
    "TimerConvention",
    "TimerDirection",
    "displayed_seconds_to_interval",
    "interval_residual",
    "observation_to_interval",
]
