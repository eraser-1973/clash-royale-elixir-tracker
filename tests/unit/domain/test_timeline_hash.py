"""Canonical semantic hashing and revision contracts for Timeline views."""

from dataclasses import replace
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
    ActionId,
    DecisionId,
    DetectionId,
    EventId,
    SessionId,
)
from cr_elixir_tracker.domain.timeline import canonical_timeline_hash, project_timeline
from cr_elixir_tracker.domain.timeline_facts import (
    EventRestoredFact,
    EventWithdrawalFact,
    ManualEventAddedFact,
    RawDetectionFact,
    UserActionRevertedFact,
    UserCorrectionFact,
    UserReviewActionFact,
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
        detection,
        POLICY,
        DecisionContext(
            DecisionId(UUID(int=number)),
            EventId(UUID(int=number)),
            sequence,
            1_300 + sequence,
        ),
    )
    return replace(result, **changes)


def action_id(number):
    return ActionId(UUID(int=100 + number))


def correction(event_number, number, sequence, **changes):
    values = dict(
        session_id=SESSION,
        generation=1,
        runtime_sequence=sequence,
        action_id=action_id(number),
        event_id=EventId(UUID(int=event_number)),
        occurred_monotonic_ns=1_400 + sequence,
        replacement_card_id="fireball",
        corrected_match_time_ns=None,
        action_config_ref="user-v1",
        source_command_id=f"command-{number}",
    )
    values.update(changes)
    return UserCorrectionFact(**values)


def review(event_number, decision_number, number, sequence, confirmed):
    return UserReviewActionFact(
        SESSION,
        1,
        sequence,
        action_id(number),
        EventId(UUID(int=event_number)),
        DecisionId(UUID(int=decision_number)),
        1_400 + sequence,
        confirmed,
        "user-v1",
        f"command-{number}",
    )


def manual(event_number, number, sequence, card_id="fireball", match_time=250):
    return ManualEventAddedFact(
        SESSION,
        1,
        sequence,
        action_id(number),
        EventId(UUID(int=event_number)),
        1_400 + sequence,
        card_id,
        match_time,
        "user-v1",
        f"command-{number}",
    )


def withdraw(event_number, number, sequence):
    return EventWithdrawalFact(
        SESSION,
        1,
        sequence,
        action_id(number),
        EventId(UUID(int=event_number)),
        1_400 + sequence,
        "user-v1",
        f"command-{number}",
    )


def restore(event_number, number, sequence):
    return EventRestoredFact(
        SESSION,
        1,
        sequence,
        action_id(number),
        EventId(UUID(int=event_number)),
        1_400 + sequence,
        "user-v1",
        f"command-{number}",
    )


def revert(target_number, number, sequence):
    return UserActionRevertedFact(
        SESSION,
        1,
        sequence,
        action_id(number),
        action_id(target_number),
        1_400 + sequence,
        "user-v1",
        f"command-{number}",
    )


def project(records=(), cutoff=0, *, clock=CLOCK, previous=None):
    return project_timeline(
        records,
        cutoff,
        clock_model=clock,
        previous_projection=previous,
    )


def test_empty_timeline_has_real_zero_revision_and_exact_schema_one_hash():
    result = project()

    assert result.view.revision == 0
    assert result.view.timeline_hash == (
        "0bb942c3953ec3e7e0e7cef46cf444423b85412be8460027737cdf15cfc3fd6c"
    )
    assert canonical_timeline_hash(()) == result.view.timeline_hash


def test_repeated_full_fold_and_input_permutations_have_one_revision_history():
    first = raw(1, 1)
    second = raw(2, 2, estimated_play_monotonic_ns=1_050)
    records = [
        first,
        second,
        decision(first, 1, 3),
        decision(second, 2, 4),
        correction(1, 1, 5),
    ]
    expected = project(records, 5)

    assert expected.view.revision == 3
    assert project(records, 5).view == expected.view
    for reordered in permutations(records):
        assert project(reordered, 5).view == expected.view


