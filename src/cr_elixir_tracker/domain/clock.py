"""Pure integer clock projection and deterministic OCR synchronization."""

from dataclasses import dataclass, replace
from enum import Enum
from fractions import Fraction
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid5

from cr_elixir_tracker.domain.clock_facts import (
    ClockModelState,
    ClockSegment,
    OcrObservationFact,
    TimeSyncDecisionFact,
    TimeSyncDisposition,
)
from cr_elixir_tracker.domain.ids import ClockDecisionId

if TYPE_CHECKING:
    from cr_elixir_tracker.config.sync import TimeSyncConfig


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


class SyncHealth(str, Enum):
    """Diagnostic health, separate from the mathematical clock mapping.

    Observation processing moves UNSYNCED -> ACQUIRING -> SYNCED. DEGRADED and
    FAILED are available to callers; no timeout or worker health is inferred here.
    """

    UNSYNCED = "unsynced"
    ACQUIRING = "acquiring"
    SYNCED = "synced"
    DEGRADED = "degraded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class SyncState:
    """Replayable policy state; successful consensus batches establish stability."""

    health: SyncHealth = SyncHealth.UNSYNCED
    consensus_observations: tuple[OcrObservationFact, ...] = ()
    last_accepted_observation_capture_time: int | None = None
    last_clock_update_monotonic_ns: int | None = None
    clock_revision: int = 0
    last_success_monotonic_ns: int | None = None
    stable_acceptance_count: int = 0
    last_accepted_observation: OcrObservationFact | None = None
    last_phase_hint: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.health, SyncHealth):
            raise TypeError("health must be a SyncHealth")
        observations = tuple(self.consensus_observations)
        if any(not isinstance(item, OcrObservationFact) for item in observations):
            raise TypeError("consensus_observations must contain OcrObservationFact values")
        object.__setattr__(self, "consensus_observations", observations)
        for name in (
            "last_accepted_observation_capture_time", "last_clock_update_monotonic_ns",
            "clock_revision", "last_success_monotonic_ns", "stable_acceptance_count",
        ):
            value = getattr(self, name)
            if value is None and name not in ("clock_revision", "stable_acceptance_count"):
                continue
            _require_integer(value, name)
            if value < 0:
                raise ValueError(f"{name} must be non-negative")
        if self.last_accepted_observation is not None and not isinstance(
            self.last_accepted_observation, OcrObservationFact
        ):
            raise TypeError("last_accepted_observation must be an OcrObservationFact")
        if self.last_phase_hint is not None and type(self.last_phase_hint) is not str:
            raise TypeError("last_phase_hint must be a string or None")


@dataclass(frozen=True, slots=True)
class TimeSyncOutcome:
    decision: TimeSyncDecisionFact
    resulting_clock_state: ClockModelState
    sync_state: SyncState


