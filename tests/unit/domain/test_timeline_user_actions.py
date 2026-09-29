"""Behavioral contracts for folding user actions into the Timeline view."""

from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from itertools import permutations
from uuid import UUID

import pytest

from cr_elixir_tracker.domain.cards import CardCatalog, CardDefinition, CardType
from cr_elixir_tracker.domain.clock import ClockModelState
from cr_elixir_tracker.domain.confidence import (
    ConfidencePolicy,
    DecisionContext,
    decide_detection,
)
from cr_elixir_tracker.domain.elixir import ConsistencyStatus, calculate_elixir
from cr_elixir_tracker.domain.ids import (
    ActionId,
    DecisionId,
    DetectionId,
    EventId,
    SessionId,
)
from cr_elixir_tracker.domain.rules import GameRuleSet, MatchPhase, RegenerationModel
from cr_elixir_tracker.domain.time_values import RationalRate
from cr_elixir_tracker.domain.timeline import EffectivePlayEvent, project_timeline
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
        predicted_card_id="archers",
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
            1_300,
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
        occurred_monotonic_ns=1_300 + sequence,
        replacement_card_id="knight",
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
        1_300 + sequence,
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
        1_300 + sequence,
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
        1_300 + sequence,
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
        1_300 + sequence,
        "user-v1",
        f"command-{number}",
    )


def revert(target_number, number, sequence, **changes):
    values = dict(
        session_id=SESSION,
        generation=1,
        runtime_sequence=sequence,
        action_id=action_id(number),
        target_action_id=action_id(target_number),
        occurred_monotonic_ns=1_300 + sequence,
        action_config_ref="user-v1",
        source_command_id=f"command-{number}",
    )
    values.update(changes)
    return UserActionRevertedFact(**values)


def project(records, cutoff=100, clock=CLOCK):
    return project_timeline(records, cutoff, clock_model=clock)


def pending_base(number=1, raw_sequence=1, decision_sequence=2):
    detection = raw(
        number,
        raw_sequence,
        card_confidence=Fraction(4, 5),
        combined_confidence=Fraction(4, 5),
    )
    return detection, decision(detection, number, decision_sequence)


def test_reverting_latest_correction_restores_prior_card_and_field_provenance():
    detection = raw()
    accepted = decision(detection)
    first = correction(1, 1, 3)
    latest = correction(1, 2, 4, replacement_card_id="fireball")
    undo = revert(2, 3, 5)

    result = project([undo, latest, accepted, first, detection])
    event, = result.view.effective_events

    assert event.card_id == "knight"
    assert event.card_source_action_id == first.action_id
    assert event.time_source_action_id is None
    assert [ref.runtime_sequence for ref in event.contributing_records] == [1, 2, 3, 4, 5]


def test_latest_active_corrections_win_independently_for_card_and_time():
    detection = raw()
    accepted = decision(detection)
    card_one = correction(1, 1, 3, replacement_card_id="knight")
    time_one = correction(
        1, 2, 4, replacement_card_id=None, corrected_match_time_ns=400,
    )
    card_two = correction(1, 3, 5, replacement_card_id="fireball")
    time_two = correction(
        1, 4, 6, replacement_card_id=None, corrected_match_time_ns=500,
    )
    result = project([
        detection, accepted, card_one, time_one, card_two, time_two,
    ])
    event, = result.view.effective_events

    assert (event.card_id, event.effective_match_time_ns) == ("fireball", 500)
    assert event.card_source_action_id == card_two.action_id
    assert event.time_source_action_id == time_two.action_id
    assert (event.detection_id, event.decision_id) == (
        detection.detection_id,
        accepted.decision_id,
    )
    assert (event.event_confidence, event.card_confidence, event.combined_confidence) == (
        detection.event_confidence,
        detection.card_confidence,
        detection.combined_confidence,
    )


def test_corrected_time_locks_clock_reprojection_until_its_action_is_reverted():
    detection = raw()
    accepted = decision(detection)
    corrected = correction(
        1, 1, 3, replacement_card_id=None, corrected_match_time_ns=450,
    )
    records = [detection, accepted, corrected]

    assert project(records).view.effective_events[0].effective_match_time_ns == 450
    assert project(records, clock=ClockModelState.initial(900)).view.effective_events[
        0
    ].effective_match_time_ns == 450

    undone = [*records, revert(1, 2, 4)]
    assert project(undone, clock=ClockModelState.initial(900)).view.effective_events[
        0
    ].effective_match_time_ns == 200


