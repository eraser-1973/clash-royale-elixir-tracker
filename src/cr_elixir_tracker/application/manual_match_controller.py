"""Single-writer orchestration for a manual, in-memory match.

Use one event loop for commands and refresh calls. Equations and event
semantics live in the existing domain modules.
"""

from collections.abc import Callable
from dataclasses import replace
from time import monotonic_ns as system_monotonic_ns

from cr_elixir_tracker.application.manual_match_snapshot import (
    ManualMatchSnapshot,
    ManualPlaySnapshot,
    format_match_time,
)
from cr_elixir_tracker.domain.cards import CardCatalog, CardDefinition
from cr_elixir_tracker.domain.clock_facts import ClockModelState
from cr_elixir_tracker.domain.elixir import ConsistencyStatus, calculate_elixir
from cr_elixir_tracker.domain.ids import ActionId, EventId, SessionId
from cr_elixir_tracker.domain.rules import GameRuleSet
from cr_elixir_tracker.domain.timeline import TimelineProjection, project_timeline
from cr_elixir_tracker.domain.timeline_facts import ManualEventAddedFact, UserCorrectionFact

ManualFact = ManualEventAddedFact | UserCorrectionFact


class ManualMatchController:
    def __init__(
        self, cards: CardCatalog, rules: GameRuleSet, *,
        monotonic_ns: Callable[[], int] = system_monotonic_ns,
    ) -> None:
        self._cards = cards
        self._rules = rules
        self._monotonic_ns = monotonic_ns
        self._snapshot = ManualMatchSnapshot()
        self._clock: ClockModelState | None = None
        self._projection: TimelineProjection | None = None
        self._facts: tuple[ManualFact, ...] = ()
        self._command_inputs: dict[str, tuple[object, ...]] = {}

    @property
    def cards(self) -> CardCatalog:
        return self._cards

    @property
    def rules(self) -> GameRuleSet:
        return self._rules

    @property
    def snapshot(self) -> ManualMatchSnapshot:
        return self._snapshot

    @property
    def facts(self) -> tuple[ManualFact, ...]:
        return self._facts

    def start_match(self) -> ManualMatchSnapshot:
        if self.snapshot.match_status in ("RUNNING", "TIEBREAKER"):
            raise ValueError("A match is already running. End it before starting another.")
        now = self._read_clock()
        clock = ClockModelState.initial(now)
        projection = project_timeline((), 0, clock_model=clock)
        match = ManualMatchSnapshot(session_id=SessionId.new(), generation=self.snapshot.generation + 1)
        snapshot = self._calculate(match, projection, now, clock.project(now))
        self._clock, self._projection = clock, projection
        self._facts = ()
        self._command_inputs.clear()
        self._snapshot = snapshot
        return snapshot

    def add_manual_play(self, card_id: str, *, command_id: str | None = None) -> ManualMatchSnapshot:
        now, match_time = self._editable_time()
        return self._add_play(card_id, now, match_time, match_time, command_id, ("play", card_id))

    def confirm_detected_play(
        self, card_id: str, event_time_ns: int, *, command_id: str,
    ) -> ManualMatchSnapshot:
        if not isinstance(command_id, str) or not command_id.strip():
            raise ValueError("A confirmed suggestion needs a command ID.")
        payload = ("detected-play", card_id, event_time_ns)
        if self._is_duplicate(command_id, payload):
            return self.snapshot
        now, match_time = self._editable_time()
        if type(event_time_ns) is not int or not 0 <= event_time_ns <= match_time:
            raise ValueError("Deployment time must be between match start and the current match time.")
        return self._add_play(card_id, now, match_time, event_time_ns, command_id, payload)

    def _add_play(self, card_id, now, match_time, event_time, command_id, payload) -> ManualMatchSnapshot:
        if self._is_duplicate(command_id, payload):
            return self.snapshot
        card = self._enabled_card(card_id)
        context = self._action_context(now, command_id)
        fact = ManualEventAddedFact(
            **context, event_id=EventId.new(), card_id=card.card_id,
            effective_match_time_ns=event_time,
        )
        return self._append(fact, now, match_time, payload)

    def correct_manual_play(
        self, event_id: EventId, *, card_id: str | None = None,
        match_time_ns: int | None = None, command_id: str | None = None,
    ) -> ManualMatchSnapshot:
        now, match_time = self._editable_time()
        payload = ("correction", event_id, card_id, match_time_ns)
        if self._is_duplicate(command_id, payload):
            return self.snapshot
        if not isinstance(event_id, EventId) or not any(
            play.event_id == event_id for play in self.snapshot.recent_confirmed_plays
        ):
            raise ValueError("Select an existing play in the current match.")
        if card_id is None and match_time_ns is None:
            raise ValueError("Provide a replacement card or deployment time.")
        if card_id is not None:
            self._enabled_card(card_id)
        if match_time_ns is not None and (
            type(match_time_ns) is not int or not 0 <= match_time_ns <= match_time
        ):
            raise ValueError("Deployment time must be between match start and the current match time.")
        fact = UserCorrectionFact(
            **self._action_context(now, command_id), event_id=event_id,
            replacement_card_id=card_id, corrected_match_time_ns=match_time_ns,
        )
        return self._append(fact, now, match_time, payload)

    def refresh(self) -> ManualMatchSnapshot:
        if self.snapshot.match_status in ("RUNNING", "TIEBREAKER"):
            now, match_time = self._active_time()
            self._snapshot = self._calculate(self.snapshot, self._projection, now, match_time)
        return self.snapshot

    def end_match(self) -> ManualMatchSnapshot:
        now, match_time = self._active_time()
        final = self._calculate(self.snapshot, self._projection, now, match_time)
        self._snapshot = replace(final, match_status="ENDED")
        return self.snapshot

    def _read_clock(self) -> int:
        now = self._monotonic_ns()
        previous = self.snapshot.last_updated_monotonic_ns
        if type(now) is not int or now < 0 or (previous is not None and now < previous):
            raise ValueError("The monotonic clock must return nondecreasing integer nanoseconds.")
        return now

    def _active_time(self) -> tuple[int, int]:
        if self.snapshot.match_status not in ("RUNNING", "TIEBREAKER"):
            raise ValueError("A match must be running.")
        assert self._clock is not None
        now = self._read_clock()
        return now, self._clock.project(now)

    def _editable_time(self) -> tuple[int, int]:
        now, match_time = self._active_time()
        if match_time >= self.rules.maximum_match_time_ns:
            self._snapshot = self._calculate(self.snapshot, self._projection, now, match_time)
            raise ValueError("Elixir estimation is outside the configured period. Select End when the match finishes.")
        return now, match_time

    def _enabled_card(self, card_id: str) -> CardDefinition:
        try:
            card = self.cards.get(card_id)
        except (KeyError, TypeError):
            raise ValueError("Unknown card ID.") from None
        if not card.enabled_for_mvp:
            raise ValueError("Card is disabled for this MVP.")
        return card

    def _is_duplicate(self, command_id: str | None, payload: tuple[object, ...]) -> bool:
        if command_id is None:
            return False
        if not isinstance(command_id, str) or not command_id.strip():
            raise ValueError("A command ID must be a nonempty string.")
        if command_id not in self._command_inputs:
            return False
        previous = self._command_inputs[command_id]
        if len(previous) != len(payload) or any(
            type(old) is not type(new) or old != new for old, new in zip(previous, payload)
        ):
            raise ValueError("This command ID already belongs to a different operation.")
        return True

    def _action_context(self, now: int, command_id: str | None) -> dict:
        return dict(
            session_id=self.snapshot.session_id, generation=self.snapshot.generation,
            runtime_sequence=len(self._facts) + 1, action_id=ActionId.new(),
            occurred_monotonic_ns=now, action_config_ref="manual-mvp-v1",
            source_command_id=command_id,
        )

    def _append(
        self, fact: ManualFact, now: int, match_time: int, payload: tuple[object, ...],
    ) -> ManualMatchSnapshot:
        assert self._clock is not None
        facts = (*self._facts, fact)
        projection = project_timeline(
            facts, fact.runtime_sequence, clock_model=self._clock, previous_projection=self._projection,
        )
        plays = []
        for event in reversed(projection.view.effective_events):
            card = self.cards.get(event.card_id)
            corrected = any(ref.record_type == "UserCorrectionFact" for ref in event.contributing_records)
            plays.append(ManualPlaySnapshot(
                event.event_id, card.card_id, card.name, card.base_elixir_cost,
                event.effective_match_time_ns, "CORRECTED" if corrected else "MANUAL",
            ))
        snapshot = self._calculate(
            replace(self.snapshot, recent_confirmed_plays=tuple(plays)), projection, now, match_time,
        )
        self._facts, self._projection, self._snapshot = facts, projection, snapshot
        if fact.source_command_id is not None:
            self._command_inputs[fact.source_command_id] = payload
        return snapshot

    def _calculate(
        self, snapshot: ManualMatchSnapshot, projection: TimelineProjection | None, now: int, match_time: int,
    ) -> ManualMatchSnapshot:
        return calculate_match_snapshot(snapshot, projection, self.cards, self.rules, now, match_time)


