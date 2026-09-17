"""Explicit schema-one serialization for immutable clock model snapshots."""

import hashlib
import json

from cr_elixir_tracker.domain.clock_facts import ClockModelState, ClockSegment


CLOCK_STATE_SCHEMA_VERSION = 1
_CLOCK_STATE_FIELDS = frozenset({"schema_version", "segments"})
_SEGMENT_FIELDS = frozenset({
    "monotonic_anchor_ns",
    "match_anchor_ns",
    "rate_numerator",
    "rate_denominator",
})


def clock_state_to_dict(state: ClockModelState) -> dict[str, object]:
    """Return the complete, ordered schema-one representation of a clock state."""
    if not isinstance(state, ClockModelState):
        raise TypeError("state must be a ClockModelState")
    return {
        "schema_version": CLOCK_STATE_SCHEMA_VERSION,
        "segments": [
            {
                "monotonic_anchor_ns": segment.monotonic_anchor_ns,
                "match_anchor_ns": segment.match_anchor_ns,
                "rate_numerator": segment.rate_numerator,
                "rate_denominator": segment.rate_denominator,
            }
            for segment in state.segments
        ],
    }


def clock_state_from_dict(data: dict[str, object]) -> ClockModelState:
    """Restore a clock state only from the known schema-one JSON structure."""
    if type(data) is not dict:
        raise TypeError("clock state must be a dictionary")
    _require_exact_fields(data, _CLOCK_STATE_FIELDS, "clock state")
    schema_version = data["schema_version"]
    if type(schema_version) is not int or schema_version != CLOCK_STATE_SCHEMA_VERSION:
        raise ValueError(f"unsupported schema_version: {schema_version!r}")
    serialized_segments = data["segments"]
    if type(serialized_segments) is not list:
        raise TypeError("segments must be an array")

    segments = []
    for index, serialized_segment in enumerate(serialized_segments):
        if type(serialized_segment) is not dict:
            raise TypeError(f"segments[{index}] must be a dictionary")
        _require_exact_fields(serialized_segment, _SEGMENT_FIELDS, f"segments[{index}]")
        values = []
        for field in (
            "monotonic_anchor_ns",
            "match_anchor_ns",
            "rate_numerator",
            "rate_denominator",
        ):
            value = serialized_segment[field]
            if type(value) is not int:
                raise TypeError(f"segments[{index}].{field} must be an integer")
            values.append(value)
        segments.append(ClockSegment(*values))
    return ClockModelState(tuple(segments))


def canonical_clock_hash(state: ClockModelState) -> str:
    """Hash the sorted, compact UTF-8 schema-one JSON clock representation."""
    body = json.dumps(
        clock_state_to_dict(state),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def _require_exact_fields(
    data: dict[str, object], expected: frozenset[str], context: str
) -> None:
    missing = expected.difference(data)
    if missing:
        raise ValueError(f"{context} is missing required fields: {', '.join(sorted(missing))}")
    unknown = set(data).difference(expected)
    if unknown:
        raise ValueError(f"{context} has unknown fields: {', '.join(sorted(unknown))}")


__all__ = [
    "canonical_clock_hash",
    "clock_state_from_dict",
    "clock_state_to_dict",
]
