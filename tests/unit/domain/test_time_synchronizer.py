from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from pathlib import Path
import sys
from uuid import NAMESPACE_URL, uuid5

import pytest

from cr_elixir_tracker.config.loader import load_versioned_yaml
from cr_elixir_tracker.domain import clock as clock_module
from cr_elixir_tracker.domain.clock import (
    SyncHealth,
    SyncState,
    TimeSynchronizer,
    TimerConvention,
    TimerDirection,
    _integer_mappings_are_equal,
)
from cr_elixir_tracker.config.sync import TimeSyncConfig
from cr_elixir_tracker.domain.clock_facts import (
    ClockModelState,
    ClockSegment,
    OcrObservationFact,
    TimeSyncDisposition,
)
from cr_elixir_tracker.domain.ids import ClockObservationId


@pytest.fixture
def config():
    # Small artificial buckets keep every expected projection hand-checkable.
    return TimeSyncConfig(
        timer_convention=TimerConvention(0, TimerDirection.COUNT_UP, 1_000),
        confidence_floor=Fraction(4, 5),
        acquisition_residual_limit_ns=6_000,
        tracking_residual_limit_ns=1_500,
        acquisition_consensus_count=2,
        tracking_consensus_count=2,
        acquisition_residual_spread_ns=100,
        tracking_residual_spread_ns=50,
        deadband_ns=0,
        hard_outlier_ns=10_000,
        max_correction_ns=2_000,
        slew_duration_ns=4_000,
        stability_count=1,
        allowed_phase_hints=("normal", "double", "triple"),
    )


def observation(capture, seconds, confidence=1.0, phase="normal"):
    key = f"sync-test/{capture}/{seconds}/{confidence}/{phase}"
    return OcrObservationFact(
        ClockObservationId(uuid5(NAMESPACE_URL, key)),
        capture, seconds, confidence, phase,
    )


def observe_sequence(config, observations, model=None, state=None):
    model = model if model is not None else ClockModelState.initial(0)
    state = state if state is not None else SyncState()
    outcomes = []
    for fact in observations:
        outcome = TimeSynchronizer().observe(model, state, fact, config)
        outcomes.append(outcome)
        model, state = outcome.resulting_clock_state, outcome.sync_state
    return outcomes


def acquired(config):
    return observe_sequence(config, [observation(1_000, 2), observation(2_000, 3)])[-1]


@pytest.mark.parametrize("capture", [1_000, 2_000])
def test_late_observation_is_audited_but_cannot_change_clock(config, capture):
    accepted = acquired(config)
    stale = TimeSynchronizer().observe(
        accepted.resulting_clock_state, accepted.sync_state,
        observation(capture, 100), config,
    )
    assert stale.decision.reason == "REJECT_STALE_OBSERVATION"
    assert stale.decision.disposition is TimeSyncDisposition.REJECT
    assert stale.resulting_clock_state == accepted.resulting_clock_state
    assert stale.sync_state == accepted.sync_state
    assert stale.sync_state.health in {SyncHealth.ACQUIRING, SyncHealth.SYNCED}
    assert stale.decision.previous_clock_revision == 1
    assert stale.decision.resulting_clock_revision == 1
    assert stale.decision.applied_correction_ns == 0


def test_single_initial_observation_only_starts_acquisition(config):
    original = ClockModelState.initial(0)
    fact = observation(1_000, 6)
    first = observe_sequence(config, [fact], model=original)[0]
    assert first.decision.reason == "REJECT_INSUFFICIENT_CONSENSUS"
    assert first.resulting_clock_state == original
    assert first.sync_state.health is SyncHealth.ACQUIRING
    assert first.sync_state.consensus_observations == (fact,)
    assert first.sync_state.last_accepted_observation_capture_time is None
    assert first.sync_state.last_clock_update_monotonic_ns is None
    assert first.sync_state.clock_revision == 0


