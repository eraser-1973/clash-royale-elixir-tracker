from dataclasses import FrozenInstanceError
from math import inf, nan

import pytest

from cr_elixir_tracker.domain.clock import (
    ObservedMatchInterval,
    TimerConvention,
    TimerDirection,
    displayed_seconds_to_interval,
    interval_residual,
    observation_to_interval,
)
from cr_elixir_tracker.domain.clock_facts import (
    ClockModelState,
    ClockSegment,
    OcrObservationFact,
    TimeSyncDecisionFact,
    TimeSyncDisposition,
)
from cr_elixir_tracker.domain.ids import ClockDecisionId, ClockObservationId


def test_interval_residual_is_zero_inside_and_signed_outside():
    interval = ObservedMatchInterval(10_000, 11_000)
    assert interval_residual(10_500, interval) == 0
    assert interval_residual(9_800, interval) == 200
    assert interval_residual(11_000, interval) == 0
    assert interval_residual(11_300, interval) == -300


def test_observed_match_interval_rejects_empty_interval():
    with pytest.raises(ValueError, match="non-empty"):
        ObservedMatchInterval(10_000, 10_000)


def test_observed_match_interval_rejects_reversed_interval():
    with pytest.raises(ValueError, match="non-empty"):
        ObservedMatchInterval(11_000, 10_000)


@pytest.mark.parametrize(
    ("start_ns", "end_ns"),
    [
        (10_000.0, 11_000),
        (nan, 11_000),
        (True, 11_000),
        (10_000, 11_000.0),
        (10_000, nan),
        (10_000, False),
    ],
)
def test_observed_match_interval_requires_exact_integer_endpoints(start_ns, end_ns):
    with pytest.raises(TypeError, match="integer"):
        ObservedMatchInterval(start_ns, end_ns)


@pytest.mark.parametrize("predicted_match_ns", [10_000.5, nan, True])
def test_interval_residual_requires_an_exact_integer_prediction(predicted_match_ns):
    interval = ObservedMatchInterval(10_000, 11_000)

    with pytest.raises(TypeError, match="integer"):
        interval_residual(predicted_match_ns, interval)


@pytest.mark.parametrize(
    ("direction", "displayed_seconds", "expected"),
    [
        (TimerDirection.COUNT_UP, 3, ObservedMatchInterval(13_000, 14_000)),
        (TimerDirection.COUNT_DOWN, 3, ObservedMatchInterval(7_000, 8_000)),
    ],
)
def test_displayed_seconds_maps_to_a_half_open_match_interval(
    direction, displayed_seconds, expected
):
    convention = TimerConvention(
        origin_match_ns=10_000,
        direction=direction,
        second_bucket_ns=1_000,
    )

    assert displayed_seconds_to_interval(displayed_seconds, convention) == expected


@pytest.mark.parametrize("value", [0, -1])
def test_timer_convention_rejects_nonpositive_second_bucket(value):
    with pytest.raises(ValueError, match="positive"):
        TimerConvention(0, TimerDirection.COUNT_UP, value)


@pytest.mark.parametrize("value", [1.5, True, "1"])
def test_timer_convention_requires_an_integer_origin(value):
    with pytest.raises(TypeError, match="integer"):
        TimerConvention(value, TimerDirection.COUNT_UP, 1_000)


def test_timer_convention_requires_a_timer_direction():
    with pytest.raises(TypeError, match="TimerDirection"):
        TimerConvention(0, "count_up", 1_000)


@pytest.mark.parametrize("value", [1.5, True, "1"])
def test_displayed_seconds_to_interval_requires_an_integer(value):
    convention = TimerConvention(0, TimerDirection.COUNT_UP, 1_000)

    with pytest.raises(TypeError, match="integer"):
        displayed_seconds_to_interval(value, convention)


def test_ocr_observation_is_an_immutable_raw_timer_reading():
    observation = OcrObservationFact(
        observation_id=ClockObservationId.new(),
        captured_monotonic_ns=123_456,
        displayed_seconds=None,
        confidence=0.75,
        phase_hint="overtime",
    )

    assert observation.displayed_seconds is None
    assert observation.captured_monotonic_ns == 123_456
    with pytest.raises(FrozenInstanceError):
        observation.phase_hint = "double_elixir"


def _valid_observation_kwargs():
    return {
        "observation_id": ClockObservationId.new(),
        "captured_monotonic_ns": 123_456,
        "displayed_seconds": 180,
        "confidence": 0.75,
        "phase_hint": "overtime",
    }