def test_confirmation_activates_pending_and_revert_returns_it_to_pending():
    detection, pending = pending_base()
    confirm = review(1, 1, 1, 3, True)
    confirmed = project([detection, pending, confirm])
    event, = confirmed.view.effective_events

    assert confirmed.view.pending_reviews == ()
    assert event.acceptance_source == "USER_CONFIRMED"
    assert event.acceptance_source_action_id == confirm.action_id
    assert event.activation_runtime_sequence == 3

    undone = project([detection, pending, confirm, revert(1, 2, 4)])
    assert undone.view.effective_events == ()
    candidate, = undone.view.pending_reviews
    assert candidate.event_id == pending.event_id
    assert undone.view.recent_statuses[0].status == "PENDING_REVIEW"


def test_repeated_confirmation_preserves_activation_order_hash_and_revision():
    detection, pending = pending_base()
    confirm = review(1, 1, 1, 3, True)
    peer = manual(2, 2, 4, match_time=100)
    repeated = review(1, 1, 3, 5, True)
    records = [detection, pending, confirm, peer, repeated]
    before = project(records, 4)
    after = project(records, 5)
    extended = project_timeline(
        records, 5, clock_model=CLOCK, previous_projection=before,
    )

    for result in (before, after, extended):
        assert [event.event_id for event in result.view.effective_events] == [
            pending.event_id, peer.event_id,
        ]
        assert [
            event.activation_runtime_sequence for event in result.view.effective_events
        ] == [3, 4]
        assert result.view.revision == 2
        assert result.view.timeline_hash == before.view.timeline_hash
    event = after.view.effective_events[0]
    assert event.acceptance_source_action_id == repeated.action_id
    assert [ref.runtime_sequence for ref in event.contributing_records] == [1, 2, 3, 5]
    assert after.view.recent_statuses[0].runtime_sequence == 5


@pytest.mark.parametrize(
    ("target", "expected_order", "activation", "acceptance", "revision"),
    [(1, [2, 1], 5, 3, 3), (3, [1, 2], 3, 1, 2)],
)
def test_reverting_either_confirmation_recomputes_surviving_activation(
    target, expected_order, activation, acceptance, revision,
):
    detection, pending = pending_base()
    records = [
        detection, pending, review(1, 1, 1, 3, True),
        manual(2, 2, 4, match_time=100), review(1, 1, 3, 5, True),
        revert(target, 4, 6),
    ]

    result = project(records, 6)

    assert [event.event_id for event in result.view.effective_events] == [
        EventId(UUID(int=number)) for number in expected_order
    ]
    event = next(
        event for event in result.view.effective_events
        if event.event_id == pending.event_id
    )
    assert event.activation_runtime_sequence == activation
    assert event.acceptance_source_action_id == action_id(acceptance)
    assert result.view.revision == revision


@pytest.mark.parametrize("completion", ["card", "time", "restore"])
def test_repeated_confirmation_preserves_activation_after_semantics_complete(
    completion,
):
    detection, pending = pending_base()
    clock = CLOCK
    if completion == "card":
        detection = replace(detection, predicted_card_id=None)
    elif completion == "time":
        clock = ClockModelState.initial(1_200)
    records = [detection, pending, review(1, 1, 1, 3, True)]
    if completion == "restore":
        records += [withdraw(1, 2, 4), restore(1, 3, 5)]
        activation = 5
    else:
        records += [correction(
            1, 2, 4,
            replacement_card_id="knight" if completion == "card" else None,
            corrected_match_time_ns=100 if completion == "time" else None,
        )]
        activation = 4
    peer = manual(2, 10, activation + 1, match_time=100)
    repeated = review(1, 1, 11, activation + 2, True)
    before = project([*records, peer], clock=clock)
    after = project([*records, peer, repeated], clock=clock)

    assert [event.event_id for event in after.view.effective_events] == [
        pending.event_id, peer.event_id,
    ]
    event = after.view.effective_events[0]
    assert event.activation_runtime_sequence == activation
    assert event.acceptance_source_action_id == repeated.action_id
    assert after.view.timeline_hash == before.view.timeline_hash
    assert after.view.revision == before.view.revision


