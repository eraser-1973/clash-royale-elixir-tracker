from dataclasses import FrozenInstanceError
import json
from types import SimpleNamespace

import pytest

from cr_elixir_tracker.domain.clock_facts import ClockModelState, ClockSegment
from cr_elixir_tracker.domain.serialization import clock_state_from_dict, clock_state_to_dict


def test_new_segment_is_continuous_and_projection_never_decreases():
    model = ClockModelState.initial(1_000)
    slewed = model.append_continuous_segment(2_000, 1, 2)
    assert model.project(2_000) == slewed.project(2_000) == 1_000
    projected = [slewed.project(value) for value in range(1_000, 3_001, 100)]
    assert projected == sorted(projected)


def test_initial_maps_start_to_zero_at_unit_rate():
    model = ClockModelState.initial(1_000)
    assert model.project(1_000) == 0
    assert model.project(1_001) == 1
    assert model.project(9_000) == 8_000


def test_projection_rejects_time_before_first_anchor():
    with pytest.raises(ValueError, match="before"):
        ClockModelState.initial(1_000).project(999)


def test_half_open_segments_preserve_history_and_use_integer_floor():
    model = ClockModelState.initial(1_000)
    model = model.append_continuous_segment(2_000, 2, 3)
    model = model.append_continuous_segment(2_005, 3, 2)
    times = [1_000, 1_999, 2_000, 2_001, 2_004, 2_005, 2_006, 2_007]
    assert [model.project(time) for time in times] == [
        0, 999, 1_000, 1_000, 1_002, 1_003, 1_004, 1_006,
    ]


def test_projection_keeps_precision_beyond_float_integer_range():
    model = ClockModelState.initial(0).append_continuous_segment(1, 2, 3)
    assert model.project(10_000_000_000_000_003) == 6_666_666_666_666_669


def test_append_returns_new_value_without_changing_original():
    original = ClockModelState.initial(1_000)
    updated = original.append_continuous_segment(2_000, 1, 2)
    assert original.project(3_000) == 2_000
    assert updated.project(3_000) == 1_500
    assert original.segments == (ClockSegment(1_000, 0, 1, 1),)


def test_clock_values_are_immutable():
    model = ClockModelState.initial(1_000)
    with pytest.raises(FrozenInstanceError):
        model.segments = ()
    with pytest.raises(FrozenInstanceError):
        model.segments[0].rate_numerator = -1


def test_model_snapshots_input_segments():
    segments = [ClockSegment(1_000, 0, 1, 1)]
    model = ClockModelState(segments)
    segments.clear()
    assert model.project(2_000) == 1_000
    assert isinstance(model.segments, tuple)


@pytest.mark.parametrize("numerator, denominator", [(0, 1), (-1, 1), (1, 0), (1, -1)])
def test_segment_rejects_nonpositive_rates(numerator, denominator):
    with pytest.raises(ValueError, match="positive"):
        ClockSegment(1_000, 0, numerator, denominator)


@pytest.mark.parametrize("numerator, denominator", [(0, 1), (-1, 1), (1, 0), (1, -1)])
def test_append_rejects_nonpositive_rates(numerator, denominator):
    with pytest.raises(ValueError, match="positive"):
        ClockModelState.initial(1_000).append_continuous_segment(
            2_000, numerator, denominator
        )


@pytest.mark.parametrize("update", [999, 1_000, 1_999, 2_000])
def test_append_requires_strictly_increasing_anchors(update):
    model = ClockModelState.initial(1_000).append_continuous_segment(2_000, 1, 2)
    with pytest.raises(ValueError, match="increasing"):
        model.append_continuous_segment(update, 1, 1)


def test_model_rejects_empty_segments():
    with pytest.raises(ValueError, match="segment"):
        ClockModelState(())


def test_model_rejects_mutable_unvalidated_segments():
    segment = SimpleNamespace(
        monotonic_anchor_ns=1_000, match_anchor_ns=0,
        rate_numerator=-1, rate_denominator=1,
    )
    with pytest.raises(TypeError, match="ClockSegment"):
        ClockModelState((segment,))


@pytest.mark.parametrize("anchor", [999, 1_000])
def test_model_rejects_unordered_segments(anchor):
    with pytest.raises(ValueError, match="increasing"):
        ClockModelState((ClockSegment(1_000, 0, 1, 1), ClockSegment(anchor, 0, 1, 1)))


