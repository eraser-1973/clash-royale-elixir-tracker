import json
from pathlib import Path

from cr_elixir_tracker.domain.serialization import (
    canonical_clock_hash,
    clock_state_from_dict,
    clock_state_to_dict,
)
from cr_elixir_tracker.config.validation import canonical_hash, validate_time_sync_config


FIXTURE_PATH = Path("tests/golden/clock/acquisition-to-tracking.json")


def test_clock_golden_restores_each_recorded_state_without_resynchronizing():
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    initial = clock_state_from_dict(fixture["initial_clock_state"])
    assert [initial.project(time) for time in (0, 1_000, 5_000)] == [0, 1_000, 5_000]

    revisions = []
    for snapshot in fixture["snapshots"]:
        state = clock_state_from_dict(snapshot["resulting_clock_state"])
        revisions.append(snapshot["clock_revision"])
        assert snapshot["decision"]["resulting_clock_revision"] == snapshot["clock_revision"]
        assert [state.project(time) for time in snapshot["projection_times_ns"]] == snapshot[
            "projected_match_times_ns"
        ]

    assert revisions == [0, 0, 1, 1, 2]
    final_state = clock_state_from_dict(fixture["resulting_clock_state"])
    assert final_state == clock_state_from_dict(fixture["snapshots"][-1]["resulting_clock_state"])
    assert canonical_clock_hash(final_state) == fixture["clock_hash"]


def test_clock_state_round_trip_has_stable_hash():
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    state = clock_state_from_dict(fixture["resulting_clock_state"])

    assert clock_state_from_dict(clock_state_to_dict(state)) == state
    assert canonical_clock_hash(state) == fixture["clock_hash"]


def test_recorded_synchronizer_config_is_canonical_and_loadable():
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    config_data = fixture["synchronizer_config"]

    assert canonical_hash(config_data)
    assert validate_time_sync_config(config_data).confidence_floor.numerator == 4