def test_pending_record_only_and_rejection_do_not_change_effective_revision():
    pending_raw = raw(
        1,
        1,
        card_confidence=Fraction(4, 5),
        combined_confidence=Fraction(4, 5),
    )
    pending_decision = decision(pending_raw, 1, 2)
    rejected = review(1, 1, 1, 3, False)
    record_only_raw = raw(2, 4, combined_confidence=Fraction(59, 100))
    record_only_decision = decision(record_only_raw, 2, 5)

    result = project(
        [
            pending_raw,
            pending_decision,
            rejected,
            record_only_raw,
            record_only_decision,
        ],
        5,
    )

    assert result.view.effective_events == ()
    assert result.view.revision == 0
    assert result.view.timeline_hash == canonical_timeline_hash(())


def test_invalid_and_duplicate_facts_do_not_advance_effective_revision():
    detection = raw()
    accepted = decision(detection)
    invalid = correction(99, 1, 3)
    duplicate = replace(accepted, runtime_sequence=4)
    before = project([detection, accepted], 2)
    after = project([detection, accepted, invalid, duplicate], 4)

    assert [item.code for item in after.diagnostics] == [
        "MISSING_PRIOR_EVENT",
        "DUPLICATE_DECISION_ID",
    ]
    assert after.view.revision == before.view.revision == 1
    assert after.view.timeline_hash == before.view.timeline_hash


def test_same_value_correction_changes_provenance_but_not_revision_or_hash():
    detection = raw()
    accepted = decision(detection)
    unchanged = correction(1, 1, 3, replacement_card_id="knight")
    before = project([detection, accepted], 2)
    after = project([detection, accepted, unchanged], 3)

    assert after.view.effective_events[0].card_source_action_id == unchanged.action_id
    assert after.view.revision == before.view.revision == 1
    assert after.view.timeline_hash == before.view.timeline_hash


def test_correction_and_revert_each_count_even_when_final_hash_returns_to_base():
    detection = raw()
    accepted = decision(detection)
    changed = correction(1, 1, 3)
    undone = revert(1, 2, 4)

    base = project([detection, accepted], 2)
    corrected = project([detection, accepted, changed], 3)
    reverted = project([detection, accepted, changed, undone], 4)

    assert corrected.view.timeline_hash != base.view.timeline_hash
    assert reverted.view.timeline_hash == base.view.timeline_hash
    assert (base.view.revision, corrected.view.revision, reverted.view.revision) == (
        1,
        2,
        3,
    )


def test_withdraw_and_restore_each_count_as_membership_transitions():
    detection = raw()
    accepted = decision(detection)
    removed = withdraw(1, 1, 3)
    recovered = restore(1, 2, 4)

    base = project([detection, accepted], 2)
    withdrawn = project([detection, accepted, removed], 3)
    restored = project([detection, accepted, removed, recovered], 4)

    assert withdrawn.view.timeline_hash == canonical_timeline_hash(())
    assert restored.view.timeline_hash == base.view.timeline_hash
    assert (base.view.revision, withdrawn.view.revision, restored.view.revision) == (
        1,
        2,
        3,
    )


def test_hash_schema_is_compact_sorted_utf8_json_with_decimal_integer_time():
    added = manual(1, 1, 1, card_id="骑士", match_time=100)
    result = project([added], 1)

    # SHA-256 of exactly:
    # {"events":[{"card_id":"骑士","effective_match_time_ns":100,
    # "event_id":"00000000-0000-0000-0000-000000000001"}],"schema_version":1}
    assert result.view.timeline_hash == (
        "ec139e9e7e3a080c78e259c1d34287efd864444b72e01bf3da7ca3923a7bc515"
    )


def test_timeline_view_rejects_a_well_formed_but_noncanonical_hash():
    view = project([manual(1, 1, 1)], 1).view

    with pytest.raises(ValueError, match="canonical"):
        replace(view, timeline_hash="0" * 64)