@pytest.mark.parametrize("match_anchor", [0, 999, 1_001])
def test_model_rejects_discontinuous_segments(match_anchor):
    with pytest.raises(ValueError, match="continuous"):
        ClockModelState((
            ClockSegment(1_000, 0, 1, 1),
            ClockSegment(2_000, match_anchor, 1, 1),
        ))


@pytest.mark.parametrize("field", range(4))
@pytest.mark.parametrize("invalid", [1.5, True, "1"])
def test_segment_requires_integer_fields(field, invalid):
    values = [1_000, 0, 1, 1]
    values[field] = invalid
    with pytest.raises(TypeError, match="integer"):
        ClockSegment(*values)


@pytest.mark.parametrize("invalid", [1_000.5, True, "1000"])
def test_projection_requires_integer_time(invalid):
    with pytest.raises(TypeError, match="integer"):
        ClockModelState.initial(1_000).project(invalid)


@pytest.mark.parametrize("invalid", [2_000.5, True, "2000"])
def test_append_requires_integer_anchor(invalid):
    with pytest.raises(TypeError, match="integer"):
        ClockModelState.initial(1_000).append_continuous_segment(invalid, 1, 1)


@pytest.mark.parametrize("invalid", [1_000.5, True, "1000"])
def test_initial_requires_integer_anchor(invalid):
    with pytest.raises(TypeError, match="integer"):
        ClockModelState.initial(invalid)


def test_clock_state_schema_one_uses_ordered_integer_segments():
    state = ClockModelState((
        ClockSegment(1_000, 0, 1, 1),
        ClockSegment(2_000, 1_000, 3, 2),
    ))

    assert clock_state_to_dict(state) == {
        "schema_version": 1,
        "segments": [
            {
                "monotonic_anchor_ns": 1_000,
                "match_anchor_ns": 0,
                "rate_numerator": 1,
                "rate_denominator": 1,
            },
            {
                "monotonic_anchor_ns": 2_000,
                "match_anchor_ns": 1_000,
                "rate_numerator": 3,
                "rate_denominator": 2,
            },
        ],
    }


def test_clock_state_serialization_has_byte_identical_canonical_json():
    state = ClockModelState.initial(10_000).append_continuous_segment(11_000, 3, 2)

    encoded = [
        json.dumps(
            clock_state_to_dict(state), sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        for _ in range(2)
    ]

    assert encoded == [
        b'{"schema_version":1,"segments":[{"match_anchor_ns":0,"monotonic_anchor_ns":10000,"rate_denominator":1,"rate_numerator":1},{"match_anchor_ns":1000,"monotonic_anchor_ns":11000,"rate_denominator":2,"rate_numerator":3}]}',
        b'{"schema_version":1,"segments":[{"match_anchor_ns":0,"monotonic_anchor_ns":10000,"rate_denominator":1,"rate_numerator":1},{"match_anchor_ns":1000,"monotonic_anchor_ns":11000,"rate_denominator":2,"rate_numerator":3}]}',
    ]


@pytest.mark.parametrize(
    "data, error, match",
    [
        ({"segments": []}, ValueError, "missing required"),
        ({"schema_version": 2, "segments": []}, ValueError, "schema_version"),
        ({"schema_version": True, "segments": []}, ValueError, "schema_version"),
        ({"schema_version": 1, "segments": {}}, TypeError, "segments"),
        (
            {"schema_version": 1, "segments": [{"monotonic_anchor_ns": 0}]},
            ValueError,
            "missing required",
        ),
        (
            {
                "schema_version": 1,
                "segments": [
                    {
                        "monotonic_anchor_ns": 0,
                        "match_anchor_ns": 0,
                        "rate_numerator": 1.0,
                        "rate_denominator": 1,
                    }
                ],
            },
            TypeError,
            "integer",
        ),
    ],
)
def test_clock_state_schema_rejects_missing_or_malformed_data(data, error, match):
    with pytest.raises(error, match=match):
        clock_state_from_dict(data)


@pytest.mark.parametrize("field", [
    "monotonic_anchor_ns",
    "match_anchor_ns",
    "rate_numerator",
    "rate_denominator",
])
@pytest.mark.parametrize("invalid", [True, 1.0])
def test_clock_state_schema_rejects_boolean_and_float_segment_integers(field, invalid):
    segment = {
        "monotonic_anchor_ns": 0,
        "match_anchor_ns": 0,
        "rate_numerator": 1,
        "rate_denominator": 1,
    }
    segment[field] = invalid

    with pytest.raises(TypeError, match="integer"):
        clock_state_from_dict({"schema_version": 1, "segments": [segment]})
