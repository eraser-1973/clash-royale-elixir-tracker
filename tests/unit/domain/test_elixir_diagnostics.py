"""Reliability diagnostics for exact Elixir Timeline reconstruction."""

from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from uuid import UUID

import pytest

from cr_elixir_tracker.domain.cards import CardCatalog, CardDefinition, CardType
from cr_elixir_tracker.domain.elixir import (
    ConsistencyStatus,
    ElixirCalculationResult,
    ElixirDiagnostic,
    calculate_elixir,
)
from cr_elixir_tracker.domain.ids import EventId
from cr_elixir_tracker.domain.rules import (
    GameRuleSet,
    MatchPhase,
    RegenerationModel,
)
from cr_elixir_tracker.domain.time_values import RationalRate
from cr_elixir_tracker.domain.timeline import (
    EffectivePlayEvent,
    TimelineView,
    canonical_timeline_hash,
)


def event(
    number: int,
    card_id: str,
    match_time_ns: int,
    *,
    activation_sequence: int | None = None,
) -> EffectivePlayEvent:
    return EffectivePlayEvent(
        event_id=EventId(UUID(int=number)),
        card_id=card_id,
        effective_match_time_ns=match_time_ns,
        source="MANUAL",
        detection_id=None,
        decision_id=None,
        event_confidence=None,
        card_confidence=None,
        combined_confidence=None,
        acceptance_source="MANUAL",
        activation_runtime_sequence=activation_sequence or number,
        contributing_records=(),
    )


def timeline(*events: EffectivePlayEvent) -> TimelineView:
    return TimelineView(
        effective_events=events,
        pending_reviews=(),
        recent_statuses=(),
        revision=len(events),
        timeline_hash=canonical_timeline_hash(events),
    )


def rules(
    *,
    initial: int = 2,
    maximum: int = 10,
    rate: RationalRate = RationalRate(0, 1),
    end: int = 100,
) -> GameRuleSet:
    return GameRuleSet(
        rule_config_ref="diagnostics-rules-v1",
        initial_elixir=initial,
        maximum_elixir=maximum,
        phases=(MatchPhase("only", 0, end, rate),),
        maximum_match_time_ns=end,
        regeneration_model=RegenerationModel.CONTINUOUS_RATE,
    )


def cards() -> CardCatalog:
    return CardCatalog((
        CardDefinition("knight", "Knight", 3, CardType.TROOP, True),
        CardDefinition("fireball", "Fireball", 5, CardType.SPELL, True),
    ))


def phase_rules() -> GameRuleSet:
    return GameRuleSet(
        rule_config_ref="diagnostics-two-phase-v1",
        initial_elixir=2,
        maximum_elixir=50,
        phases=(
            MatchPhase("first", 0, 10, RationalRate(1, 1)),
            MatchPhase("second", 10, 30, RationalRate(3, 1)),
        ),
        maximum_match_time_ns=30,
        regeneration_model=RegenerationModel.CONTINUOUS_RATE,
    )


def test_insufficient_elixir_keeps_raw_negative_and_marks_inconsistent() -> None:
    expensive_event = event(1, "fireball", 0)

    result = calculate_elixir(
        timeline(expensive_event),
        rules(),
        cards(),
        expensive_event.effective_match_time_ns,
    )

    assert result.raw_estimated_elixir == Fraction(-3, 1)
    assert result.physical_display_elixir == Fraction(0, 1)
    assert result.consistency_status is ConsistencyStatus.INCONSISTENT
    assert result.is_complete is True
    assert result.diagnostics == (
        ElixirDiagnostic(
            code="INSUFFICIENT_ELIXIR_BEFORE_EVENT",
            event_id=expensive_event.event_id,
            card_id="fireball",
            effective_match_time_ns=0,
            available_elixir=Fraction(2),
            cost_elixir=Fraction(5),
        ),
    )


def test_multiple_insufficient_events_each_retain_exact_pre_event_context() -> None:
    first = event(1, "knight", 0)
    second = event(2, "fireball", 1)

    result = calculate_elixir(
        timeline(first, second),
        rules(rate=RationalRate(1, 1)),
        cards(),
        1,
    )

    assert result.raw_estimated_elixir == Fraction(-5)
    assert result.consistency_status is ConsistencyStatus.INCONSISTENT
    assert [item.event_id for item in result.diagnostics] == [
        first.event_id,
        second.event_id,
    ]
    assert [item.available_elixir for item in result.diagnostics] == [
        Fraction(2),
        Fraction(0),
    ]
    assert [item.cost_elixir for item in result.diagnostics] == [
        Fraction(3),
        Fraction(5),
    ]