def test_canonical_hash_requires_a_sequence_of_effective_domain_events():
    event = project([manual(1, 1, 1)], 1).view.effective_events[0]

    with pytest.raises(TypeError, match="Sequence"):
        canonical_timeline_hash(iter((event,)))
    with pytest.raises(TypeError, match="EffectivePlayEvent"):
        canonical_timeline_hash([object()])


@pytest.mark.parametrize(
    ("changes", "error", "message"),
    [
        ({"event_id": UUID(int=9)}, TypeError, "event_id"),
        ({"card_id": ""}, ValueError, "card_id"),
        ({"effective_match_time_ns": True}, TypeError, "effective_match_time_ns"),
        ({"activation_runtime_sequence": True}, TypeError, "activation_runtime_sequence"),
    ],
)
def test_canonical_hash_rejects_malformed_semantic_domain_fields(
    changes, error, message,
):
    event = project([manual(1, 1, 1)], 1).view.effective_events[0]
    malformed = replace(event, **changes)

    with pytest.raises(error, match=message):
        canonical_timeline_hash((malformed,))


@pytest.mark.parametrize(
    "wrapped_value",
    [
        pytest.param("00000000-0000-0000-0000-000000000009", id="string"),
        pytest.param(True, id="bool"),
        pytest.param(object(), id="opaque-object"),
    ],
)
def test_canonical_hash_rejects_event_id_whose_wrapped_value_is_not_uuid(
    wrapped_value,
):
    event = project([manual(1, 1, 1)], 1).view.effective_events[0]
    malformed = replace(event, event_id=EventId(wrapped_value))

    with pytest.raises(TypeError, match="event_id.*UUID"):
        canonical_timeline_hash((malformed,))


@pytest.mark.parametrize(
    "wrapped_value",
    [
        pytest.param("00000000-0000-0000-0000-000000000009", id="string"),
        pytest.param(True, id="bool"),
        pytest.param(object(), id="opaque-object"),
    ],
)
def test_manual_fact_rejects_event_id_whose_wrapped_value_is_not_uuid(
    wrapped_value,
):
    with pytest.raises(TypeError, match="event_id.*UUID"):
        replace(manual(1, 1, 1), event_id=EventId(wrapped_value))


def test_only_membership_card_time_and_resulting_order_affect_hash():
    first = manual(1, 1, 1, card_id="knight", match_time=100)
    second = manual(2, 2, 2, card_id="fireball", match_time=100)
    base_events = project([first, second], 2).view.effective_events
    base_hash = canonical_timeline_hash(base_events)
    event = base_events[0]

    for changed in (
        replace(event, event_id=EventId(UUID(int=9))),
        replace(event, card_id="archers"),
    ):
        assert canonical_timeline_hash((changed, base_events[1])) != base_hash
    later = replace(event, effective_match_time_ns=101)
    assert canonical_timeline_hash((base_events[1], later)) != base_hash

    provenance_only = replace(
        event,
        source="AUTO_DETECTION",
        detection_id=DetectionId(UUID(int=9)),
        decision_id=DecisionId(UUID(int=9)),
        event_confidence=Fraction(1, 2),
        card_confidence=Fraction(1, 3),
        combined_confidence=Fraction(1, 4),
        acceptance_source="USER_CONFIRMED",
        activation_runtime_sequence=99,
        contributing_records=(),
        card_source_action_id=None,
        time_source_action_id=None,
        acceptance_source_action_id=None,
    )
    assert canonical_timeline_hash((provenance_only,)) == canonical_timeline_hash(
        (event,)
    )
    with pytest.raises(ValueError, match="canonical Timeline order"):
        canonical_timeline_hash(tuple(reversed(base_events)))

    reordered = replace(event, activation_runtime_sequence=3)
    assert canonical_timeline_hash((base_events[1], reordered)) != base_hash
    with pytest.raises(ValueError, match="canonical Timeline order"):
        canonical_timeline_hash((reordered, base_events[1]))