def calculate_match_snapshot(
    snapshot: ManualMatchSnapshot, projection: TimelineProjection | None,
    cards: CardCatalog, rules: GameRuleSet, now: int, match_time: int,
) -> ManualMatchSnapshot:
    """Render the shared manual-clock estimate from an existing Timeline projection."""
    timed = replace(
        snapshot, match_time_ns=match_time, elapsed_time_display=format_match_time(match_time),
        last_updated_monotonic_ns=now,
    )
    if match_time >= rules.maximum_match_time_ns:
        return replace(
            timed, match_status="TIEBREAKER", calculation_status="RULES_OUT_OF_SCOPE",
            rules_status="RULES_OUT_OF_SCOPE", estimated_elixir=None, raw_estimated_elixir=None,
            physical_display_elixir=None, phase_name=None,
        )

    assert projection is not None
    result = calculate_elixir(projection.view, rules, cards, match_time)
    estimate = (
        result.physical_display_elixir
        if result.consistency_status is ConsistencyStatus.CONSISTENT else None
    )
    return replace(
        timed, match_status="RUNNING", calculation_status=result.consistency_status.name,
        rules_status="IN_SCOPE", estimated_elixir=estimate,
        raw_estimated_elixir=result.raw_estimated_elixir,
        physical_display_elixir=result.physical_display_elixir, phase_name=result.current_phase.name,
        last_valid_elixir=estimate if estimate is not None else timed.last_valid_elixir,
        last_valid_elixir_time_ns=match_time if estimate is not None else timed.last_valid_elixir_time_ns,
    )