def test_negative_raw_balance_recovers_exactly_without_early_display_clamp() -> None:
    result = calculate_elixir(
        timeline(event(1, "fireball", 0)),
        rules(rate=RationalRate(1, 2)),
        cards(),
        5,
    )

    assert result.raw_estimated_elixir == Fraction(-1, 2)
    assert result.physical_display_elixir == Fraction(0)
    assert result.consistency_status is ConsistencyStatus.INCONSISTENT


def test_insufficient_status_survives_later_recovery_and_cap() -> None:
    result = calculate_elixir(
        timeline(event(1, "fireball", 0)),
        rules(rate=RationalRate(2, 1)),
        cards(),
        10,
    )

    assert result.raw_estimated_elixir == Fraction(10)
    assert result.physical_display_elixir == Fraction(10)
    assert result.consistency_status is ConsistencyStatus.INCONSISTENT
    assert len(result.diagnostics) == 1


def test_diagnostics_are_emitted_even_when_trace_is_disabled() -> None:
    result = calculate_elixir(
        timeline(event(1, "fireball", 0)),
        rules(),
        cards(),
        0,
        trace=False,
    )

    assert result.trace == ()
    assert len(result.diagnostics) == 1


def test_consistency_status_has_exact_public_members() -> None:
    assert tuple(ConsistencyStatus) == (
        ConsistencyStatus.CONSISTENT,
        ConsistencyStatus.INCONSISTENT,
        ConsistencyStatus.INCOMPLETE,
    )


def test_diagnostics_are_frozen_slotted_and_snapshotted_without_aliases() -> None:
    result = calculate_elixir(
        timeline(event(1, "fireball", 0)),
        rules(),
        cards(),
        0,
    )

    assert type(result.diagnostics) is tuple
    assert not hasattr(result.diagnostics[0], "__dict__")
    with pytest.raises(FrozenInstanceError):
        result.diagnostics[0].code = "changed"

    mutable_diagnostics = list(result.diagnostics)
    copied = replace(result, diagnostics=mutable_diagnostics)
    mutable_diagnostics.clear()

    assert isinstance(copied, ElixirCalculationResult)
    assert type(copied.diagnostics) is tuple
    assert len(copied.diagnostics) == 1


def test_unknown_card_at_time_zero_returns_incomplete_without_fake_spend() -> None:
    unknown = event(1, "missing-card", 0)

    result = calculate_elixir(
        timeline(unknown),
        rules(),
        cards(),
        0,
        trace=True,
    )

    assert result.raw_estimated_elixir == Fraction(2)
    assert result.physical_display_elixir == Fraction(2)
    assert result.consistency_status is ConsistencyStatus.INCOMPLETE
    assert result.is_complete is False
    assert result.trace == ()
    assert result.diagnostics == (
        ElixirDiagnostic(
            code="UNKNOWN_CARD_ID",
            event_id=unknown.event_id,
            card_id="missing-card",
            effective_match_time_ns=0,
            available_elixir=Fraction(2),
            cost_elixir=None,
        ),
    )


def test_unknown_after_recovery_stops_at_event_but_reports_query_phase() -> None:
    configured_rules = phase_rules()
    unknown = event(1, "missing-card", 5)

    result = calculate_elixir(
        timeline(unknown),
        configured_rules,
        cards(),
        15,
        trace=True,
    )

    assert result.raw_estimated_elixir == Fraction(7)
    assert result.physical_display_elixir == Fraction(7)
    assert result.current_phase is configured_rules.phases[1]
    assert result.current_rate is configured_rules.phases[1].rate
    assert result.consistency_status is ConsistencyStatus.INCOMPLETE
    assert [
        (item.start_match_time_ns, item.end_match_time_ns)
        for item in result.trace
    ] == [(0, 5)]
    assert all(item.event_id is None for item in result.trace)
    assert result.diagnostics[0].effective_match_time_ns == 5
    assert result.diagnostics[0].available_elixir == Fraction(7)