def test_canonical_hash_rejects_time_activation_and_event_id_order_reversals():
    earlier = project([manual(1, 1, 1, match_time=100)], 1).view.effective_events[0]
    later = project([manual(2, 2, 2, match_time=200)], 2).view.effective_events[0]
    same_time = project([
        manual(1, 1, 1, match_time=100),
        manual(2, 2, 2, match_time=100),
    ], 2).view.effective_events
    same_key_first = replace(same_time[0], activation_runtime_sequence=7)
    same_key_second = replace(same_time[1], activation_runtime_sequence=7)

    for malformed in (
        (later, earlier),
        tuple(reversed(same_time)),
        (same_key_second, same_key_first),
    ):
        with pytest.raises(ValueError, match="canonical Timeline order"):
            canonical_timeline_hash(malformed)


def test_timeline_view_rejects_noncanonical_effective_event_order():
    view = project([
        manual(1, 1, 1, match_time=100),
        manual(2, 2, 2, match_time=100),
    ], 2).view

    with pytest.raises(ValueError, match="canonical Timeline order"):
        replace(view, effective_events=tuple(reversed(view.effective_events)))


def test_canonical_hash_and_timeline_view_reject_duplicate_event_identity():
    view = project([
        manual(1, 1, 1, match_time=100),
        manual(2, 2, 2, match_time=100),
    ], 2).view
    first, second = view.effective_events
    duplicate = replace(second, event_id=first.event_id)

    with pytest.raises(ValueError, match="duplicate event_id"):
        canonical_timeline_hash((first, duplicate))
    with pytest.raises(ValueError, match="duplicate event_id"):
        replace(view, effective_events=(first, duplicate))


def test_same_time_order_is_stable_across_input_container_order():
    first = manual(9, 1, 1, card_id="knight", match_time=100)
    second = manual(1, 2, 2, card_id="fireball", match_time=100)
    expected = project([first, second], 2)
    reordered = project([second, first], 2)

    assert [event.event_id for event in expected.view.effective_events] == [
        first.event_id,
        second.event_id,
    ]
    assert expected.view.revision == reordered.view.revision == 2
    assert expected.view.timeline_hash == reordered.view.timeline_hash


def test_same_cutoff_clock_reprojection_preserves_or_bumps_previous_revision_once():
    detection = raw()
    records = [detection, decision(detection)]
    before = project(records, 2)
    equivalent_clock = ClockModelState((ClockSegment(900, -100, 1, 1),))

    equivalent = project(records, 2, clock=equivalent_clock, previous=before)
    changed = project(
        records,
        2,
        clock=ClockModelState.initial(900),
        previous=before,
    )
    repeated = project(
        records,
        2,
        clock=ClockModelState.initial(900),
        previous=changed,
    )

    assert equivalent.view.revision == before.view.revision == 1
    assert equivalent.view.timeline_hash == before.view.timeline_hash
    assert changed.view.revision == before.view.revision + 1 == 2
    assert changed.view.timeline_hash != before.view.timeline_hash
    assert repeated.view.revision == changed.view.revision
    assert repeated.view.timeline_hash == changed.view.timeline_hash
    assert project(records, 2, clock=ClockModelState.initial(900)).view.revision == 1


def test_clock_reprojection_bumps_once_when_automatic_same_time_order_changes():
    later_time_earlier_activation = raw(
        1,
        1,
        estimated_play_monotonic_ns=1_200,
        emitted_monotonic_ns=1_250,
    )
    earlier_time_later_activation = raw(
        2,
        2,
        estimated_play_monotonic_ns=1_100,
    )
    records = [
        later_time_earlier_activation,
        earlier_time_later_activation,
        decision(later_time_earlier_activation, 1, 3),
        decision(earlier_time_later_activation, 2, 4),
    ]
    before = project(records, 4)
    collapsed_clock = ClockModelState((ClockSegment(1_000, 0, 1, 1_000),))
    after = project(records, 4, clock=collapsed_clock, previous=before)

    assert [event.event_id for event in before.view.effective_events] == [
        EventId(UUID(int=2)),
        EventId(UUID(int=1)),
    ]
    assert [event.event_id for event in after.view.effective_events] == [
        EventId(UUID(int=1)),
        EventId(UUID(int=2)),
    ]
    assert after.view.revision == before.view.revision + 1 == 3
    assert after.view.timeline_hash != before.view.timeline_hash


