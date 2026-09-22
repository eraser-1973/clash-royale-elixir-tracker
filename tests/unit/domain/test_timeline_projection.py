"""Behavioral contracts for the initial causal Timeline projection."""

from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from itertools import permutations
from uuid import UUID

import pytest

from cr_elixir_tracker.domain.clock import ClockModelState, ClockSegment
from cr_elixir_tracker.domain.confidence import (
    ConfidencePolicy,
    DecisionContext,
    decide_detection,
)
from cr_elixir_tracker.domain.ids import (
    ActionId, DecisionId, DetectionId, EventId, SessionId,
)
from cr_elixir_tracker.domain.timeline import (
    EffectivePlayEvent,
    project_timeline,
)
from cr_elixir_tracker.domain.timeline_facts import (
    ManualEventAddedFact,
    RawDetectionFact,
)


SESSION = SessionId(UUID(int=1))
CLOCK = ClockModelState.initial(1_000)
POLICY = ConfidencePolicy("decision-v1", Fraction(9, 10), Fraction(3, 5))


def raw(number=1, sequence=1, **changes):
    values = dict(
        session_id=SESSION,
        generation=1,
        runtime_sequence=sequence,
        detection_id=DetectionId(UUID(int=number)),
        estimated_play_monotonic_ns=1_100,
        emitted_monotonic_ns=1_200,
        predicted_card_id="knight",
        event_confidence=Fraction(19, 20),
        card_confidence=Fraction(9, 10),
        combined_confidence=Fraction(9, 10),
        vision_config_ref="vision-v1",
        clock_revision=5,
    )
    values.update(changes)
    return RawDetectionFact(**values)


def decision(detection, number=1, sequence=2, **changes):
    result = decide_detection(
        detection, POLICY,
        DecisionContext(
            DecisionId(UUID(int=number)), EventId(UUID(int=number)),
            sequence, 1_300,
        ),
    )
    return replace(result, **changes)


def project(records, cutoff=100, **kwargs):
    return project_timeline(
        records, cutoff, clock_model=kwargs.pop("clock_model", CLOCK), **kwargs,
    )


def test_auto_decision_creates_distinct_event_with_complete_evidence_and_lineage():
    detection = raw()
    accepted = decision(detection)
    result = project([detection, accepted])
    event, = result.view.effective_events

    assert isinstance(event, EffectivePlayEvent)
    assert event is not detection
    assert (event.event_id, event.detection_id, event.decision_id) == (
        EventId(UUID(int=1)), DetectionId(UUID(int=1)), DecisionId(UUID(int=1)),
    )
    assert (event.card_id, event.effective_match_time_ns, event.source) == (
        "knight", 100, "AUTO_DETECTION",
    )
    assert (event.event_confidence, event.card_confidence, event.combined_confidence) == (
        Fraction(19, 20), Fraction(9, 10), Fraction(9, 10),
    )
    assert event.acceptance_source == "AUTO_ACCEPTED"
    assert event.activation_runtime_sequence == 2
    assert event.card_source_action_id is None
    assert event.time_source_action_id is None
    assert event.acceptance_source_action_id is None
    assert [
        (ref.record_type, ref.runtime_sequence, ref.record_id)
        for ref in event.contributing_records
    ] == [
        ("RawDetectionFact", 1, DetectionId(UUID(int=1))),
        ("DetectionDecisionFact", 2, DecisionId(UUID(int=1))),
    ]
    assert result.diagnostics == ()