def test_acquisition_uses_configured_consensus_count(config):
    config = replace(config, acquisition_consensus_count=3)
    outcomes = observe_sequence(config, [
        observation(1_000, 2), observation(2_000, 3), observation(3_000, 4),
    ])
    assert [item.decision.disposition for item in outcomes] == [
        TimeSyncDisposition.REJECT, TimeSyncDisposition.REJECT,
        TimeSyncDisposition.ACCEPT,
    ]
    assert outcomes[-1].sync_state.last_accepted_observation_capture_time == 3_000
    assert outcomes[-1].sync_state.last_success_monotonic_ns == 3_000
    assert outcomes[-1].sync_state.last_clock_update_monotonic_ns == 3_000
    assert outcomes[-1].sync_state.consensus_observations == ()


@pytest.mark.parametrize(
    "facts, update, residual, midpoint, endpoint",
    [
        ([observation(1_000, 2), observation(2_000, 3)], 2_000, 1_000, 4_500, 7_000),
        ([observation(5_000, 3), observation(6_000, 4)], 6_000, -1_000, 7_500, 9_000),
    ],
)
def test_slew_is_continuous_finite_and_never_decreases(
    config, facts, update, residual, midpoint, endpoint,
):
    original = ClockModelState.initial(0)
    outcome = observe_sequence(config, facts, model=original)[-1]
    model = outcome.resulting_clock_state
    assert outcome.decision.disposition is TimeSyncDisposition.ACCEPT
    assert outcome.decision.residual_ns == residual
    assert outcome.decision.requested_correction_ns == residual
    assert outcome.decision.applied_correction_ns == residual
    assert outcome.decision.resulting_clock_state == model
    assert model.project(update) == original.project(update) == update
    assert model.project(update + 2_000) == midpoint
    assert model.project(update + 4_000) == endpoint
    assert model.project(update + 14_000) == endpoint + 10_000
    assert model.segments[-1].rate_numerator == 1
    assert model.segments[-1].rate_denominator == 1
    for before, after in zip(model.segments, model.segments[1:]):
        elapsed = after.monotonic_anchor_ns - before.monotonic_anchor_ns
        assert after.match_anchor_ns == (
            before.match_anchor_ns + elapsed * before.rate_numerator // before.rate_denominator
        )
    values = [model.project(time) for time in range(update - 1, update + 4_002)]
    assert values == sorted(values)
    assert original.segments[0].rate_numerator == 1


@pytest.mark.parametrize("negative, applied", [(False, 250), (True, -250)])
def test_correction_limit_is_recorded_in_complete_decision(config, negative, applied):
    config = replace(config, max_correction_ns=250)
    facts = ([observation(5_000, 3), observation(6_000, 4)] if negative else
             [observation(1_000, 2), observation(2_000, 3)])
    outcome = observe_sequence(config, facts)[-1]
    assert outcome.decision.disposition is TimeSyncDisposition.ACCEPT_WITH_LIMIT
    assert outcome.decision.reason == "ACCEPT_WITH_LIMIT"
    assert outcome.decision.requested_correction_ns == (-1_000 if negative else 1_000)
    assert outcome.decision.applied_correction_ns == applied
    update = facts[-1].captured_monotonic_ns
    assert outcome.resulting_clock_state.project(update + 4_000) == update + 4_000 + applied


def test_negative_correction_cannot_make_slew_rate_zero_or_negative(config):
    config = replace(config, slew_duration_ns=100)
    outcome = observe_sequence(config, [observation(5_000, 3), observation(6_000, 4)])[-1]
    model = outcome.resulting_clock_state
    assert outcome.decision.disposition is TimeSyncDisposition.ACCEPT_WITH_LIMIT
    assert outcome.decision.applied_correction_ns == -99
    assert model.project(6_001) >= model.project(6_000)
    assert model.project(6_100) == 6_001
    assert model.project(6_101) == 6_002