@pytest.mark.parametrize("initial_confirm", [False, True])
def test_confirmation_run_restarts_after_rejection(initial_confirm):
    detection, pending = pending_base()
    records = [detection, pending]
    if initial_confirm:
        records.append(review(1, 1, 1, 3, True))
    records += [review(1, 1, 2, 4, False), review(1, 1, 3, 5, True)]
    peer = manual(2, 4, 6, match_time=100)
    repeated = review(1, 1, 5, 7, True)
    before = project([*records, peer])
    after = project([*records, peer, repeated])

    assert [event.event_id for event in after.view.effective_events] == [
        pending.event_id, peer.event_id,
    ]
    assert after.view.effective_events[0].activation_runtime_sequence == 5
    assert after.view.effective_events[0].acceptance_source_action_id == repeated.action_id
    assert after.view.revision == before.view.revision == (4 if initial_confirm else 2)
    assert after.view.timeline_hash == before.view.timeline_hash


def test_repeated_confirmation_preserves_elixir_unknown_cost_stop():
    detection, pending = pending_base()
    detection = replace(detection, predicted_card_id="missing-card")
    records = [
        detection, pending, review(1, 1, 1, 3, True),
        manual(2, 2, 4, card_id="knight", match_time=100),
        review(1, 1, 3, 5, True),
    ]
    rules = GameRuleSet(
        rule_config_ref="review-rules-v1",
        initial_elixir=5,
        maximum_elixir=10,
        phases=(MatchPhase("only", 0, 200, RationalRate(0, 1)),),
        maximum_match_time_ns=200,
        regeneration_model=RegenerationModel.CONTINUOUS_RATE,
    )
    cards = CardCatalog((
        CardDefinition("knight", "Knight", 3, CardType.TROOP, True),
    ))

    for cutoff in (4, 5):
        result = calculate_elixir(
            project(records, cutoff).view, rules, cards, 100, trace=True,
        )

        assert result.raw_estimated_elixir == Fraction(5)
        assert result.physical_display_elixir == Fraction(5)
        assert result.consistency_status is ConsistencyStatus.INCOMPLETE
        assert result.is_complete is False
        assert [
            (item.start_match_time_ns, item.end_match_time_ns, item.event_id)
            for item in result.trace
        ] == [(0, 100, None)]
        assert [
            (item.code, item.event_id, item.available_elixir)
            for item in result.diagnostics
        ] == [("UNKNOWN_CARD_ID", pending.event_id, Fraction(5))]


def test_rejection_never_activates_and_revert_restores_pending_eligibility():
    detection, pending = pending_base()
    reject = review(1, 1, 1, 3, False)
    rejected = project([detection, pending, reject])

    assert rejected.view.effective_events == ()
    assert rejected.view.pending_reviews == ()
    assert rejected.view.recent_statuses[0].status == "USER_REJECTED"

    undone = project([detection, pending, reject, revert(1, 2, 4)])
    assert undone.view.effective_events == ()
    assert [item.event_id for item in undone.view.pending_reviews] == [pending.event_id]


def test_card_correction_first_activates_confirmed_unknown_event_in_correction_order():
    unknown = raw(predicted_card_id=None)
    pending = decision(unknown)
    confirm = review(1, 1, 1, 3, True)
    other = manual(2, 2, 4, card_id="fireball", match_time=100)
    supply_card = correction(1, 3, 5, replacement_card_id="knight")

    result = project([unknown, pending, confirm, other, supply_card])
    corrected_event = next(
        event for event in result.view.effective_events
        if event.event_id == pending.event_id
    )

    assert corrected_event.activation_runtime_sequence == supply_card.runtime_sequence
    assert corrected_event.acceptance_source_action_id == confirm.action_id
    assert corrected_event.card_source_action_id == supply_card.action_id


def test_newly_completed_unknown_event_sorts_after_same_time_manual_event():
    unknown = raw(predicted_card_id=None)
    pending = decision(unknown)
    confirm = review(1, 1, 1, 3, True)
    other = manual(2, 2, 4, card_id="fireball", match_time=100)
    supply_card = correction(1, 3, 5, replacement_card_id="knight")

    result = project([unknown, pending, confirm, other, supply_card])

    assert [event.event_id for event in result.view.effective_events] == [
        other.event_id,
        pending.event_id,
    ]