def test_insufficient_then_unknown_retains_both_with_incomplete_precedence() -> None:
    first = event(1, "fireball", 0)
    unknown = event(2, "missing-card", 2)
    later = event(3, "knight", 3)

    result = calculate_elixir(
        timeline(first, unknown, later),
        rules(rate=RationalRate(1, 1)),
        cards(),
        4,
        trace=True,
    )

    assert result.raw_estimated_elixir == Fraction(-1)
    assert result.physical_display_elixir == Fraction(0)
    assert result.consistency_status is ConsistencyStatus.INCOMPLETE
    assert result.is_complete is False
    assert [item.code for item in result.diagnostics] == [
        "INSUFFICIENT_ELIXIR_BEFORE_EVENT",
        "UNKNOWN_CARD_ID",
    ]
    assert [item.available_elixir for item in result.diagnostics] == [
        Fraction(2),
        Fraction(-1),
    ]
    assert [item.event_id for item in result.trace if item.event_id is not None] == [
        first.event_id,
    ]
    assert result.trace[-1].end_match_time_ns == 2


def test_unknown_card_after_query_is_ignored_entirely() -> None:
    future_unknown = event(1, "missing-card", 6)

    result = calculate_elixir(
        timeline(future_unknown),
        rules(rate=RationalRate(1, 1)),
        cards(),
        5,
    )

    assert result.raw_estimated_elixir == Fraction(7)
    assert result.consistency_status is ConsistencyStatus.CONSISTENT
    assert result.is_complete is True
    assert result.diagnostics == ()


def test_known_same_time_event_before_unknown_is_retained() -> None:
    known = event(1, "knight", 0, activation_sequence=1)
    unknown = event(2, "missing-card", 0, activation_sequence=2)

    result = calculate_elixir(
        timeline(known, unknown),
        rules(initial=5),
        cards(),
        0,
        trace=True,
    )

    assert result.raw_estimated_elixir == Fraction(2)
    assert result.consistency_status is ConsistencyStatus.INCOMPLETE
    assert [item.event_id for item in result.trace] == [known.event_id]
    assert [item.code for item in result.diagnostics] == ["UNKNOWN_CARD_ID"]


def test_unknown_same_time_event_before_known_stops_before_known() -> None:
    unknown = event(1, "missing-card", 0, activation_sequence=1)
    known = event(2, "knight", 0, activation_sequence=2)

    result = calculate_elixir(
        timeline(unknown, known),
        rules(initial=5),
        cards(),
        0,
        trace=True,
    )

    assert result.raw_estimated_elixir == Fraction(5)
    assert result.consistency_status is ConsistencyStatus.INCOMPLETE
    assert result.trace == ()
    assert [item.event_id for item in result.diagnostics] == [unknown.event_id]


def test_unknown_partial_result_is_repeatable_and_does_not_mutate_timeline() -> None:
    source = timeline(
        event(1, "knight", 0, activation_sequence=1),
        event(2, "missing-card", 2, activation_sequence=2),
        event(3, "fireball", 3, activation_sequence=3),
    )
    original_events = source.effective_events
    original_hash = source.timeline_hash

    first = calculate_elixir(source, rules(initial=5), cards(), 5, trace=True)
    second = calculate_elixir(source, rules(initial=5), cards(), 5, trace=True)

    assert first == second
    assert first.raw_estimated_elixir == Fraction(2)
    assert [item.event_id for item in first.trace if item.event_id is not None] == [
        source.effective_events[0].event_id,
    ]
    assert [item.code for item in first.diagnostics] == ["UNKNOWN_CARD_ID"]
    assert source.effective_events is original_events
    assert source.timeline_hash == original_hash
    assert [item.card_id for item in source.effective_events] == [
        "knight",
        "missing-card",
        "fireball",
    ]


def test_result_rejects_status_and_completeness_mismatches() -> None:
    complete = calculate_elixir(timeline(), rules(), cards(), 0)
    incomplete = calculate_elixir(
        timeline(event(1, "missing-card", 0)),
        rules(),
        cards(),
        0,
    )

    with pytest.raises(ValueError, match="is_complete.*consistency_status"):
        replace(complete, consistency_status=ConsistencyStatus.INCOMPLETE)
    with pytest.raises(ValueError, match="is_complete.*consistency_status"):
        replace(complete, is_complete=False)
    with pytest.raises(ValueError, match="is_complete.*consistency_status"):
        replace(incomplete, consistency_status=ConsistencyStatus.INCONSISTENT)