@pytest.mark.parametrize("last_capture, seconds, deadband", [(2_000, 2, 0), (2_000, 1, 0), (1_950, 2, 50)])
def test_deadband_acceptance_advances_acceptance_without_changing_mapping(
    config, last_capture, seconds, deadband,
):
    config = replace(config, deadband_ns=deadband)
    facts = [observation(last_capture - 1_000, seconds - 1), observation(last_capture, seconds)]
    result = observe_sequence(config, facts)[-1]
    assert result.decision.disposition is TimeSyncDisposition.ACCEPT
    assert result.decision.applied_correction_ns == 0
    assert result.resulting_clock_state == ClockModelState.initial(0)
    assert result.sync_state.clock_revision == 0
    assert result.sync_state.last_clock_update_monotonic_ns is None
    assert result.sync_state.last_accepted_observation_capture_time == last_capture
    assert result.sync_state.last_success_monotonic_ns == last_capture


@pytest.mark.parametrize(
    "fact, reason",
    [
        (observation(2_000, None), "REJECT_MALFORMED_OBSERVATION"),
        (observation(2_000, 3, confidence=0.79), "REJECT_LOW_CONFIDENCE"),
        (observation(2_000, 3, phase="unknown"), "REJECT_PHASE_INCONSISTENT"),
        (observation(2_000, 1), "REJECT_TIMER_PROGRESSION"),
        (observation(2_000, 20), "REJECT_HARD_OUTLIER"),
        (observation(2_000, 9), "REJECT_RESIDUAL_LIMIT"),
        (observation(2_000, 4), "REJECT_RESIDUAL_SPREAD"),
    ],
)
def test_invalid_observation_is_audited_and_breaks_consensus(config, fact, reason):
    first, invalid, following = observe_sequence(config, [
        observation(1_000, 2), fact, observation(3_000, 4),
    ])
    assert invalid.decision.reason == reason
    assert invalid.decision.disposition is TimeSyncDisposition.REJECT
    assert invalid.resulting_clock_state == first.resulting_clock_state
    assert invalid.sync_state.last_accepted_observation_capture_time is None
    assert invalid.sync_state.clock_revision == 0
    assert following.decision.disposition is TimeSyncDisposition.REJECT


def test_capture_before_clock_start_is_audited(config):
    result = observe_sequence(config, [observation(99, 0)], model=ClockModelState.initial(100))[0]
    assert result.decision.reason == "REJECT_MALFORMED_OBSERVATION"
    assert result.resulting_clock_state == ClockModelState.initial(100)


@pytest.mark.parametrize("capture", [999, 1_000])
def test_pending_duplicate_or_older_capture_cannot_supply_consensus(config, capture):
    first, duplicate = observe_sequence(config, [observation(1_000, 2), observation(capture, 2)])
    assert duplicate.decision.reason == "REJECT_OUT_OF_ORDER_OBSERVATION"
    assert duplicate.sync_state == first.sync_state
    assert duplicate.resulting_clock_state == first.resulting_clock_state


def test_phase_hint_may_advance_but_cannot_regress_across_missing_hints(config):
    config = replace(config, tracking_consensus_count=1)
    outcomes = observe_sequence(config, [
        observation(1_000, 1, phase="double"), observation(2_000, 2, phase=None),
        observation(3_000, 3, phase="normal"), observation(4_000, 4, phase="triple"),
    ])
    assert outcomes[1].decision.disposition is TimeSyncDisposition.ACCEPT
    assert outcomes[2].decision.reason == "REJECT_PHASE_INCONSISTENT"
    assert outcomes[3].decision.disposition is TimeSyncDisposition.ACCEPT


def test_unordered_phase_configuration_requires_equal_known_hints(config):
    config = replace(config, allowed_phase_hints=())
    outcomes = observe_sequence(config, [
        observation(1_000, 1, phase="custom"), observation(2_000, 2, phase="changed"),
    ])
    assert outcomes[-1].decision.reason == "REJECT_PHASE_INCONSISTENT"


def test_countdown_progression_uses_timer_convention(config):
    config = replace(config, timer_convention=TimerConvention(10_000, TimerDirection.COUNT_DOWN, 1_000))
    outcomes = observe_sequence(config, [
        observation(1_000, 8), observation(2_000, 7), observation(3_000, 8),
    ])
    assert outcomes[1].decision.disposition is TimeSyncDisposition.ACCEPT
    assert outcomes[1].decision.residual_ns == 1_000
    assert outcomes[2].decision.reason == "REJECT_TIMER_PROGRESSION"