def test_reverting_activation_correction_returns_pending_and_redo_reactivates_later():
    unknown = raw(predicted_card_id=None)
    pending = decision(unknown)
    confirm = review(1, 1, 1, 3, True)
    other = manual(2, 2, 4, card_id="fireball", match_time=100)
    supply_card = correction(1, 3, 5, replacement_card_id="knight")
    undo_card = revert(3, 4, 6)

    undone = project([
        unknown, pending, confirm, other, supply_card, undo_card,
    ])
    assert [event.event_id for event in undone.view.effective_events] == [other.event_id]
    candidate, = undone.view.pending_reviews
    assert (candidate.event_id, candidate.card_id) == (pending.event_id, None)

    redo_card = correction(1, 5, 7, replacement_card_id="knight")
    redone = project([
        unknown, pending, confirm, other, supply_card, undo_card, redo_card,
    ])
    other_event, corrected_event = redone.view.effective_events
    assert [other_event.event_id, corrected_event.event_id] == [
        other.event_id,
        pending.event_id,
    ]
    assert corrected_event.activation_runtime_sequence == redo_card.runtime_sequence
    assert corrected_event.acceptance_source_action_id == confirm.action_id
    assert corrected_event.card_source_action_id == redo_card.action_id


def test_confirmation_rejection_then_revert_exposes_confirmation_provenance():
    detection, pending = pending_base()
    confirm = review(1, 1, 1, 3, True)
    reject = review(1, 1, 2, 4, False)
    undo_reject = revert(2, 3, 5)

    before_undo = project([detection, pending, confirm, reject])
    assert before_undo.view.effective_events == ()
    assert before_undo.view.pending_reviews == ()
    assert before_undo.view.recent_statuses[0].status == "USER_REJECTED"

    result = project([detection, pending, confirm, reject, undo_reject])
    event, = result.view.effective_events

    assert result.view.pending_reviews == ()
    assert result.view.recent_statuses[0].status == "USER_CONFIRMED"
    assert event.acceptance_source == "USER_CONFIRMED"
    assert event.acceptance_source_action_id == confirm.action_id
    assert event.activation_runtime_sequence == confirm.runtime_sequence
    assert [ref.record_id for ref in event.contributing_records[-3:]] == [
        confirm.action_id,
        reject.action_id,
        undo_reject.action_id,
    ]


def test_rejection_confirmation_then_revert_exposes_rejection_status_history():
    detection, pending = pending_base()
    reject = review(1, 1, 1, 3, False)
    confirm = review(1, 1, 2, 4, True)
    undo_confirm = revert(2, 3, 5)

    before_undo = project([detection, pending, reject, confirm])
    active_confirmation, = before_undo.view.effective_events
    assert before_undo.view.pending_reviews == ()
    assert before_undo.view.recent_statuses[0].status == "USER_CONFIRMED"
    assert active_confirmation.acceptance_source_action_id == confirm.action_id
    assert active_confirmation.activation_runtime_sequence == confirm.runtime_sequence

    result = project([detection, pending, reject, confirm, undo_confirm])

    assert result.view.effective_events == ()
    assert result.view.pending_reviews == ()
    status, = result.view.recent_statuses
    assert status.status == "USER_REJECTED"
    assert status.runtime_sequence == undo_confirm.runtime_sequence
    assert [ref.record_id for ref in status.contributing_records[-3:]] == [
        reject.action_id,
        confirm.action_id,
        undo_confirm.action_id,
    ]


def test_manual_add_uses_effective_event_with_action_lineage_and_no_detection_ids():
    added = manual(1, 1, 1)
    result = project([added])
    event, = result.view.effective_events

    assert isinstance(event, EffectivePlayEvent)
    assert (event.source, event.card_id, event.effective_match_time_ns) == (
        "MANUAL", "fireball", 250,
    )
    assert event.detection_id is None
    assert event.decision_id is None
    assert event.event_confidence is None
    assert event.card_confidence is None
    assert event.combined_confidence is None
    assert event.card_source_action_id == added.action_id
    assert event.time_source_action_id == added.action_id
    assert event.acceptance_source_action_id == added.action_id
    assert [(ref.record_type, ref.record_id) for ref in event.contributing_records] == [
        ("ManualEventAddedFact", added.action_id),
    ]