@pytest.mark.parametrize(
    ("score", "status", "effective_count", "pending_count"),
    [
        (Fraction(9, 10), "AUTO_ACCEPTED", 1, 0),
        (Fraction(3, 5), "PENDING_REVIEW", 0, 1),
        (Fraction(59, 100), "RECORD_ONLY", 0, 0),
    ],
)
def test_recorded_route_controls_membership_and_remains_visible(
    score, status, effective_count, pending_count,
):
    detection = raw(combined_confidence=score)
    result = project([detection, decision(detection)])

    assert len(result.view.effective_events) == effective_count
    assert len(result.view.pending_reviews) == pending_count
    recent, = result.view.recent_statuses
    assert (recent.status, recent.event_id, recent.card_id) == (
        status, EventId(UUID(int=1)), "knight",
    )
    assert recent.runtime_sequence == 2
    assert recent.effective_match_time_ns == 100
    assert recent.detection_id == DetectionId(UUID(int=1))
    assert recent.decision_id == DecisionId(UUID(int=1))
    if pending_count:
        pending, = result.view.pending_reviews
        assert (pending.event_id, pending.card_id, pending.effective_match_time_ns) == (
            EventId(UUID(int=1)), "knight", 100,
        )
        assert (
            pending.event_confidence,
            pending.card_confidence,
            pending.combined_confidence,
        ) == (Fraction(19, 20), Fraction(9, 10), Fraction(3, 5))
        assert [ref.runtime_sequence for ref in pending.contributing_records] == [1, 2]


def test_raw_detection_alone_never_activates_or_requests_review():
    result = project([raw()])
    assert result.view.effective_events == ()
    assert result.view.pending_reviews == ()
    assert result.view.recent_statuses == ()


@pytest.mark.parametrize("cutoff", [0, 1, 2])
def test_cutoff_is_inclusive_and_never_reads_future_facts(cutoff):
    detection = raw()
    accepted = decision(detection)
    future = replace(accepted, runtime_sequence=3, session_id=SessionId(UUID(int=99)))
    result = project([future, accepted, detection, future], cutoff)

    assert len(result.view.effective_events) == int(cutoff == 2)
    assert result.diagnostics == ()


def test_all_input_permutations_preserve_causal_fold_and_replay():
    first = raw(sequence=1)
    second = raw(2, 2, combined_confidence=Fraction(3, 5))
    records = [first, second, decision(second, 2, 3), decision(first, 1, 4)]
    expected = project(records)

    assert [item.event_id for item in expected.view.effective_events] == [EventId(UUID(int=1))]
    assert [item.event_id for item in expected.view.pending_reviews] == [EventId(UUID(int=2))]
    assert [item.runtime_sequence for item in expected.view.recent_statuses] == [4, 3]
    for permutation in permutations(records):
        assert project(permutation) == expected
    assert project(records) == expected


def test_effective_order_uses_match_time_then_activation_sequence_not_ids_or_raw_order():
    first = raw(9, 1, estimated_play_monotonic_ns=1_150)
    second = raw(2, 2, estimated_play_monotonic_ns=1_100)
    third = raw(1, 3, estimated_play_monotonic_ns=1_100)
    result = project([
        first, second, third,
        decision(first, 9, 4), decision(second, 2, 5), decision(third, 1, 6),
    ])
    assert [event.event_id for event in result.view.effective_events] == [
        EventId(UUID(int=2)), EventId(UUID(int=1)), EventId(UUID(int=9)),
    ]


def test_pending_order_uses_decision_sequence_and_recent_statuses_are_newest_first():
    first = raw(9, 1, combined_confidence=Fraction(3, 5))
    second = raw(2, 2, combined_confidence=Fraction(3, 5))
    result = project([decision(second, 2, 4), decision(first, 9, 3), second, first])
    assert [item.event_id for item in result.view.pending_reviews] == [
        EventId(UUID(int=9)), EventId(UUID(int=2)),
    ]
    assert [item.event_id for item in result.view.recent_statuses] == [
        EventId(UUID(int=2)), EventId(UUID(int=9)),
    ]


@pytest.mark.parametrize("records", [
    lambda: [raw(), raw()], lambda: [raw(), decision(raw(), sequence=1)],
])
def test_duplicate_runtime_sequence_rejects_entire_projection(records):
    with pytest.raises(ValueError, match="runtime_sequence"):
        project(records())


@pytest.mark.parametrize("changes", [{"session_id": SessionId(UUID(int=2))}, {"generation": 2}])
def test_mixed_session_or_generation_rejects_projection(changes):
    detection = raw()
    with pytest.raises(ValueError, match="session|generation"):
        project([detection, replace(decision(detection), **changes)])