class TimeSynchronizer:
    """Synchronize solely from immutable inputs, with capture time as update time."""

    def observe(
        self,
        model: ClockModelState,
        state: SyncState,
        observation: OcrObservationFact,
        config: "TimeSyncConfig",
    ) -> TimeSyncOutcome:
        capture = observation.captured_monotonic_ns
        interval = observation_to_interval(observation, config.timer_convention)
        residual = (
            interval_residual(model.project(capture), interval)
            if interval is not None and capture >= model.segments[0].monotonic_anchor_ns
            else 0
        )

        def outcome(
            reason: str,
            next_state: SyncState,
            next_model: ClockModelState = model,
            disposition: TimeSyncDisposition = TimeSyncDisposition.REJECT,
            requested: int = 0,
            applied: int = 0,
        ) -> TimeSyncOutcome:
            # Stable value representations contain no unordered or mutable data.
            identity = (
                f"cr-elixir-tracker/time-sync/v1/{model!r}/{state!r}/"
                f"{observation!r}/{config!r}/{reason}/{requested}/{applied}"
            )
            decision = TimeSyncDecisionFact(
                ClockDecisionId(uuid5(NAMESPACE_URL, identity)),
                observation.observation_id, disposition, reason, residual,
                requested, applied, state.clock_revision, next_state.clock_revision,
                next_model,
            )
            return TimeSyncOutcome(decision, next_model, next_state)

        if (
            state.last_accepted_observation_capture_time is not None
            and capture <= state.last_accepted_observation_capture_time
        ):
            return outcome("REJECT_STALE_OBSERVATION", state)
        if (
            state.consensus_observations
            and capture <= state.consensus_observations[-1].captured_monotonic_ns
        ):
            return outcome("REJECT_OUT_OF_ORDER_OBSERVATION", state)

        # Invalid observations interrupt consecutive consensus, but cannot advance
        # either of the accepted/update watermarks or change the clock revision.
        interrupted = replace(state, consensus_observations=(), stable_acceptance_count=0)
        if interval is None or capture < model.segments[0].monotonic_anchor_ns:
            return outcome("REJECT_MALFORMED_OBSERVATION", interrupted)
        observed_confidence = Fraction(str(observation.confidence))
        if observed_confidence < config.confidence_floor:
            return outcome("REJECT_LOW_CONFIDENCE", interrupted)

        previous_hint = state.last_phase_hint
        for pending in state.consensus_observations:
            if pending.phase_hint is not None:
                previous_hint = pending.phase_hint
        if not _phase_is_consistent(
            previous_hint, observation.phase_hint, config.allowed_phase_hints
        ):
            return outcome("REJECT_PHASE_INCONSISTENT", interrupted)

        previous = (
            state.consensus_observations[-1] if state.consensus_observations
            else state.last_accepted_observation
        )
        if previous is not None:
            previous_interval = observation_to_interval(previous, config.timer_convention)
            if (
                previous_interval is not None
                and interval.start_ns < previous_interval.start_ns
            ):
                return outcome("REJECT_TIMER_PROGRESSION", interrupted)

        tracking = state.health is SyncHealth.SYNCED
        limit = (config.tracking_residual_limit_ns if tracking
                 else config.acquisition_residual_limit_ns)
        spread = (config.tracking_residual_spread_ns if tracking
                  else config.acquisition_residual_spread_ns)
        count = (config.tracking_consensus_count if tracking
                 else config.acquisition_consensus_count)
        if abs(residual) > config.hard_outlier_ns:
            return outcome("REJECT_HARD_OUTLIER", interrupted)
        if abs(residual) > limit:
            return outcome("REJECT_RESIDUAL_LIMIT", interrupted)

        observations = (*state.consensus_observations, observation)
        residuals = [residual]
        for pending in state.consensus_observations:
            pending_interval = observation_to_interval(pending, config.timer_convention)
            if pending_interval is not None:
                residuals.append(interval_residual(
                    model.project(pending.captured_monotonic_ns), pending_interval
                ))
        if max(residuals) - min(residuals) > spread:
            return outcome("REJECT_RESIDUAL_SPREAD", interrupted)
        if len(observations) < count:
            pending_state = replace(
                state, consensus_observations=observations,
                health=SyncHealth.SYNCED if tracking else SyncHealth.ACQUIRING,
            )
            return outcome("REJECT_INSUFFICIENT_CONSENSUS", pending_state)

        requested = 0 if abs(residual) <= config.deadband_ns else residual
        applied = max(-config.max_correction_ns, min(config.max_correction_ns, requested))
        # The minimum positive integer numerator is one: duration+applied >= 1.
        applied = max(1 - config.slew_duration_ns, applied)
        next_model = (
            _slew_clock(model, capture, applied, config.slew_duration_ns)
            if applied else model
        )
        changed = next_model != model
        acquisition_eligible = (
            abs(residual) <= config.tracking_residual_limit_ns
            and applied == requested
        )
        stable_count = (
            state.stable_acceptance_count + 1
            if tracking or acquisition_eligible
            else 0
        )
        next_state = replace(
            state,
            health=(SyncHealth.SYNCED
                    if tracking or stable_count >= config.stability_count
                    else SyncHealth.ACQUIRING),
            consensus_observations=(),
            last_accepted_observation_capture_time=capture,
            last_clock_update_monotonic_ns=(
                capture if changed else state.last_clock_update_monotonic_ns
            ),
            clock_revision=state.clock_revision + int(changed),
            last_success_monotonic_ns=capture,
            stable_acceptance_count=stable_count,
            last_accepted_observation=observation,
            last_phase_hint=(observation.phase_hint
                             if observation.phase_hint is not None else previous_hint),
        )
        disposition = (
            TimeSyncDisposition.ACCEPT if applied == requested
            else TimeSyncDisposition.ACCEPT_WITH_LIMIT
        )
        return outcome(disposition.name, next_state, next_model, disposition, requested, applied)


def _phase_is_consistent(
    previous: str | None, current: str | None, allowed: tuple[str, ...]
) -> bool:
    if current is None:
        return True
    if allowed:
        if current not in allowed or (previous is not None and previous not in allowed):
            return False
        return previous is None or allowed.index(current) >= allowed.index(previous)
    return previous is None or current == previous


def _slew_clock(
    model: ClockModelState, update_ns: int, correction_ns: int, duration_ns: int
) -> ClockModelState:
    """Replace future schedule, preserving all projections through update_ns."""
    history = tuple(
        segment for segment in model.segments
        if segment.monotonic_anchor_ns < update_ns
    )
    correction_segment = ClockSegment(
        update_ns, model.project(update_ns), duration_ns + correction_ns, duration_ns,
    )
    slewed = ClockModelState((*history, correction_segment))
    result = slewed.append_continuous_segment(update_ns + duration_ns, 1, 1)
    if result.project(update_ns + 1) < result.project(update_ns):
        raise AssertionError("slew projection must never decrease")
    if _integer_mappings_are_equal(model, result, update_ns):
        return model
    return result