def test_tracking_requires_stability_and_uses_its_tighter_limit(config):
    config = replace(config, stability_count=2)
    outcomes = observe_sequence(config, [
        observation(1_000, 1), observation(2_000, 2),
        observation(3_000, 3), observation(4_000, 4),
        observation(5_000, 7),
    ])
    assert outcomes[1].sync_state.health is SyncHealth.ACQUIRING
    assert outcomes[3].sync_state.health is SyncHealth.SYNCED
    assert outcomes[4].decision.reason == "REJECT_RESIDUAL_LIMIT"
    assert outcomes[4].sync_state.last_accepted_observation_capture_time == 4_000


def test_tracking_uses_its_own_consensus_count(config):
    config = replace(config, acquisition_consensus_count=3, tracking_consensus_count=2)
    outcomes = observe_sequence(config, [
        observation(1_000, 1), observation(2_000, 2), observation(3_000, 3),
        observation(4_000, 5), observation(5_000, 6),
    ])
    assert outcomes[2].sync_state.health is SyncHealth.SYNCED
    assert outcomes[3].decision.reason == "REJECT_INSUFFICIENT_CONSENSUS"
    assert outcomes[4].decision.disposition is TimeSyncDisposition.ACCEPT
    assert outcomes[4].sync_state.clock_revision == 1


@pytest.mark.parametrize("second_capture, accepted", [(8_050, True), (8_051, False)])
def test_tracking_spread_boundary_is_inclusive(config, second_capture, accepted):
    initial = acquired(config)
    outcomes = observe_sequence(
        config, [observation(7_000, 9), observation(second_capture, 10)],
        initial.resulting_clock_state, initial.sync_state,
    )
    assert (outcomes[-1].decision.disposition is TimeSyncDisposition.ACCEPT) is accepted
    if not accepted:
        assert outcomes[-1].decision.reason == "REJECT_RESIDUAL_SPREAD"


def test_acquisition_spread_is_wider_than_tracking_spread(config):
    result = observe_sequence(config, [observation(1_000, 2), observation(2_100, 3)])[-1]
    assert result.decision.disposition is TimeSyncDisposition.ACCEPT
    assert result.decision.applied_correction_ns == 900


def test_acquisition_waits_for_tracking_range_after_multiple_limited_corrections(config):
    outcomes = observe_sequence(config, [
        observation(1_000, 6), observation(2_000, 7),
        observation(7_000, 12), observation(8_000, 13),
        observation(13_000, 18), observation(14_000, 19),
    ])

    assert outcomes[1].decision.disposition is TimeSyncDisposition.ACCEPT_WITH_LIMIT
    assert outcomes[1].sync_state.health is SyncHealth.ACQUIRING
    assert outcomes[1].sync_state.stable_acceptance_count == 0
    assert outcomes[3].decision.disposition is TimeSyncDisposition.ACCEPT_WITH_LIMIT
    assert outcomes[3].sync_state.health is SyncHealth.ACQUIRING
    assert outcomes[3].sync_state.stable_acceptance_count == 0
    assert outcomes[5].decision.disposition is TimeSyncDisposition.ACCEPT
    assert outcomes[5].sync_state.health is SyncHealth.SYNCED
    assert outcomes[5].sync_state.stable_acceptance_count == 1


@pytest.mark.parametrize("capture", [3_000, 6_000])
def test_new_slew_replaces_only_future_schedule_and_preserves_history(config, capture):
    initial = acquired(config)
    config = replace(config, tracking_consensus_count=1)
    original = initial.resulting_clock_state
    # At 3000 old projection=3250 (residual=750); at 6000 it is 7000 (residual=1000).
    result = TimeSynchronizer().observe(
        original, initial.sync_state, observation(capture, 4 if capture == 3_000 else 8), config,
    )
    changed = result.resulting_clock_state
    assert result.decision.disposition is TimeSyncDisposition.ACCEPT
    assert result.sync_state.clock_revision == 2
    assert result.sync_state.last_clock_update_monotonic_ns == capture
    assert [changed.project(time) for time in range(capture + 1)] == [
        original.project(time) for time in range(capture + 1)
    ]
    assert changed.segments[-1].monotonic_anchor_ns == capture + 4_000
    assert changed.project(capture + 4_000) == (8_000 if capture == 3_000 else 12_000)
    assert changed.project(capture + 5_000) == (9_000 if capture == 3_000 else 13_000)