@pytest.mark.parametrize("include_raw", [False, True])
def test_missing_or_future_detection_is_never_retroactively_resolved(include_raw):
    detection = raw(sequence=3)
    records = [decision(detection, sequence=2)]
    if include_raw:
        records.append(detection)
    result = project(records)
    assert result.view.effective_events == ()
    assert result.view.recent_statuses == ()
    assert [item.code for item in result.diagnostics] == ["MISSING_PRIOR_DETECTION"]
    assert result.diagnostics[0].runtime_sequence == 2


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        (
            {"decision_id": DecisionId(UUID(int=2)), "event_id": EventId(UUID(int=2))},
            "DUPLICATE_DETECTION_DECISION",
        ),
        ({}, "DUPLICATE_DECISION_ID"),
    ],
)
def test_repeated_decisions_cannot_activate_same_detection_twice(changes, code):
    detection = raw()
    accepted = decision(detection)
    duplicate = replace(accepted, runtime_sequence=3, **changes)
    result = project([detection, accepted, duplicate])
    assert len(result.view.effective_events) == 1
    assert len(result.view.recent_statuses) == 1
    assert [item.code for item in result.diagnostics] == [code]


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"decision_id": DecisionId(UUID(int=1))}, "DUPLICATE_DECISION_ID"),
        ({"event_id": EventId(UUID(int=1))}, "DUPLICATE_EVENT_ID"),
    ],
)
def test_decision_and_event_ids_cannot_be_rebound_to_a_different_detection(changes, code):
    first, second = raw(), raw(2, 3)
    result = project([first, decision(first), second, decision(second, 2, 4, **changes)])
    assert [event.detection_id for event in result.view.effective_events] == [
        DetectionId(UUID(int=1)),
    ]
    assert [item.code for item in result.diagnostics] == [code]


def test_repeated_raw_id_cannot_replace_original_evidence():
    first = raw()
    duplicate = replace(first, runtime_sequence=2, predicted_card_id="fireball")
    result = project([first, duplicate, decision(first, sequence=3)])
    assert result.view.effective_events[0].card_id == "knight"
    assert [item.code for item in result.diagnostics] == ["DUPLICATE_DETECTION_ID"]


def test_invalid_raw_id_cannot_be_reused_to_replace_its_audit_identity():
    invalid = raw(duplicate_of_detection_id=DetectionId(UUID(int=99)))
    reused = raw(sequence=2)
    result = project([invalid, reused, decision(reused, sequence=3)])
    assert result.view.effective_events == ()
    assert [item.code for item in result.diagnostics] == [
        "MISSING_PRIOR_DUPLICATE_DETECTION", "DUPLICATE_DETECTION_ID",
        "MISSING_PRIOR_DETECTION",
    ]


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({}, "DUPLICATE_DECISION_ID"),
        ({"decision_id": DecisionId(UUID(int=2))}, "DUPLICATE_EVENT_ID"),
    ],
)
def test_invalid_decision_cannot_be_reissued_after_its_forward_reference_arrives(changes, code):
    detection = raw(sequence=2)
    early = decision(detection, sequence=1)
    later = replace(early, runtime_sequence=3, **changes)
    result = project([early, detection, later])
    assert result.view.effective_events == ()
    assert [item.code for item in result.diagnostics] == ["MISSING_PRIOR_DETECTION", code]


@pytest.mark.parametrize(
    "changes",
    [
        {"event_confidence": Fraction(1)},
        {"card_confidence": Fraction(1)},
        {"combined_confidence": Fraction(1)},
        {"structural_valid": False},
        {"auto_blocking_warnings": ("gap",)},
        {"duplicate_of_detection_id": DetectionId(UUID(int=7))},
    ],
)
def test_decision_evidence_must_match_earlier_raw_detection(changes):
    detection = raw()
    result = project([detection, decision(detection, **changes)])
    assert result.view.effective_events == ()
    assert [item.code for item in result.diagnostics] == ["DECISION_EVIDENCE_MISMATCH"]


def test_decision_timestamp_cannot_precede_raw_emission():
    detection = raw()
    result = project([detection, decision(detection, decided_at_monotonic_ns=1_199)])
    assert result.view.effective_events == ()
    assert [item.code for item in result.diagnostics] == ["DECISION_BEFORE_DETECTION"]