@pytest.mark.parametrize(
    ("field", "value", "exception"),
    [
        ("observation_id", ClockDecisionId.new(), TypeError),
        ("captured_monotonic_ns", 1.5, TypeError),
        ("captured_monotonic_ns", True, TypeError),
        ("captured_monotonic_ns", -1, ValueError),
        ("displayed_seconds", 1.5, TypeError),
        ("displayed_seconds", True, TypeError),
        ("displayed_seconds", -1, ValueError),
        ("confidence", True, TypeError),
        ("confidence", "0.75", TypeError),
        ("confidence", nan, ValueError),
        ("confidence", inf, ValueError),
        ("confidence", -inf, ValueError),
        ("confidence", -0.01, ValueError),
        ("confidence", 1.01, ValueError),
        ("phase_hint", [], TypeError),
    ],
)
def test_ocr_observation_rejects_structurally_invalid_raw_values(
    field, value, exception
):
    kwargs = _valid_observation_kwargs()
    kwargs[field] = value

    with pytest.raises(exception):
        OcrObservationFact(**kwargs)


def test_time_sync_decision_carries_the_complete_immutable_resulting_state():
    state = ClockModelState.initial(1_000)
    decision = TimeSyncDecisionFact(
        decision_id=ClockDecisionId.new(),
        observation_id=ClockObservationId.new(),
        disposition=TimeSyncDisposition.ACCEPT_WITH_LIMIT,
        reason="correction limited",
        residual_ns=-100,
        requested_correction_ns=-100,
        applied_correction_ns=-50,
        previous_clock_revision=2,
        resulting_clock_revision=3,
        resulting_clock_state=state,
    )

    assert decision.resulting_clock_state is state
    assert decision.resulting_clock_revision == 3
    assert decision.disposition is TimeSyncDisposition.ACCEPT_WITH_LIMIT
    with pytest.raises(FrozenInstanceError):
        decision.reason = "changed"


def _valid_decision_kwargs():
    return {
        "decision_id": ClockDecisionId.new(),
        "observation_id": ClockObservationId.new(),
        "disposition": TimeSyncDisposition.ACCEPT,
        "reason": "accepted",
        "residual_ns": 100,
        "requested_correction_ns": 100,
        "applied_correction_ns": 50,
        "previous_clock_revision": 2,
        "resulting_clock_revision": 3,
        "resulting_clock_state": ClockModelState.initial(1_000),
    }


@pytest.mark.parametrize(
    ("field", "value", "exception"),
    [
        ("decision_id", ClockObservationId.new(), TypeError),
        ("observation_id", ClockDecisionId.new(), TypeError),
        ("disposition", "accept", TypeError),
        ("reason", ["accepted"], TypeError),
        ("residual_ns", 1.5, TypeError),
        ("requested_correction_ns", True, TypeError),
        ("applied_correction_ns", "50", TypeError),
        ("previous_clock_revision", 1.5, TypeError),
        ("resulting_clock_revision", True, TypeError),
        ("previous_clock_revision", -1, ValueError),
        ("resulting_clock_revision", -1, ValueError),
        ("resulting_clock_state", [ClockSegment(1_000, 0, 1, 1)], TypeError),
        ("resulting_clock_state", "state", TypeError),
    ],
)
def test_time_sync_decision_rejects_invalid_schema_values(field, value, exception):
    kwargs = _valid_decision_kwargs()
    kwargs[field] = value

    with pytest.raises(exception):
        TimeSyncDecisionFact(**kwargs)


def test_observation_to_interval_uses_only_the_displayed_timer_bucket():
    observation = OcrObservationFact(
        observation_id=ClockObservationId.new(),
        captured_monotonic_ns=9_999_999,
        displayed_seconds=3,
        confidence=0.75,
    )
    convention = TimerConvention(10_000, TimerDirection.COUNT_UP, 1_000)

    assert observation_to_interval(observation, convention) == ObservedMatchInterval(
        13_000, 14_000
    )


def test_observation_to_interval_preserves_missing_display_as_no_interval():
    observation = OcrObservationFact(
        observation_id=ClockObservationId.new(),
        captured_monotonic_ns=9_999_999,
        displayed_seconds=None,
        confidence=0.75,
    )
    convention = TimerConvention(10_000, TimerDirection.COUNT_UP, 1_000)

    assert observation_to_interval(observation, convention) is None