def test_zero_correction_during_slew_preserves_pending_return_to_normal(config):
    initial = acquired(config)
    result = TimeSynchronizer().observe(
        initial.resulting_clock_state, initial.sync_state, observation(3_000, 3),
        replace(config, tracking_consensus_count=1),
    )
    assert result.decision.disposition is TimeSyncDisposition.ACCEPT
    assert result.resulting_clock_state == initial.resulting_clock_state
    assert result.sync_state.clock_revision == 1
    assert result.sync_state.last_clock_update_monotonic_ns == 2_000
    assert result.sync_state.last_accepted_observation_capture_time == 3_000


def test_equivalent_integer_slew_does_not_advance_clock_revision_or_update_time(config):
    config = replace(config, tracking_consensus_count=1)
    _, initial, result = observe_sequence(config, [
        observation(1_002, 0), observation(2_002, 1), observation(4_002, 3),
    ])
    assert initial.decision.applied_correction_ns == -2
    assert initial.sync_state.clock_revision == 1
    assert initial.sync_state.last_clock_update_monotonic_ns == 2_002
    assert result.decision.requested_correction_ns == -1
    assert result.decision.disposition is TimeSyncDisposition.ACCEPT
    assert result.sync_state.clock_revision == 1
    assert result.sync_state.last_clock_update_monotonic_ns == 2_002
    assert result.decision.previous_clock_revision == result.decision.resulting_clock_revision == 1
    assert result.sync_state.last_accepted_observation_capture_time == 4_002
    assert result.sync_state.last_success_monotonic_ns == 4_002
    assert result.resulting_clock_state == initial.resulting_clock_state
    assert [result.resulting_clock_state.project(time) for time in
            (4_001, 4_002, 4_003, 6_002, 8_002, 10**18)] == [
        4_000, 4_001, 4_001, 6_000, 8_000, 10**18 - 2,
    ]


def test_equivalent_minus_three_then_minus_two_slew_preserves_revision(config):
    original = ClockModelState.initial(0)
    original = original.append_continuous_segment(100, 2, 5)
    original = original.append_continuous_segment(105, 1, 1)
    state = SyncState(
        health=SyncHealth.SYNCED,
        clock_revision=4,
        last_clock_update_monotonic_ns=100,
    )
    result = TimeSynchronizer().observe(
        original,
        state,
        observation(101, 97),
        replace(
            config,
            timer_convention=TimerConvention(0, TimerDirection.COUNT_UP, 1),
            tracking_consensus_count=1,
            tracking_residual_limit_ns=2,
            deadband_ns=0,
            max_correction_ns=2,
            slew_duration_ns=5,
        ),
    )

    assert result.decision.requested_correction_ns == -2
    assert result.resulting_clock_state == original
    assert result.sync_state.clock_revision == 4
    assert result.sync_state.last_clock_update_monotonic_ns == 100


def test_nonunit_final_tail_change_advances_revision_after_equal_finite_prefix(config):
    original = ClockModelState.initial(0).append_continuous_segment(100, 3, 4)
    replacement = original.append_continuous_segment(104, 1, 1)
    # Even every finite tick checked by the old equivalence proof agrees.
    assert [original.project(time) for time in range(100, 105)] == [100, 100, 101, 102, 103]
    assert [replacement.project(time) for time in range(100, 105)] == [100, 100, 101, 102, 103]
    assert original.project(108) == 106
    assert replacement.project(108) == 107

    result = TimeSynchronizer().observe(
        original,
        SyncState(
            health=SyncHealth.SYNCED,
            clock_revision=4,
            last_clock_update_monotonic_ns=99,
        ),
        observation(100, 98),
        replace(
            config,
            timer_convention=TimerConvention(0, TimerDirection.COUNT_UP, 1),
            tracking_consensus_count=1,
            slew_duration_ns=4,
        ),
    )

    assert result.decision.disposition is TimeSyncDisposition.ACCEPT
    assert result.decision.requested_correction_ns == -1
    assert result.sync_state.clock_revision == 5
    assert result.sync_state.last_clock_update_monotonic_ns == 100
    assert result.decision.previous_clock_revision == 4
    assert result.decision.resulting_clock_revision == 5
    assert result.decision.resulting_clock_state == replacement
    assert result.resulting_clock_state == replacement
    assert result.resulting_clock_state.project(108) == 107