def test_explicit_corrected_time_locks_clock_and_preserves_previous_revision():
    detection = raw()
    accepted = decision(detection)
    locked = correction(
        1,
        1,
        3,
        replacement_card_id=None,
        corrected_match_time_ns=200,
    )
    records = [detection, accepted, locked]
    before = project(records, 3)
    after = project(
        records,
        3,
        clock=ClockModelState.initial(900),
        previous=before,
    )

    assert before.view.effective_events[0].effective_match_time_ns == 200
    assert after.view.effective_events[0].effective_match_time_ns == 200
    assert before.view.revision == after.view.revision == 2
    assert before.view.timeline_hash == after.view.timeline_hash


@pytest.mark.parametrize(
    "unprojectable_clock",
    [ClockModelState.initial(1_200), ClockModelState((ClockSegment(900, -300, 1, 1),))],
    ids=["before-anchor", "negative-time"],
)
def test_active_corrected_time_survives_clock_that_cannot_project_detection(
    unprojectable_clock,
):
    detection = raw()
    accepted = decision(detection)
    locked = correction(
        1,
        1,
        3,
        replacement_card_id=None,
        corrected_match_time_ns=450,
    )
    records = [detection, accepted, locked]
    before = project(records, 3)
    after = project(
        records,
        3,
        clock=unprojectable_clock,
        previous=before,
    )

    event, = after.view.effective_events
    assert (event.card_id, event.effective_match_time_ns) == ("knight", 450)
    assert event.acceptance_source == "AUTO_ACCEPTED"
    assert event.time_source_action_id == locked.action_id
    assert event.activation_runtime_sequence == locked.runtime_sequence
    assert [ref.runtime_sequence for ref in event.contributing_records] == [1, 2, 3]
    assert [item.code for item in after.diagnostics] == ["UNPROJECTABLE_DETECTION"]
    assert after.view.revision == before.view.revision == 2
    assert after.view.timeline_hash == before.view.timeline_hash


@pytest.mark.parametrize(
    "unprojectable_clock",
    [ClockModelState.initial(1_200), ClockModelState((ClockSegment(900, -300, 1, 1),))],
    ids=["before-anchor", "negative-time"],
)
def test_corrected_time_revert_and_later_correction_toggle_unprojectable_event(
    unprojectable_clock,
):
    detection = raw()
    accepted = decision(detection)
    first_time = correction(
        1,
        1,
        3,
        replacement_card_id=None,
        corrected_match_time_ns=450,
    )
    undo = revert(1, 2, 4)
    later_time = correction(
        1,
        3,
        5,
        replacement_card_id=None,
        corrected_match_time_ns=500,
    )
    records = [detection, accepted, first_time, undo, later_time]

    base = project(records, 2, clock=unprojectable_clock)
    active = project(records, 3, clock=unprojectable_clock)
    reverted = project(records, 4, clock=unprojectable_clock)
    reactivated = project(records, 5, clock=unprojectable_clock)

    assert base.view.effective_events == ()
    first_event, = active.view.effective_events
    assert first_event.effective_match_time_ns == 450
    assert first_event.activation_runtime_sequence == first_time.runtime_sequence
    assert reverted.view.effective_events == ()
    later_event, = reactivated.view.effective_events
    assert later_event.effective_match_time_ns == 500
    assert later_event.activation_runtime_sequence == later_time.runtime_sequence
    assert later_event.acceptance_source == "AUTO_ACCEPTED"
    assert [ref.runtime_sequence for ref in later_event.contributing_records] == [
        1,
        2,
        3,
        4,
        5,
    ]
    assert [
        base.view.revision,
        active.view.revision,
        reverted.view.revision,
        reactivated.view.revision,
    ] == [0, 1, 2, 3]
    for result in (base, active, reverted, reactivated):
        assert [item.code for item in result.diagnostics] == [
            "UNPROJECTABLE_DETECTION",
        ]