def _integer_mappings_are_equal(
    left: ClockModelState, right: ClockModelState, start_ns: int
) -> bool:
    """Prove equal integer projections without scanning time ticks.

    Final tails need equal rational rates and intercepts: unequal rates diverge,
    and with reduced rate p/q, integer anchors put intercepts on the 1/q grid.
    Every residue modulo q recurs, so distinct intercepts eventually give
    distinct integer floors, even if projections agree at the final anchor.

    Split at all segment anchors and compare each finite affine pair using
    exact floor sums on either side of its crossing. Each pair costs O(log M)
    integer arithmetic steps, where M bounds the rate denominators; the number
    of pieces depends on segment count, never on the number of time ticks.
    """
    if not _segments_share_exact_affine_projection(left.segments[-1], right.segments[-1]):
        return False
    end_ns = max(left.segments[-1].monotonic_anchor_ns,
                 right.segments[-1].monotonic_anchor_ns)
    if left.project(end_ns) != right.project(end_ns):
        return False
    boundaries = sorted({
        start_ns,
        end_ns,
        *(segment.monotonic_anchor_ns for segment in left.segments
          if start_ns < segment.monotonic_anchor_ns < end_ns),
        *(segment.monotonic_anchor_ns for segment in right.segments
          if start_ns < segment.monotonic_anchor_ns < end_ns),
    })
    return all(
        _equal_integer_projection_range(left, right, lower, upper)
        for lower, upper in zip(boundaries, boundaries[1:])
    )


def _equal_integer_projection_range(
    left: ClockModelState, right: ClockModelState, lower: int, upper: int
) -> bool:
    """Compare a closed range with no segment anchors in its interior.

    Continuity makes the active pieces valid at the upper endpoint too. Two
    rational affine pieces cross at most once. On each side their difference
    has one sign, so their floor differences have that same weak sign. Equal
    floor sums on BOTH sides therefore imply equality at every integer tick;
    checking only the unsplit sum could hide cancelling interior differences.
    """
    if left.project(lower) != right.project(lower):
        return False
    if left.project(upper) != right.project(upper):
        return False
    if upper - lower <= 1:
        return True
    left_segment = _active_segment(left, lower)
    right_segment = _active_segment(right, lower)
    if _segments_share_exact_affine_projection(left_segment, right_segment):
        return True
    left_numerator, left_denominator = (
        left_segment.rate_numerator, left_segment.rate_denominator
    )
    right_numerator, right_denominator = (
        right_segment.rate_numerator, right_segment.rate_denominator
    )
    left_base = (left_segment.match_anchor_ns * left_denominator
                 + (lower - left_segment.monotonic_anchor_ns) * left_numerator)
    right_base = (right_segment.match_anchor_ns * right_denominator
                  + (lower - right_segment.monotonic_anchor_ns) * right_numerator)
    slope = left_numerator * right_denominator - right_numerator * left_denominator
    offset = left_base * right_denominator - right_base * left_denominator
    count = upper - lower + 1
    # x is relative to lower. Split after floor(-offset/slope), also for a
    # negative slope; an exact crossing belongs to the first range harmlessly.
    split = min(count, max(0, (-offset) // slope + 1)) if slope else 0
    for start, stop in ((0, split), (split, count)):
        if start == stop:
            continue
        if _sum_floor_affine(
            stop - start, left_numerator, left_denominator,
            left_base + start * left_numerator,
        ) != _sum_floor_affine(
            stop - start, right_numerator, right_denominator,
            right_base + start * right_numerator,
        ):
            return False
    return True


def _sum_floor_affine(count: int, numerator: int, denominator: int, offset: int) -> int:
    """Sum floor((numerator*x + offset)/denominator) for 0 <= x < count.

    Peel off whole slope/offset quotients, then transpose the remaining
    lattice-point count under the line. The invariant is that total plus the
    remaining floor sum equals the original sum. The modulus/slope swap is a
    Euclidean step, so this takes O(log denominator) arithmetic steps and O(1)
    integer variables, independent of count. divmod also handles negative
    offsets exactly. Callers supply positive numerator and denominator.
    """
    total = 0
    while True:
        whole_slope, numerator = divmod(numerator, denominator)
        whole_offset, offset = divmod(offset, denominator)
        total += whole_slope * count * (count - 1) // 2 + whole_offset * count
        height = numerator * count + offset
        if height < denominator:
            return total
        count, offset = divmod(height, denominator)
        numerator, denominator = denominator, numerator


def _active_segment(model: ClockModelState, monotonic_ns: int) -> ClockSegment:
    for segment in reversed(model.segments):
        if monotonic_ns >= segment.monotonic_anchor_ns:
            return segment
    raise AssertionError("validated clock must have an active segment")


def _segments_share_exact_affine_projection(
    left: ClockSegment, right: ClockSegment
) -> bool:
    left_rate = Fraction(left.rate_numerator, left.rate_denominator)
    right_rate = Fraction(right.rate_numerator, right.rate_denominator)
    left_intercept = left.match_anchor_ns - left.monotonic_anchor_ns * left_rate
    right_intercept = right.match_anchor_ns - right.monotonic_anchor_ns * right_rate
    return left_rate == right_rate and left_intercept == right_intercept


__all__ = [
    "ClockModelState",
    "ClockSegment",
    "ObservedMatchInterval",
    "SyncHealth",
    "SyncState",
    "TimeSynchronizer",
    "TimeSyncOutcome",
    "TimerConvention",
    "TimerDirection",
    "displayed_seconds_to_interval",
    "interval_residual",
    "observation_to_interval",
]