@pytest.mark.parametrize(
    "left_rates, right_rates, start, probe, left_value, right_value, equal",
    [
        pytest.param(
            ((100, 1, 2),), ((100, 1, 2), (102, 2, 4)),
            101, 108, 104, 104, True, id="same-affine-tail-different-anchors",
        ),
        pytest.param(
            ((100, 1, 2), (104, 1, 1)), ((100, 2, 3), (104, 1, 1)),
            100, 103, 101, 102, False, id="finite-interior-differs",
        ),
        pytest.param(
            ((100, 3, 4),), ((100, 3, 4), (104, 1, 1)),
            100, 108, 106, 107, False, id="tail-rate-differs",
        ),
        pytest.param(
            ((100, 1, 2),), ((100, 1, 2), (101, 1, 2)),
            101, 102, 101, 100, False, id="tail-intercept-differs-after-equal-anchor",
        ),
        pytest.param(
            ((100, 2, 5), (105, 1, 1)),
            ((100, 2, 5), (101, 3, 5), (106, 1, 1)),
            101, 103, 101, 101, True, id="different-affine-pieces-same-integer-mapping",
        ),
        pytest.param(
            ((100, 1, 2), (104, 1, 1)), ((100, 2, 3), (104, 1, 1)),
            110, 111, 109, 109, True, id="compare-only-from-requested-start",
        ),
    ],
)
def test_integer_mapping_equivalence_covers_finite_pieces_and_infinite_tail(
    left_rates, right_rates, start, probe, left_value, right_value, equal,
):
    left = ClockModelState.initial(0)
    for anchor, numerator, denominator in left_rates:
        left = left.append_continuous_segment(anchor, numerator, denominator)
    right = ClockModelState.initial(0)
    for anchor, numerator, denominator in right_rates:
        right = right.append_continuous_segment(anchor, numerator, denominator)

    assert left.project(probe) == left_value
    assert right.project(probe) == right_value
    assert _integer_mappings_are_equal(left, right, start) is equal
    assert _integer_mappings_are_equal(right, left, start) is equal


@pytest.mark.parametrize("initial_offset, max_correction, capture, expected_next", [
    (3, 2_000, 4_003, 4_001),
    (4, 1, 4_004, 4_002),
])
def test_one_nanosecond_replacement_is_not_skipped_when_future_mapping_differs(
    config, initial_offset, max_correction, capture, expected_next,
):
    initial = observe_sequence(config, [
        observation(1_000 + initial_offset, 0),
        observation(2_000 + initial_offset, 1),
    ])[-1]
    original = initial.resulting_clock_state
    result = TimeSynchronizer().observe(
        original, initial.sync_state, observation(capture, 3),
        replace(config, tracking_consensus_count=1, max_correction_ns=max_correction),
    )
    assert result.decision.applied_correction_ns == -1
    assert result.sync_state.clock_revision == 2
    assert result.sync_state.last_clock_update_monotonic_ns == capture
    assert result.resulting_clock_state.project(capture + 1) == expected_next
    if initial_offset == 3:
        # The ultimate offset is equal, but the old next tick does not slip.
        assert original.project(capture + 1) == 4_002
    else:
        # The old next tick slips, but it still has another correction pending.
        assert result.resulting_clock_state.project(10_000) == 9_997
        assert original.project(10_000) == 9_996


