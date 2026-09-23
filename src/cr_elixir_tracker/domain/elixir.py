"""Pure, exact elixir reconstruction over an immutable Timeline view."""

from dataclasses import dataclass
from enum import Enum
from fractions import Fraction

from cr_elixir_tracker.domain.cards import CardCatalog
from cr_elixir_tracker.domain.ids import EventId
from cr_elixir_tracker.domain.rules import GameRuleSet, MatchPhase
from cr_elixir_tracker.domain.time_values import RationalRate
from cr_elixir_tracker.domain.timeline import TimelineView


class ConsistencyStatus(str, Enum):
    """Reliability state for an Elixir calculation."""

    CONSISTENT = "consistent"
    INCONSISTENT = "inconsistent"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True, slots=True)
class ElixirDiagnostic:
    """Immutable event context explaining a reliability downgrade."""

    code: str
    event_id: EventId
    card_id: str
    effective_match_time_ns: int
    available_elixir: Fraction
    cost_elixir: Fraction | None


@dataclass(frozen=True, slots=True)
class CalculationTraceEntry:
    """One recovery interval or event deduction in a requested trace."""

    start_match_time_ns: int
    end_match_time_ns: int
    phase: MatchPhase
    rate: RationalRate
    balance_before: Fraction
    recovered_elixir: Fraction
    event_id: EventId | None
    card_id: str | None
    spent_elixir: Fraction
    balance_after: Fraction


@dataclass(frozen=True, slots=True)
class ElixirCalculationResult:
    """Immutable exact balance and query-time rule context."""

    raw_estimated_elixir: Fraction
    physical_display_elixir: Fraction
    current_phase: MatchPhase
    current_rate: RationalRate
    consistency_status: ConsistencyStatus
    is_complete: bool
    diagnostics: tuple[ElixirDiagnostic, ...]
    trace: tuple[CalculationTraceEntry, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.consistency_status, ConsistencyStatus):
            raise TypeError("consistency_status must be a ConsistencyStatus")
        if type(self.is_complete) is not bool:
            raise TypeError("is_complete must be a boolean")
        expected_complete = self.consistency_status is not ConsistencyStatus.INCOMPLETE
        if self.is_complete is not expected_complete:
            raise ValueError(
                "is_complete must agree with consistency_status"
            )
        diagnostics = tuple(self.diagnostics)
        if any(not isinstance(item, ElixirDiagnostic) for item in diagnostics):
            raise TypeError("diagnostics must contain ElixirDiagnostic values")
        object.__setattr__(self, "diagnostics", diagnostics)
        trace = tuple(self.trace)
        if any(not isinstance(entry, CalculationTraceEntry) for entry in trace):
            raise TypeError("trace must contain CalculationTraceEntry values")
        object.__setattr__(self, "trace", trace)


def _validate_phase_rates(rules: GameRuleSet) -> None:
    for phase in rules.phases:
        rate = phase.rate
        if (
            type(rate.units_numerator) is not int
            or type(rate.nanoseconds_denominator) is not int
        ):
            raise TypeError(
                f"phase rate components must be exact integers: {phase.name}"
            )
        if rate.nanoseconds_denominator <= 0:
            raise ValueError(
                f"phase rate denominator must be positive: {phase.name}"
            )