@pytest.mark.parametrize(
    "unprojectable_clock",
    [ClockModelState.initial(1_200), ClockModelState((ClockSegment(900, -300, 1, 1),))],
    ids=["before-anchor", "negative-time"],
)
def test_corrected_time_preserves_pending_confirmation_acceptance_semantics(
    unprojectable_clock,
):
    detection = raw(
        card_confidence=Fraction(4, 5),
        combined_confidence=Fraction(4, 5),
    )
    pending = decision(detection)
    confirm = review(1, 1, 1, 3, True)
    supply_time = correction(
        1,
        2,
        4,
        replacement_card_id=None,
        corrected_match_time_ns=450,
    )
    records = [detection, pending, confirm, supply_time]
    result = project(records, 4, clock=unprojectable_clock)

    event, = result.view.effective_events
    assert (event.card_id, event.effective_match_time_ns) == ("knight", 450)
    assert event.acceptance_source == "USER_CONFIRMED"
    assert event.acceptance_source_action_id == confirm.action_id
    assert event.time_source_action_id == supply_time.action_id
    assert event.activation_runtime_sequence == supply_time.runtime_sequence
    assert [item.code for item in result.diagnostics] == [
        "UNPROJECTABLE_DETECTION",
    ]


@pytest.mark.parametrize("route", ["AUTO_ACCEPTED", "PENDING_REVIEW"])
def test_negative_clock_projection_is_unprojectable_without_blocking_peer(route):
    detection = raw()
    routed = decision(detection, route=route)
    peer = manual(2, 1, 3, match_time=100)
    negative_clock = ClockModelState((ClockSegment(900, -300, 1, 1),))

    result = project([detection, routed, peer], 3, clock=negative_clock)

    assert [event.event_id for event in result.view.effective_events] == [peer.event_id]
    assert result.view.pending_reviews == ()
    assert [item.event_id for item in result.view.recent_statuses] == [peer.event_id]
    assert [(item.code, item.runtime_sequence) for item in result.diagnostics] == [
        ("UNPROJECTABLE_DETECTION", 2),
    ]
    assert result.view.revision == 1


def test_negative_clock_pending_time_correction_recovers_review_and_revert_hides_it():
    detection = raw()
    pending = decision(detection, route="PENDING_REVIEW")
    peer = manual(2, 1, 3, match_time=100)
    corrected = correction(
        1, 2, 4, replacement_card_id=None, corrected_match_time_ns=450,
    )
    undo = revert(2, 3, 5)
    records = [detection, pending, peer, corrected, undo]
    negative_clock = ClockModelState((ClockSegment(900, -300, 1, 1),))

    before = project(records, 3, clock=negative_clock)
    recovered = project(records, 4, clock=negative_clock, previous=before)
    reverted = project(records, 5, clock=negative_clock, previous=recovered)

    assert before.view.pending_reviews == reverted.view.pending_reviews == ()
    candidate, = recovered.view.pending_reviews
    assert (candidate.event_id, candidate.effective_match_time_ns) == (pending.event_id, 450)
    assert [ref.runtime_sequence for ref in candidate.contributing_records] == [1, 2, 4]
    for result in (before, recovered, reverted):
        assert [event.event_id for event in result.view.effective_events] == [peer.event_id]
        assert result.view.revision == 1
        assert result.view.timeline_hash == before.view.timeline_hash
        assert [item.code for item in result.diagnostics] == ["UNPROJECTABLE_DETECTION"]
    assert detection.estimated_play_monotonic_ns == 1_100