def test_equivalent_slew_check_handles_huge_duration_without_tick_enumeration(config):
    config = replace(config, tracking_consensus_count=1, slew_duration_ns=4_000_000_000_000_000_000)
    _, initial, result = observe_sequence(config, [
        observation(1_002, 0), observation(2_002, 1),
        observation(2_000_000_000_000_002_002, 2_000_000_000_000_001),
    ])
    assert result.decision.requested_correction_ns == -1
    assert result.sync_state.clock_revision == 1
    assert result.sync_state.last_clock_update_monotonic_ns == 2_002
    assert result.resulting_clock_state == initial.resulting_clock_state
    assert result.resulting_clock_state.project(10**20) == 10**20 - 2


@pytest.mark.parametrize("scale", [1, 10**50], ids=["example-policy", "huge-equivalent-policy"])
def test_large_floor_equivalent_slew_preserves_revision_with_bounded_proof_work(scale):
    config = load_versioned_yaml(
        Path(__file__).resolve().parents[3] / "configs" / "time-sync.example.yaml"
    ).time_sync_config
    if scale != 1:
        config = replace(
            config,
            timer_convention=TimerConvention(0, TimerDirection.COUNT_UP, 1_000_000_000 * scale),
            **{field: getattr(config, field) * scale for field in (
                "acquisition_residual_limit_ns", "tracking_residual_limit_ns",
                "acquisition_residual_spread_ns", "tracking_residual_spread_ns",
                "deadband_ns", "hard_outlier_ns", "max_correction_ns", "slew_duration_ns",
            )},
        )
    duration = 2_000_000_000 * scale
    capture = 20_250_000_000 * scale
    original = ClockModelState.initial(0).append_continuous_segment(
        capture, 14 * duration + 1, 16 * duration,
    ).append_continuous_segment(capture + duration, 1, 1)
    # For 0 <= x <= duration the old rate adds x/(16*duration) <= 1/16
    # to 7*x/8, whose fractional part is at most 7/8. Thus every floor,
    # including both boundaries and the continuing unit tail, is identical.
    pending = TimeSynchronizer().observe(
        original,
        SyncState(
            health=SyncHealth.SYNCED,
            clock_revision=4,
            last_clock_update_monotonic_ns=20_150_000_000 * scale,
        ),
        observation(capture - 50_000_000 * scale, 19),
        config,
    )
    assert pending.decision.reason == "REJECT_INSUFFICIENT_CONSENSUS"
    proof_steps = 0

    def bound_clock_work(frame, event, arg):
        nonlocal proof_steps
        if event == "line" and frame.f_code.co_filename == clock_module.__file__:
            proof_steps += 1
            assert proof_steps <= 10_000, "clock proof exceeded 10,000 Python steps"
        return bound_clock_work

    previous_trace = sys.gettrace()
    try:
        sys.settrace(bound_clock_work)
        result = TimeSynchronizer().observe(
            original, pending.sync_state, observation(capture, 19), config,
        )
    finally:
        sys.settrace(previous_trace)

    assert 0 < proof_steps <= 10_000
    assert result.decision.disposition is TimeSyncDisposition.ACCEPT
    assert result.decision.requested_correction_ns == -250_000_000 * scale
    assert result.decision.applied_correction_ns == -250_000_000 * scale
    assert result.resulting_clock_state == original
    assert result.decision.resulting_clock_state == original
    assert result.sync_state.clock_revision == 4
    assert result.decision.previous_clock_revision == result.decision.resulting_clock_revision == 4
    assert result.sync_state.last_clock_update_monotonic_ns == 20_150_000_000 * scale
    assert result.sync_state.last_accepted_observation_capture_time == capture
    assert result.sync_state.last_success_monotonic_ns == capture