@pytest.mark.parametrize("duplicate_number", [1, 2, 99])
def test_raw_duplicate_reference_requires_an_existing_earlier_detection(duplicate_number):
    first = raw(1, 1, duplicate_of_detection_id=DetectionId(UUID(int=duplicate_number)))
    future = raw(2, 2)
    result = project([first, future, decision(first, 1, 3)])
    assert result.view.effective_events == ()
    assert [item.code for item in result.diagnostics] == [
        "MISSING_PRIOR_DUPLICATE_DETECTION", "MISSING_PRIOR_DETECTION",
    ]


def test_valid_prior_duplicate_is_reviewable_with_immutable_linkage():
    first = raw()
    duplicate = raw(2, 2, duplicate_of_detection_id=first.detection_id)
    result = project([first, duplicate, decision(duplicate, 2, 3)])
    assert result.view.effective_events == ()
    assert result.view.pending_reviews[0].detection_id == DetectionId(UUID(int=2))
    assert result.diagnostics == ()


@pytest.mark.parametrize("score", [Fraction(9, 10), Fraction(59, 100)])
def test_unknown_card_can_be_pending_or_record_only_but_never_effective(score):
    detection = raw(predicted_card_id=None, combined_confidence=score)
    result = project([detection, decision(detection)])
    assert result.view.effective_events == ()
    assert len(result.view.pending_reviews) == int(score == Fraction(9, 10))
    assert result.view.recent_statuses[0].card_id is None
    assert result.diagnostics == ()


@pytest.mark.parametrize(
    "changes",
    [
        {"predicted_card_id": None},
        {"structural_valid": False},
        {"auto_blocking_warnings": ("gap",)},
        {"event_confidence": Fraction(3, 5)},
        {"card_confidence": Fraction(3, 5)},
        {"combined_confidence": Fraction(3, 5)},
    ],
)
def test_impossible_recorded_auto_route_is_rejected(changes):
    detection = raw(**changes)
    result = project([detection, decision(detection, route="AUTO_ACCEPTED")])
    assert result.view.effective_events == ()
    assert [item.code for item in result.diagnostics] == ["INVALID_AUTO_ACCEPTANCE"]


def test_duplicate_evidence_cannot_be_forged_into_automatic_acceptance():
    first = raw()
    duplicate = raw(2, 2, duplicate_of_detection_id=first.detection_id)
    result = project([first, duplicate, decision(duplicate, 2, 3, route="AUTO_ACCEPTED")])
    assert result.view.effective_events == ()
    assert [item.code for item in result.diagnostics] == ["INVALID_AUTO_ACCEPTANCE"]


def test_piecewise_clock_projects_estimated_play_time_not_emission_or_decision_time():
    detection = raw(estimated_play_monotonic_ns=1_103)
    clock = ClockModelState((ClockSegment(1_000, 0, 1, 1), ClockSegment(1_100, 100, 3, 2)))
    result = project([detection, decision(detection)], clock_model=clock)
    assert result.view.effective_events[0].effective_match_time_ns == 104
    assert detection.estimated_play_monotonic_ns == 1_103
    assert detection.clock_revision == 5


def test_clock_reprojection_accepts_prior_projection_without_mutating_facts_or_prior_output():
    detection = raw()
    records = [detection, decision(detection)]
    before = project(records)
    after = project(records, clock_model=ClockModelState.initial(900), previous_projection=before)
    assert before.view.effective_events[0].effective_match_time_ns == 100
    assert after.view.effective_events[0].effective_match_time_ns == 200
    assert records == [raw(), decision(raw())]
    assert (
        before.view.effective_events[0].contributing_records
        == after.view.effective_events[0].contributing_records
    )


def test_changing_clock_revision_metadata_alone_does_not_change_projected_view():
    detection = raw()
    accepted = decision(detection)
    assert project([detection, accepted]).view == project([
        replace(detection, clock_revision=99), accepted,
    ]).view