def test_cutoff_extension_counts_reprojection_then_each_subsequent_transition():
    detection = raw()
    accepted = decision(detection)
    restore_old_time = correction(
        1,
        1,
        3,
        replacement_card_id=None,
        corrected_match_time_ns=100,
    )
    records = [detection, accepted, restore_old_time]
    before = project(records, 2)
    after = project(
        records,
        3,
        clock=ClockModelState.initial(900),
        previous=before,
    )

    assert after.view.timeline_hash == before.view.timeline_hash
    assert after.view.revision == before.view.revision + 2 == 3


def test_cutoff_extension_ignores_same_value_facts_and_counts_changed_facts():
    detection = raw()
    accepted = decision(detection)
    unchanged = correction(1, 1, 3, replacement_card_id="knight")
    changed = correction(1, 2, 4, replacement_card_id="fireball")
    before = project([detection, accepted], 2)

    same = project([detection, accepted, unchanged], 3, previous=before)
    updated = project(
        [detection, accepted, unchanged, changed],
        4,
        previous=before,
    )

    assert same.view.revision == before.view.revision == 1
    assert same.view.timeline_hash == before.view.timeline_hash
    assert updated.view.revision == before.view.revision + 1 == 2
    assert updated.view.timeline_hash != before.view.timeline_hash


def test_previous_projection_rejects_future_cutoff_and_missing_prior_context():
    detection = raw()
    records = [detection, decision(detection)]
    future = project(records, 5)
    empty_prior = project((), 2)

    with pytest.raises(ValueError, match="cutoff"):
        project(records, 2, previous=future)
    with pytest.raises(ValueError, match="previous_projection"):
        project(records, 2, previous=empty_prior)


@pytest.mark.parametrize(
    "mutation",
    [
        "missing-decision",
        "changed-raw-metadata",
        "changed-card",
        "changed-event",
        "changed-runtime-order",
    ],
)
def test_previous_projection_rejects_any_nonidentical_prior_audit_prefix(mutation):
    detection = raw()
    accepted = decision(detection)
    previous = project([detection, accepted], 2)

    if mutation == "missing-decision":
        current_records = [detection]
    elif mutation == "changed-raw-metadata":
        current_records = [replace(detection, clock_revision=99), accepted]
    elif mutation == "changed-card":
        current_records = [replace(detection, predicted_card_id="fireball"), accepted]
    elif mutation == "changed-event":
        current_records = [
            detection,
            replace(accepted, event_id=EventId(UUID(int=9))),
        ]
    else:
        current_records = [
            replace(detection, runtime_sequence=2),
            replace(accepted, runtime_sequence=1),
        ]

    with pytest.raises(ValueError, match="audit prefix"):
        project(current_records, 2, previous=previous)


def test_previous_projection_accepts_same_prior_prefix_in_any_input_order():
    detection = raw()
    accepted = decision(detection)
    records = [detection, accepted]
    previous = project(records, 2)

    rebuilt = project(list(reversed(records)), 2, previous=previous)

    assert rebuilt.view == previous.view


def test_previous_projection_accepts_identical_prior_prefix_plus_new_suffix():
    detection = raw()
    accepted = decision(detection)
    changed = correction(1, 1, 3, replacement_card_id="fireball")
    previous = project([detection, accepted], 2)

    extended = project([changed, accepted, detection], 3, previous=previous)

    assert extended.view.effective_events[0].card_id == "fireball"
    assert extended.view.revision == previous.view.revision + 1


@pytest.mark.parametrize("bad_cutoff", [True, -1])
def test_previous_projection_rejects_malformed_cutoff(bad_cutoff):
    detection = raw()
    records = [detection, decision(detection)]
    previous = project(records, 2)
    malformed = replace(previous, cutoff_runtime_sequence=bad_cutoff)

    with pytest.raises((TypeError, ValueError), match="previous_projection cutoff"):
        project(records, 2, previous=malformed)