def test_finite_floor_equivalence_rejects_cancelling_interior_differences():
    left = ClockModelState((ClockSegment(0, 0, 1, 3), ClockSegment(8, 2, 1, 1)))
    right = ClockModelState((ClockSegment(-3, 0, 1, 5), ClockSegment(8, 2, 1, 1)))
    # The two affine pieces cross at 4.5. Equal endpoints and equal whole
    # sums (both 9) hide opposite one-nanosecond errors at x=2 and x=6.
    assert [left.project(time) for time in range(9)] == [0, 0, 0, 1, 1, 1, 2, 2, 2]
    assert [right.project(time) for time in range(9)] == [0, 0, 1, 1, 1, 1, 1, 2, 2]
    assert not _integer_mappings_are_equal(left, right, 0)
    assert not _integer_mappings_are_equal(right, left, 0)


def test_ocr_disappearance_requires_no_clock_mutation(config):
    result = acquired(config)
    model = result.resulting_clock_state
    assert [model.project(time) for time in (3_000, 6_000, 100_000)] == [3_250, 7_000, 101_000]
    assert result.sync_state.clock_revision == 1
    assert result.sync_state.last_success_monotonic_ns == 2_000


def test_sync_is_exact_beyond_float_integer_precision(config):
    anchor = 10_000_000_000_000_003
    model = ClockModelState.initial(anchor)
    outcome = observe_sequence(config, [
        observation(anchor + 1_000, 2), observation(anchor + 2_000, 3),
    ], model=model)[-1]
    assert outcome.resulting_clock_state.project(anchor + 2_001) == 2_001
    assert outcome.resulting_clock_state.project(anchor + 6_000) == 7_000
    assert type(outcome.decision.residual_ns) is int


def test_identical_input_produces_identical_decision_id_and_outcome(config):
    first = acquired(config)
    again = acquired(config)
    assert first == again
    assert first.decision.decision_id == again.decision.decision_id
    stale = TimeSynchronizer().observe(
        first.resulting_clock_state, first.sync_state, observation(2_000, 3), config,
    )
    assert stale.decision.decision_id != first.decision.decision_id


def test_sync_snapshots_are_immutable(config):
    result = acquired(config)
    with pytest.raises(FrozenInstanceError):
        config.max_correction_ns = 3_000
    with pytest.raises(FrozenInstanceError):
        result.sync_state.clock_revision = 9
    with pytest.raises(FrozenInstanceError):
        result.sync_state = SyncState()
    pending = [observation(1_000, 2)]
    state = SyncState(consensus_observations=pending)
    pending.clear()
    assert len(state.consensus_observations) == 1


@pytest.mark.parametrize("field", [
    "acquisition_residual_limit_ns", "tracking_residual_limit_ns",
    "acquisition_consensus_count", "tracking_consensus_count",
    "acquisition_residual_spread_ns", "tracking_residual_spread_ns",
    "deadband_ns", "hard_outlier_ns", "max_correction_ns", "slew_duration_ns", "stability_count",
])
@pytest.mark.parametrize("invalid", [True, 1.5])
def test_config_rejects_noninteger_timing_and_counts(config, field, invalid):
    with pytest.raises(TypeError, match="integer"):
        replace(config, **{field: invalid})


@pytest.mark.parametrize("changes", [
    {"acquisition_consensus_count": 1}, {"tracking_consensus_count": 0},
    {"stability_count": 0}, {"slew_duration_ns": 0}, {"max_correction_ns": -1},
    {"deadband_ns": -1}, {"tracking_residual_limit_ns": -1},
    {"acquisition_residual_spread_ns": -1}, {"tracking_residual_spread_ns": -1},
    {"confidence_floor": Fraction(-1, 10)}, {"confidence_floor": Fraction(11, 10)},
    {"tracking_residual_limit_ns": 6_001}, {"hard_outlier_ns": 5_999},
    {"tracking_residual_spread_ns": 101}, {"deadband_ns": 1_501},
    {"allowed_phase_hints": ("normal", "normal")}, {"allowed_phase_hints": ("",)},
])
def test_config_rejects_invalid_policy(config, changes):
    with pytest.raises(ValueError):
        replace(config, **changes)


@pytest.mark.parametrize("invalid", [0.8, 1, True])
def test_config_rejects_noncanonical_confidence_floor(config, invalid):
    with pytest.raises(TypeError, match="Fraction"):
        replace(config, confidence_floor=invalid)