def calculate_elixir(
    timeline: TimelineView,
    rules: GameRuleSet,
    cards: CardCatalog,
    query_match_time_ns: int,
    trace: bool = False,
) -> ElixirCalculationResult:
    """Recompute an exact balance from match start through the query time."""

    if not isinstance(timeline, TimelineView):
        raise TypeError("timeline must be a TimelineView")
    if not isinstance(rules, GameRuleSet):
        raise TypeError("rules must be a GameRuleSet")
    _validate_phase_rates(rules)
    if not isinstance(cards, CardCatalog):
        raise TypeError("cards must be a CardCatalog")
    if type(query_match_time_ns) is not int:
        raise TypeError("query_match_time_ns must be an exact integer")
    if not 0 <= query_match_time_ns < rules.maximum_match_time_ns:
        raise ValueError(
            "query_match_time_ns must be in the configured half-open match range"
        )
    if type(trace) is not bool:
        raise TypeError("trace must be a boolean")

    maximum = Fraction(rules.maximum_elixir)
    balance = Fraction(rules.initial_elixir)
    cursor = 0
    diagnostics: list[ElixirDiagnostic] = []
    trace_entries: list[CalculationTraceEntry] = []

    def recover_to(target_match_time_ns: int) -> None:
        nonlocal balance, cursor
        while cursor < target_match_time_ns:
            phase = rules.phase_at(cursor)
            interval_end = min(target_match_time_ns, phase.end_match_time_ns)
            balance_before = balance
            recovered = phase.rate.accrue(interval_end - cursor).value
            balance = min(maximum, balance + recovered)
            if trace:
                trace_entries.append(CalculationTraceEntry(
                    start_match_time_ns=cursor,
                    end_match_time_ns=interval_end,
                    phase=phase,
                    rate=phase.rate,
                    balance_before=balance_before,
                    recovered_elixir=recovered,
                    event_id=None,
                    card_id=None,
                    spent_elixir=Fraction(0),
                    balance_after=balance,
                ))
            cursor = interval_end

    for effective_event in timeline.effective_events:
        event_time = effective_event.effective_match_time_ns
        if event_time > query_match_time_ns:
            continue
        if event_time < cursor:
            raise ValueError(
                "TimelineView effective_events must be in nondecreasing match-time order"
            )
        recover_to(event_time)
        try:
            card = cards.get(effective_event.card_id)
        except KeyError:
            diagnostics.append(ElixirDiagnostic(
                code="UNKNOWN_CARD_ID",
                event_id=effective_event.event_id,
                card_id=effective_event.card_id,
                effective_match_time_ns=event_time,
                available_elixir=balance,
                cost_elixir=None,
            ))
            current_phase = rules.phase_at(query_match_time_ns)
            return ElixirCalculationResult(
                raw_estimated_elixir=balance,
                physical_display_elixir=min(
                    maximum, max(Fraction(0), balance),
                ),
                current_phase=current_phase,
                current_rate=current_phase.rate,
                consistency_status=ConsistencyStatus.INCOMPLETE,
                is_complete=False,
                diagnostics=tuple(diagnostics),
                trace=tuple(trace_entries),
            )

        phase = rules.phase_at(event_time)
        balance_before = balance
        cost = Fraction(card.base_elixir_cost)
        if balance_before < cost:
            diagnostics.append(ElixirDiagnostic(
                code="INSUFFICIENT_ELIXIR_BEFORE_EVENT",
                event_id=effective_event.event_id,
                card_id=effective_event.card_id,
                effective_match_time_ns=event_time,
                available_elixir=balance_before,
                cost_elixir=cost,
            ))
        balance -= cost
        if trace:
            trace_entries.append(CalculationTraceEntry(
                start_match_time_ns=event_time,
                end_match_time_ns=event_time,
                phase=phase,
                rate=phase.rate,
                balance_before=balance_before,
                recovered_elixir=Fraction(0),
                event_id=effective_event.event_id,
                card_id=effective_event.card_id,
                spent_elixir=cost,
                balance_after=balance,
            ))

    recover_to(query_match_time_ns)

    current_phase = rules.phase_at(query_match_time_ns)
    return ElixirCalculationResult(
        raw_estimated_elixir=balance,
        physical_display_elixir=min(maximum, max(Fraction(0), balance)),
        current_phase=current_phase,
        current_rate=current_phase.rate,
        consistency_status=(
            ConsistencyStatus.INCONSISTENT
            if diagnostics
            else ConsistencyStatus.CONSISTENT
        ),
        is_complete=True,
        diagnostics=tuple(diagnostics),
        trace=tuple(trace_entries),
    )