def test_pre_clock_detection_has_diagnostic_and_cannot_activate():
    detection = raw(estimated_play_monotonic_ns=999)
    result = project([detection, decision(detection)])
    assert result.view.effective_events == ()
    assert [item.code for item in result.diagnostics] == ["UNPROJECTABLE_DETECTION"]


def test_manual_action_uses_the_canonical_timeline_view():
    action = ManualEventAddedFact(
        SESSION, 1, 1, ActionId(UUID(int=1)), EventId(UUID(int=1)),
        1_100, "fireball", 100, "user-v1", "command-1",
    )
    result = project([action])
    event, = result.view.effective_events
    assert (event.event_id, event.card_id, event.source) == (
        EventId(UUID(int=1)), "fireball", "MANUAL",
    )
    assert result.diagnostics == ()


def test_returned_projection_has_only_immutable_collections_and_no_caller_aliases():
    detection = raw()
    records = [detection, decision(detection)]
    result = project(records)
    event = result.view.effective_events[0]
    records.clear()

    assert len(result.view.effective_events) == 1
    for collection in (
        result.view.effective_events, result.view.pending_reviews,
        result.view.recent_statuses, result.diagnostics, event.contributing_records,
    ):
        assert type(collection) is tuple
    for value, field, replacement in (
        (result, "view", None), (result.view, "effective_events", ()),
        (event, "card_id", "fireball"),
        (event.contributing_records[0], "runtime_sequence", 99),
        (result.view.recent_statuses[0], "status", "PENDING_REVIEW"),
    ):
        assert not hasattr(value, "__dict__")
        with pytest.raises(FrozenInstanceError):
            setattr(value, field, replacement)


def test_pending_and_diagnostic_results_are_independently_immutable():
    detection = raw(combined_confidence=Fraction(3, 5))
    result = project([detection, decision(detection), decision(detection, sequence=3)])
    for value, field, replacement in (
        (result.view.pending_reviews[0], "card_id", "fireball"),
        (result.diagnostics[0], "code", "changed"),
    ):
        assert not hasattr(value, "__dict__")
        with pytest.raises(FrozenInstanceError):
            setattr(value, field, replacement)


def test_view_and_lineage_constructors_snapshot_mutable_input_containers():
    detection = raw()
    result = project([detection, decision(detection)])
    events = list(result.view.effective_events)
    refs = list(events[0].contributing_records)
    copied_view = replace(result.view, effective_events=events)
    copied_event = replace(events[0], contributing_records=refs)
    events.clear()
    refs.clear()
    assert len(copied_view.effective_events) == 1
    assert len(copied_event.contributing_records) == 2
    assert type(copied_view.effective_events) is tuple
    assert type(copied_event.contributing_records) is tuple


@pytest.mark.parametrize("cutoff", [True, 1.5, -1])
def test_invalid_cutoff_is_rejected(cutoff):
    with pytest.raises((TypeError, ValueError), match="cutoff_runtime_sequence"):
        project([], cutoff)


def test_clock_model_is_required_and_must_be_typed():
    with pytest.raises(TypeError, match="clock_model"):
        project_timeline([], 0)
    with pytest.raises(TypeError, match="clock_model"):
        project_timeline([], 0, clock_model=object())


@pytest.mark.parametrize("changes", [{"session_id": SessionId(UUID(int=2))}, {"generation": 2}])
def test_prior_projection_must_belong_to_the_same_context(changes):
    first = raw()
    before = project([first, decision(first)])
    other = replace(first, **changes)
    with pytest.raises(ValueError, match="previous_projection"):
        project([other, decision(other)], previous_projection=before)


def test_projection_boundary_rejects_untyped_records_and_previous_projection():
    with pytest.raises(TypeError, match="TimelineFact"):
        project([object()])
    with pytest.raises(TypeError, match="previous_projection"):
        project([], previous_projection=object())


def test_empty_projection_is_a_valid_read_only_query_surface():
    result = project([], 0)
    assert result.view.effective_events == ()
    assert result.view.pending_reviews == ()
    assert result.view.recent_statuses == ()
    assert result.diagnostics == ()
    assert result.session_id is None
    assert result.generation is None
    assert result.cutoff_runtime_sequence == 0