def test_reverting_manual_add_suppresses_its_event_eligibility():
    added = manual(1, 1, 1)
    result = project([added, revert(1, 2, 2)])

    assert result.view.effective_events == ()
    assert result.view.pending_reviews == ()
    assert result.view.recent_statuses[0].status == "REVERTED"


@pytest.mark.parametrize("origin", ["auto", "manual", "confirmed"])
def test_withdraw_then_restore_recovers_underlying_effective_origin(origin):
    if origin == "auto":
        detection = raw()
        records = [detection, decision(detection)]
        next_sequence = 3
    elif origin == "manual":
        records = [manual(1, 1, 1)]
        next_sequence = 2
    else:
        detection, pending = pending_base()
        records = [detection, pending, review(1, 1, 1, 3, True)]
        next_sequence = 4

    removed = withdraw(1, 10, next_sequence)
    restored = restore(1, 11, next_sequence + 1)
    withdrawn = project([*records, removed])
    recovered = project([*records, removed, restored])

    assert withdrawn.view.effective_events == ()
    assert withdrawn.view.recent_statuses[0].status == "WITHDRAWN"
    event, = recovered.view.effective_events
    assert event.event_id == EventId(UUID(int=1))
    assert event.activation_runtime_sequence == restored.runtime_sequence
    assert [ref.runtime_sequence for ref in event.contributing_records][-2:] == [
        removed.runtime_sequence,
        restored.runtime_sequence,
    ]


def test_restore_of_pending_event_restores_pending_not_effective_membership():
    detection, pending = pending_base()
    removed = withdraw(1, 1, 3)
    restored = restore(1, 2, 4)

    withdrawn = project([detection, pending, removed])
    assert withdrawn.view.effective_events == ()
    assert withdrawn.view.pending_reviews == ()

    recovered = project([detection, pending, removed, restored])
    assert recovered.view.effective_events == ()
    candidate, = recovered.view.pending_reviews
    assert candidate.event_id == pending.event_id


def test_restore_recovers_latest_non_reverted_corrections_not_original_values():
    detection = raw()
    accepted = decision(detection)
    corrected_card = correction(1, 1, 3, replacement_card_id="knight")
    corrected_time = correction(
        1, 2, 4, replacement_card_id=None, corrected_match_time_ns=450,
    )
    removed = withdraw(1, 3, 5)
    restored = restore(1, 4, 6)
    result = project([
        detection, accepted, corrected_card, corrected_time, removed, restored,
    ])
    event, = result.view.effective_events

    assert (event.card_id, event.effective_match_time_ns) == ("knight", 450)
    assert event.card_source_action_id == corrected_card.action_id
    assert event.time_source_action_id == corrected_time.action_id


def test_reverting_withdrawal_or_restore_recovers_the_prior_membership_state():
    detection = raw()
    accepted = decision(detection)
    removed = withdraw(1, 1, 3)
    restored = restore(1, 2, 4)

    undo_withdrawal = project([
        detection, accepted, removed, restored, revert(1, 3, 5),
    ])
    restored_base, = undo_withdrawal.view.effective_events
    assert restored_base.event_id == accepted.event_id
    assert restored_base.activation_runtime_sequence == accepted.runtime_sequence

    undo_restoration = project([
        detection, accepted, removed, restored, revert(2, 3, 5),
    ])
    assert undo_restoration.view.effective_events == ()
    assert undo_restoration.view.recent_statuses[0].status == "WITHDRAWN"


def test_invalid_action_reserves_its_id_so_later_reuse_is_diagnostic_only():
    invalid = correction(9, 1, 1)
    added = manual(9, 2, 2)
    reused = withdraw(9, 1, 3)
    result = project([invalid, added, reused])

    assert len(result.view.effective_events) == 1
    assert [item.code for item in result.diagnostics] == [
        "MISSING_PRIOR_EVENT",
        "DUPLICATE_ACTION_ID",
    ]


def test_forward_action_references_are_not_repaired_by_later_events():
    early = correction(1, 1, 1)
    detection = raw(sequence=2)
    accepted = decision(detection, sequence=3)
    result = project([early, detection, accepted])

    event, = result.view.effective_events
    assert event.card_id == "archers"
    assert event.card_source_action_id is None
    assert [item.code for item in result.diagnostics] == ["MISSING_PRIOR_EVENT"]


