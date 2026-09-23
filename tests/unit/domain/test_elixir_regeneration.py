"""Exact phase-aware elixir regeneration over the canonical Timeline view."""

from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from uuid import UUID

import pytest

from cr_elixir_tracker.domain.cards import CardCatalog, CardDefinition, CardType
from cr_elixir_tracker.domain.elixir import (
    CalculationTraceEntry,
    ConsistencyStatus,
    ElixirCalculationResult,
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


@pytest.fixture
def empty_timeline() -> TimelineView:
    return TimelineView((), (), (), 0, canonical_timeline_hash(()))


@pytest.fixture
def two_phase_rules() -> GameRuleSet:
    return GameRuleSet(
        rule_config_ref="rules-v1",
        initial_elixir=2,
        maximum_elixir=10,
        phases=(
            MatchPhase("single", 0, 10_000, RationalRate(1, 5_000)),
            MatchPhase("double", 10_000, 20_000, RationalRate(4, 5_000)),
        ),
        maximum_match_time_ns=20_000,
        regeneration_model=RegenerationModel.CONTINUOUS_RATE,
    )


@pytest.fixture
def cards() -> CardCatalog:
    return CardCatalog((
        CardDefinition("knight", "Knight", 3, CardType.TROOP, True),
        CardDefinition("fireball", "Fireball", 4, CardType.SPELL, True),
    ))


def test_regeneration_integrates_across_phase_boundary(
    empty_timeline: TimelineView,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    result = calculate_elixir(
        empty_timeline,
        two_phase_rules,
        cards,
        query_match_time_ns=15_000,
    )

    assert result.raw_estimated_elixir == Fraction(8, 1)
    assert result.physical_display_elixir == Fraction(8, 1)
    assert result.current_phase is two_phase_rules.phases[1]
    assert result.current_rate is two_phase_rules.phases[1].rate
    assert result.consistency_status is ConsistencyStatus.CONSISTENT
    assert result.is_complete is True
    assert result.trace == ()


def test_trace_records_each_phase_piece_with_exact_immutable_values(
    empty_timeline: TimelineView,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    result = calculate_elixir(
        empty_timeline,
        two_phase_rules,
        cards,
        query_match_time_ns=15_000,
        trace=True,
    )

    assert type(result.trace) is tuple
    assert result.trace == (
        CalculationTraceEntry(
            start_match_time_ns=0,
            end_match_time_ns=10_000,
            phase=two_phase_rules.phases[0],
            rate=two_phase_rules.phases[0].rate,
            balance_before=Fraction(2),
            recovered_elixir=Fraction(2),
            event_id=None,
            card_id=None,
            spent_elixir=Fraction(0),
            balance_after=Fraction(4),
        ),
        CalculationTraceEntry(
            start_match_time_ns=10_000,
            end_match_time_ns=15_000,
            phase=two_phase_rules.phases[1],
            rate=two_phase_rules.phases[1].rate,
            balance_before=Fraction(4),
            recovered_elixir=Fraction(4),
            event_id=None,
            card_id=None,
            spent_elixir=Fraction(0),
            balance_after=Fraction(8),
        ),
    )
    assert all(not hasattr(entry, "__dict__") for entry in result.trace)
    with pytest.raises(FrozenInstanceError):
        result.trace[0].balance_after = Fraction(99)


def test_unknown_card_in_query_window_returns_incomplete_result(
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    unknown = event(1, "missing-card", 100)

    result = calculate_elixir(
        timeline(unknown),
        two_phase_rules,
        cards,
        query_match_time_ns=100,
    )

    assert result.consistency_status is ConsistencyStatus.INCOMPLETE
    assert result.is_complete is False
    assert result.diagnostics[0].code == "UNKNOWN_CARD_ID"
    assert result.trace == ()


def one_phase_rules(
    *,
    initial: int = 5,
    maximum: int = 10,
    rate: RationalRate = RationalRate(1, 1_000),
    end: int = 100_000,
) -> GameRuleSet:
    return GameRuleSet(
        rule_config_ref="one-phase-v1",
        initial_elixir=initial,
        maximum_elixir=maximum,
        phases=(MatchPhase("only", 0, end, rate),),
        maximum_match_time_ns=end,
        regeneration_model=RegenerationModel.CONTINUOUS_RATE,
    )


def rules_with_rate_at(
    rate: RationalRate,
    phase_index: int,
) -> GameRuleSet:
    rates = [RationalRate(1, 1), RationalRate(2, 1)]
    rates[phase_index] = rate
    return GameRuleSet(
        rule_config_ref="rate-boundary-v1",
        initial_elixir=0,
        maximum_elixir=100,
        phases=(
            MatchPhase("first", 0, 10, rates[0]),
            MatchPhase("second", 10, 20, rates[1]),
        ),
        maximum_match_time_ns=20,
        regeneration_model=RegenerationModel.CONTINUOUS_RATE,
    )


def unchecked_rate(numerator: object, denominator: object) -> RationalRate:
    rate = RationalRate(1, 1)
    object.__setattr__(rate, "units_numerator", numerator)
    object.__setattr__(rate, "nanoseconds_denominator", denominator)
    return rate


@pytest.mark.parametrize("phase_index", [0, 1])
@pytest.mark.parametrize(
    "rate",
    [
        pytest.param(unchecked_rate(True, 1), id="boolean-numerator"),
        pytest.param(unchecked_rate(1.0, 1), id="float-numerator"),
        pytest.param(unchecked_rate(1, True), id="boolean-denominator"),
        pytest.param(unchecked_rate(1, 1.0), id="float-denominator"),
    ],
)
def test_all_phase_rates_require_exact_integer_components_even_at_query_zero(
    phase_index: int,
    rate: RationalRate,
    empty_timeline: TimelineView,
    cards: CardCatalog,
) -> None:
    rules = rules_with_rate_at(rate, phase_index)

    with pytest.raises(TypeError, match="phase rate.*exact integers"):
        calculate_elixir(empty_timeline, rules, cards, 0)


@pytest.mark.parametrize("phase_index", [0, 1])
@pytest.mark.parametrize("denominator", [0, -1])
def test_all_phase_rate_denominators_must_be_positive_before_calculation(
    phase_index: int,
    denominator: int,
    empty_timeline: TimelineView,
    cards: CardCatalog,
) -> None:
    rules = rules_with_rate_at(unchecked_rate(1, denominator), phase_index)

    with pytest.raises(ValueError, match="phase rate.*denominator.*positive"):
        calculate_elixir(empty_timeline, rules, cards, 0)


def test_query_zero_returns_the_exact_initial_balance_and_first_phase(
    empty_timeline: TimelineView,
    cards: CardCatalog,
) -> None:
    rules = one_phase_rules(initial=7)

    result = calculate_elixir(empty_timeline, rules, cards, 0, trace=True)

    assert result.raw_estimated_elixir == Fraction(7)
    assert result.physical_display_elixir == Fraction(7)
    assert result.current_phase is rules.phases[0]
    assert result.current_rate is rules.phases[0].rate
    assert result.trace == ()


@pytest.mark.parametrize(
    ("query", "expected", "phase_index"),
    [
        (9_999, Fraction(19_999, 5_000), 0),
        (10_000, Fraction(4), 1),
        (10_001, Fraction(5_001, 1_250), 1),
    ],
)
def test_query_before_at_and_after_boundary_uses_half_open_phase_intervals(
    query: int,
    expected: Fraction,
    phase_index: int,
    empty_timeline: TimelineView,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    result = calculate_elixir(empty_timeline, two_phase_rules, cards, query)

    assert result.raw_estimated_elixir == expected
    assert result.current_phase is two_phase_rules.phases[phase_index]
    assert result.current_rate is two_phase_rules.phases[phase_index].rate


def test_regeneration_splits_across_every_phase_boundary(
    empty_timeline: TimelineView,
    cards: CardCatalog,
) -> None:
    rules = GameRuleSet(
        rule_config_ref="three-phase-v1",
        initial_elixir=0,
        maximum_elixir=100,
        phases=(
            MatchPhase("first", 0, 3, RationalRate(1, 3)),
            MatchPhase("second", 3, 8, RationalRate(2, 5)),
            MatchPhase("third", 8, 20, RationalRate(3, 4)),
        ),
        maximum_match_time_ns=20,
        regeneration_model=RegenerationModel.CONTINUOUS_RATE,
    )

    result = calculate_elixir(empty_timeline, rules, cards, 12, trace=True)

    assert result.raw_estimated_elixir == Fraction(6)
    assert [entry.recovered_elixir for entry in result.trace] == [
        Fraction(1),
        Fraction(2),
        Fraction(3),
    ]


def test_cap_is_applied_after_each_phase_piece(
    empty_timeline: TimelineView,
    cards: CardCatalog,
) -> None:
    rules = GameRuleSet(
        rule_config_ref="piecewise-cap-v1",
        initial_elixir=9,
        maximum_elixir=10,
        phases=(
            MatchPhase("gain", 0, 2, RationalRate(5, 1)),
            MatchPhase("drain", 2, 4, RationalRate(-2, 1)),
        ),
        maximum_match_time_ns=4,
        regeneration_model=RegenerationModel.CONTINUOUS_RATE,
    )

    result = calculate_elixir(empty_timeline, rules, cards, 3, trace=True)

    assert result.raw_estimated_elixir == Fraction(8)
    assert [entry.balance_after for entry in result.trace] == [
        Fraction(10),
        Fraction(8),
    ]


def test_cap_dwell_does_not_bank_recovery_before_an_event(
    cards: CardCatalog,
) -> None:
    rules = one_phase_rules(initial=9, rate=RationalRate(1, 1), end=10)
    played = event(1, "knight", 5)

    result = calculate_elixir(timeline(played), rules, cards, 5)

    assert result.raw_estimated_elixir == Fraction(7)


def test_event_exactly_at_query_is_deducted_after_recovery(
    cards: CardCatalog,
) -> None:
    rules = one_phase_rules(initial=5)
    played = event(1, "knight", 2_000)

    result = calculate_elixir(timeline(played), rules, cards, 2_000)

    assert result.raw_estimated_elixir == Fraction(4)
    assert result.physical_display_elixir == Fraction(4)


def test_event_at_zero_is_included_without_prior_recovery(
    cards: CardCatalog,
) -> None:
    rules = one_phase_rules(initial=2)

    result = calculate_elixir(
        timeline(event(1, "knight", 0)),
        rules,
        cards,
        0,
    )

    assert result.raw_estimated_elixir == Fraction(-1)
    assert result.physical_display_elixir == Fraction(0)


def test_same_time_events_keep_timeline_order_with_zero_recovery_between(
    cards: CardCatalog,
) -> None:
    rules = one_phase_rules(initial=10, rate=RationalRate(0, 1), end=10)
    first = event(2, "knight", 5, activation_sequence=1)
    second = event(1, "fireball", 5, activation_sequence=2)

    result = calculate_elixir(
        timeline(first, second),
        rules,
        cards,
        5,
        trace=True,
    )
    event_entries = [entry for entry in result.trace if entry.event_id is not None]

    assert [entry.event_id for entry in event_entries] == [
        first.event_id,
        second.event_id,
    ]
    assert [entry.recovered_elixir for entry in event_entries] == [
        Fraction(0),
        Fraction(0),
    ]
    assert [entry.balance_after for entry in event_entries] == [
        Fraction(7),
        Fraction(3),
    ]


def test_events_on_both_sides_of_boundary_use_the_intervening_rates(
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    before = event(1, "knight", 9_000)
    after = event(2, "fireball", 11_000)

    result = calculate_elixir(
        timeline(before, after),
        two_phase_rules,
        cards,
        12_000,
    )

    assert result.raw_estimated_elixir == Fraction(-7, 5)
    assert result.physical_display_elixir == Fraction(0)


def test_event_at_phase_boundary_is_spent_before_new_phase_recovers(
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    boundary_event = event(1, "knight", 10_000)

    result = calculate_elixir(
        timeline(boundary_event),
        two_phase_rules,
        cards,
        11_000,
    )

    assert result.raw_estimated_elixir == Fraction(9, 5)


def test_future_events_in_full_timeline_are_ignored_for_historical_query(
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    past = event(1, "knight", 5_000)
    future_unknown = event(2, "not-in-catalog", 15_000)

    result = calculate_elixir(
        timeline(past, future_unknown),
        two_phase_rules,
        cards,
        10_000,
    )

    assert result.raw_estimated_elixir == Fraction(1)


def test_historical_query_is_unchanged_after_later_query_on_same_timeline(
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    complete_timeline = timeline(
        event(1, "knight", 5_000),
        event(2, "fireball", 15_000),
    )

    historical = calculate_elixir(
        complete_timeline, two_phase_rules, cards, 10_000,
    )
    later = calculate_elixir(
        complete_timeline, two_phase_rules, cards, 16_000,
    )
    repeated_historical = calculate_elixir(
        complete_timeline, two_phase_rules, cards, 10_000,
    )

    assert historical == repeated_historical
    assert historical.raw_estimated_elixir == Fraction(1)
    assert later.raw_estimated_elixir == Fraction(9, 5)


def test_no_spend_balance_is_monotonic_until_and_at_cap(
    empty_timeline: TimelineView,
    cards: CardCatalog,
) -> None:
    rules = one_phase_rules(initial=2, maximum=5, rate=RationalRate(1, 2), end=20)
    balances = [
        calculate_elixir(empty_timeline, rules, cards, query).raw_estimated_elixir
        for query in range(10)
    ]

    assert balances == sorted(balances)
    assert balances == [
        Fraction(2),
        Fraction(5, 2),
        Fraction(3),
        Fraction(7, 2),
        Fraction(4),
        Fraction(9, 2),
        Fraction(5),
        Fraction(5),
        Fraction(5),
        Fraction(5),
    ]
    assert all(balance <= rules.maximum_elixir for balance in balances)


def test_fractional_rate_has_no_accumulated_float_drift(
    empty_timeline: TimelineView,
    cards: CardCatalog,
) -> None:
    rules = one_phase_rules(
        initial=0,
        maximum=100,
        rate=RationalRate(1, 3),
        end=20,
    )

    result = calculate_elixir(empty_timeline, rules, cards, 10)

    assert type(result.raw_estimated_elixir) is Fraction
    assert result.raw_estimated_elixir == Fraction(10, 3)


def test_repeated_input_is_deterministic(
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    source = timeline(event(1, "knight", 5_000))

    first = calculate_elixir(source, two_phase_rules, cards, 12_345, trace=True)
    second = calculate_elixir(source, two_phase_rules, cards, 12_345, trace=True)

    assert first == second


@pytest.mark.parametrize("query", [True, 1.0, "1", Fraction(1)])
def test_query_requires_an_exact_integer(
    query: object,
    empty_timeline: TimelineView,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    with pytest.raises(TypeError, match="query_match_time_ns"):
        calculate_elixir(empty_timeline, two_phase_rules, cards, query)  # type: ignore[arg-type]


@pytest.mark.parametrize("query", [-1, 20_000])
def test_query_must_be_in_configured_half_open_match_range(
    query: int,
    empty_timeline: TimelineView,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    with pytest.raises(ValueError, match="query_match_time_ns"):
        calculate_elixir(empty_timeline, two_phase_rules, cards, query)


@pytest.mark.parametrize("raw_timeline", [(), [], [{}]])
def test_calculation_requires_the_canonical_timeline_view(
    raw_timeline: object,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    with pytest.raises(TypeError, match="TimelineView"):
        calculate_elixir(raw_timeline, two_phase_rules, cards, 0)  # type: ignore[arg-type]


def test_calculation_requires_validated_rule_and_card_domain_types(
    empty_timeline: TimelineView,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    with pytest.raises(TypeError, match="GameRuleSet"):
        calculate_elixir(empty_timeline, object(), cards, 0)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="CardCatalog"):
        calculate_elixir(  # type: ignore[arg-type]
            empty_timeline, two_phase_rules, object(), 0,
        )


@pytest.mark.parametrize("trace", [1, 0, "yes", None])
def test_trace_flag_requires_an_exact_boolean(
    trace: object,
    empty_timeline: TimelineView,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    with pytest.raises(TypeError, match="trace"):
        calculate_elixir(  # type: ignore[arg-type]
            empty_timeline, two_phase_rules, cards, 0, trace=trace,
        )


def test_result_and_trace_are_frozen_without_mutable_instance_state(
    empty_timeline: TimelineView,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    result = calculate_elixir(
        empty_timeline, two_phase_rules, cards, 1, trace=True,
    )

    assert not hasattr(result, "__dict__")
    assert type(result.trace) is tuple
    with pytest.raises(FrozenInstanceError):
        result.raw_estimated_elixir = Fraction(99)


def test_result_constructor_snapshots_trace_without_caller_aliases(
    empty_timeline: TimelineView,
    two_phase_rules: GameRuleSet,
    cards: CardCatalog,
) -> None:
    result = calculate_elixir(
        empty_timeline, two_phase_rules, cards, 1, trace=True,
    )
    mutable_entries = list(result.trace)

    copied = replace(result, trace=mutable_entries)
    mutable_entries.clear()

    assert isinstance(copied, ElixirCalculationResult)
    assert type(copied.trace) is tuple
    assert len(copied.trace) == 1