def test_review_action_requires_matching_existing_event_and_decision_ids():
    detection, pending = pending_base()
    wrong_event = review(2, 1, 1, 3, True)
    missing_decision = review(1, 9, 2, 4, True)
    result = project([detection, pending, wrong_event, missing_decision])

    assert result.view.effective_events == ()
    assert len(result.view.pending_reviews) == 1
    assert [item.code for item in result.diagnostics] == [
        "ACTION_EVENT_DECISION_MISMATCH",
        "MISSING_PRIOR_DECISION",
    ]


def test_revert_requires_existing_non_revert_action_and_never_looks_forward():
    future_correction = correction(1, 1, 5)
    missing = revert(1, 2, 1)
    added = manual(1, 3, 2)
    first_revert = revert(3, 4, 3)
    revert_of_revert = revert(4, 5, 4)
    result = project([
        future_correction, revert_of_revert, first_revert, added, missing,
    ])

    assert result.view.effective_events == ()
    assert [item.code for item in result.diagnostics] == [
        "MISSING_PRIOR_ACTION",
        "REVERT_TARGET_IS_REVERT",
    ]


@pytest.mark.parametrize(
    "action",
    [
        correction(99, 1, 1),
        withdraw(99, 1, 1),
        restore(99, 1, 1),
    ],
)
def test_missing_event_actions_are_diagnostic_only(action):
    result = project([action])
    assert result.view.effective_events == ()
    assert result.view.pending_reviews == ()
    assert [item.code for item in result.diagnostics] == ["MISSING_PRIOR_EVENT"]


def test_manual_event_id_cannot_rebind_a_reserved_automatic_event_id():
    detection = raw()
    accepted = decision(detection)
    duplicate = manual(1, 1, 3)
    result = project([detection, accepted, duplicate])

    assert [event.source for event in result.view.effective_events] == [
        "AUTO_DETECTION",
    ]
    assert [item.code for item in result.diagnostics] == ["DUPLICATE_EVENT_ID"]


def test_correcting_to_same_time_reorders_by_original_activation_sequence():
    first = raw(1, 1, estimated_play_monotonic_ns=1_200, emitted_monotonic_ns=1_250)
    second = raw(2, 2, estimated_play_monotonic_ns=1_100)
    first_decision = decision(first, 1, 3)
    second_decision = decision(second, 2, 4)
    same_time = correction(
        1, 1, 5, replacement_card_id=None, corrected_match_time_ns=100,
    )
    result = project([first, second, first_decision, second_decision, same_time])

    assert [event.event_id for event in result.view.effective_events] == [
        first_decision.event_id,
        second_decision.event_id,
    ]
    assert [event.activation_runtime_sequence for event in result.view.effective_events] == [
        first_decision.runtime_sequence,
        second_decision.runtime_sequence,
    ]


def test_user_action_projection_is_deterministic_for_input_permutations():
    detection = raw()
    accepted = decision(detection)
    corrected = correction(1, 1, 3)
    removed = withdraw(1, 2, 4)
    restored = restore(1, 3, 5)
    records = [detection, accepted, corrected, removed, restored]
    expected = project(records)

    for reordered in permutations(records):
        assert project(reordered) == expected


def test_user_action_fold_does_not_mutate_facts_or_expose_mutable_outputs():
    detection = raw()
    accepted = decision(detection)
    corrected = correction(1, 1, 3)
    records = [detection, accepted, corrected]
    snapshot = list(records)
    result = project(records)
    event = result.view.effective_events[0]

    assert records == snapshot
    assert type(result.view.effective_events) is tuple
    assert type(event.contributing_records) is tuple
    for value, field, replacement in (
        (event, "card_id", "changed"),
        (result.view, "effective_events", ()),
        (result.diagnostics, "append", None),
    ):
        if isinstance(value, tuple):
            assert not hasattr(value, field)
        else:
            with pytest.raises(FrozenInstanceError):
                setattr(value, field, replacement)


def test_user_action_from_other_context_rejects_the_whole_projection():
    detection = raw()
    accepted = decision(detection)
    foreign = replace(correction(1, 1, 3), generation=2)
    with pytest.raises(ValueError, match="session|generation"):
        project([detection, accepted, foreign])
