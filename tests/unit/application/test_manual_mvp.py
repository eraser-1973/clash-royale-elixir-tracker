from dataclasses import FrozenInstanceError
from fractions import Fraction
from pathlib import Path

import pytest
import yaml

from cr_elixir_tracker.application.manual_match_controller import ManualMatchController
from cr_elixir_tracker.config import load_versioned_yaml, validate_card_catalog, validate_game_rules
from cr_elixir_tracker.domain.elixir import ConsistencyStatus, calculate_elixir
from cr_elixir_tracker.domain.ids import ActionId, EventId
from cr_elixir_tracker.domain.rules import RegenerationModel
from cr_elixir_tracker.domain.timeline import project_timeline
from cr_elixir_tracker.domain.timeline_facts import ManualEventAddedFact, UserCorrectionFact

ROOT = Path(__file__).resolve().parents[3]
SECOND = 1_000_000_000
CARDS = [
    ("giant", "Giant", 5), ("minions", "Minions", 3),
    ("baby_dragon", "Baby Dragon", 4), ("goblins", "Goblins", 2),
    ("musketeer", "Musketeer", 4), ("cannon", "Cannon", 3),
    ("bomber", "Bomber", 2), ("mini_pekka", "Mini P.E.K.K.A", 4),
]
PHASES = [
    ("battle_minute_1", 0, 60, 1),
    ("battle_minute_2", 60, 120, 1),
    ("battle_minute_3", 120, 180, 2),
    ("overtime_minute_1", 180, 240, 2),
    ("overtime_minute_2", 240, 300, 3),
]


class Clock:
    now = 7 * SECOND

    def __call__(self):
        return self.now

    def advance(self, nanoseconds):
        self.now += nanoseconds


@pytest.fixture
def match():
    clock = Clock()
    cards = load_versioned_yaml(ROOT / "configs/cards.mvp.yaml").card_catalog
    rules = load_versioned_yaml(ROOT / "configs/rules.mvp.yaml").game_rules
    return ManualMatchController(cards, rules, monotonic_ns=clock), clock


def test_catalog_exact_and_versioned(match):
    controller, _ = match
    entries = [(c.card_id, c.name, c.base_elixir_cost) for c in controller.cards.enabled_cards]
    assert entries == CARDS
    assert len(controller.cards.cards) == 8
    assert sum(row[2] for row in entries) == 27
    assert Fraction(sum(row[2] for row in entries), len(entries)) == Fraction(27, 8)


@pytest.mark.parametrize("invalid", ["duplicate", "zero", "negative", "boolean", "string"])
def test_bad_catalog_rejected(invalid):
    data = yaml.safe_load((ROOT / "configs/cards.mvp.yaml").read_text(encoding="utf-8"))
    if invalid == "duplicate":
        data["cards"][1]["card_id"] = data["cards"][0]["card_id"]
    else:
        data["cards"][0]["base_elixir_cost"] = {"zero": 0, "negative": -1, "boolean": True, "string": "5"}[invalid]
    with pytest.raises(ValueError):
        validate_card_catalog(data)


def test_rules_exact_and_contiguous(match):
    rules = match[0].rules
    assert (rules.initial_elixir, rules.maximum_elixir, rules.maximum_match_time_ns) == (5, 10, 300 * SECOND)
    assert rules.regeneration_model is RegenerationModel.CONTINUOUS_RATE
    assert [(p.name, p.start_match_time_ns, p.end_match_time_ns,
             p.rate.units_numerator, p.rate.nanoseconds_denominator) for p in rules.phases] == [
        (name, start * SECOND, end * SECOND, rate, 2_800_000_000)
        for name, start, end, rate in PHASES
    ]


@pytest.mark.parametrize("delta", [-1, 1])
def test_rules_reject_gaps_and_overlaps(delta):
    data = yaml.safe_load((ROOT / "configs/rules.mvp.yaml").read_text(encoding="utf-8"))
    data["phases"][1]["start_match_time_ns"] += delta
    with pytest.raises(ValueError, match="contiguous"):
        validate_game_rules(data)


@pytest.mark.parametrize("index", range(5))
def test_phase_boundaries(match, index):
    rules = match[0].rules
    boundary = PHASES[index][2] * SECOND
    phase = rules.phase_at(boundary - 1)
    assert (phase.name, phase.rate.accrue(2_800_000_000).value) == (PHASES[index][0], PHASES[index][3])
    if index == 4:
        with pytest.raises(ValueError, match="outside"):
            rules.phase_at(boundary)
    else:
        phase = rules.phase_at(boundary)
        assert (phase.name, phase.rate.accrue(2_800_000_000).value) == (PHASES[index + 1][0], PHASES[index + 1][3])


@pytest.mark.parametrize("card_id,name,cost", CARDS)
def test_manual_card_uses_actual_cost(match, card_id, name, cost):
    controller, clock = match
    started = controller.start_match()
    clock.advance(14 * SECOND)
    played = controller.add_manual_play(card_id)
    assert played.estimated_elixir == 10 - cost
    assert played.raw_estimated_elixir == played.physical_display_elixir == 10 - cost
    play, = played.recent_confirmed_plays
    assert (play.card_id, play.card_name, play.cost, play.match_time_ns, play.status) == (
        card_id, name, cost, 14 * SECOND, "MANUAL",
    )
    fact, = controller.facts
    assert isinstance(fact, ManualEventAddedFact)
    assert fact.session_id == started.session_id and fact.runtime_sequence == 1
    assert fact.occurred_monotonic_ns == clock.now and fact.effective_match_time_ns == 14 * SECOND


@pytest.mark.parametrize("start,increment", [(0, 1), (120, 2), (180, 2), (240, 3)])
def test_continuous_recovery_refresh_without_new_event(match, start, increment):
    controller, clock = match
    controller.start_match()
    clock.advance(start * SECOND)
    played = controller.add_manual_play("giant")
    clock.advance(1_400_000_000)
    assert controller.refresh().estimated_elixir == played.estimated_elixir + Fraction(increment, 2)
    assert len(controller.facts) == 1


def test_cross_phase_recovery_and_cap_loses_surplus(match):
    controller, clock = match
    controller.start_match()
    clock.advance(119 * SECOND)
    assert controller.add_manual_play("giant").estimated_elixir == 5
    clock.advance(2 * SECOND)
    assert controller.refresh().estimated_elixir == 5 + Fraction(15, 14)
    clock.advance(20 * SECOND)
    assert controller.refresh().estimated_elixir == 10
    assert controller.add_manual_play("giant").estimated_elixir == 5


def test_same_time_order_and_insufficient_elixir(match):
    controller, _ = match
    controller.start_match()
    first = controller.add_manual_play("giant").recent_confirmed_plays[0]
    state = controller.add_manual_play("goblins")
    assert tuple(p.card_id for p in state.recent_confirmed_plays) == ("goblins", "giant")
    assert state.recent_confirmed_plays[1] == first
    assert state.calculation_status == "INCONSISTENT"
    assert state.estimated_elixir is None
    assert state.raw_estimated_elixir == -2 and state.physical_display_elixir == 0


def test_unknown_card_controller_and_engine(match):
    controller, clock = match
    started = controller.start_match()
    with pytest.raises(ValueError, match="Unknown"):
        controller.add_manual_play("missing")
    assert controller.facts == ()
    # Direct engine test: the application prevents unknown IDs reaching the ledger.
    unknown = ManualEventAddedFact(started.session_id, started.generation, 1, ActionId.new(),
        EventId.new(), clock.now, "missing", 0, "unit-test", None)
    from cr_elixir_tracker.domain.clock_facts import ClockModelState
    timeline = project_timeline([unknown], 1, clock_model=ClockModelState.initial(clock.now))
    result = calculate_elixir(timeline.view, controller.rules, controller.cards, 0)
    assert result.consistency_status is ConsistencyStatus.INCOMPLETE
    assert result.diagnostics[0].code == "UNKNOWN_CARD_ID"


def test_lifecycle_and_immutable_snapshots(match):
    controller, clock = match
    assert controller.snapshot.match_status == "IDLE"
    assert controller.snapshot.estimated_elixir is None
    with pytest.raises(ValueError, match="running"):
        controller.add_manual_play("giant")
    started = controller.start_match()
    assert started.match_status == "RUNNING"
    assert started.match_time_ns == 0 and started.estimated_elixir == 5
    assert started.last_updated_monotonic_ns == clock.now
    with pytest.raises(FrozenInstanceError):
        started.estimated_elixir = 10
    clock.advance(SECOND)
    with pytest.raises(ValueError, match="already"):
        controller.start_match()
    ended = controller.end_match()
    assert ended.match_status == "ENDED" and ended.match_time_ns == SECOND
    clock.advance(SECOND)
    assert controller.refresh() is ended
    with pytest.raises(ValueError, match="running"):
        controller.add_manual_play("giant")
    restarted = controller.start_match()
    assert restarted.session_id != started.session_id
    assert restarted.generation == started.generation + 1
    assert restarted.match_time_ns == 0 and restarted.estimated_elixir == 5
    assert restarted.last_updated_monotonic_ns == clock.now


def test_tiebreaker_keeps_clock_and_timestamp_without_calling_engine(match, monkeypatch):
    controller, clock = match
    controller.start_match()
    clock.advance(300 * SECOND - 1)
    before = controller.refresh()
    assert before.calculation_status == "CONSISTENT" and before.phase_name == "overtime_minute_2"

    def forbidden(*args, **kwargs):
        pytest.fail("called the engine beyond the rules boundary")

    monkeypatch.setattr("cr_elixir_tracker.application.manual_match_controller.calculate_elixir", forbidden)
    clock.advance(1)
    with pytest.raises(ValueError, match="configured"):
        controller.add_manual_play("giant")
    state = controller.snapshot
    assert state.match_status == "TIEBREAKER" and state.match_time_ns == 300 * SECOND
    assert state.calculation_status == state.rules_status == "RULES_OUT_OF_SCOPE"
    assert state.estimated_elixir is state.physical_display_elixir is state.raw_estimated_elixir is None
    assert state.phase_name is None
    assert state.last_valid_elixir == before.estimated_elixir
    assert state.last_valid_elixir_time_ns == before.match_time_ns == 300 * SECOND - 1
    clock.advance(2 * SECOND)
    assert controller.refresh().elapsed_time_display == "05:02"
    assert controller.facts == ()
    ended = controller.end_match()
    assert ended.match_status == "ENDED" and ended.match_time_ns == 302 * SECOND
    assert ended.calculation_status == "RULES_OUT_OF_SCOPE"


def test_corrections_recalculate_and_preserve_original_facts(match):
    controller, clock = match
    controller.start_match()
    original = controller.add_manual_play("goblins", command_id="play")
    play = original.recent_confirmed_plays[0]
    source = controller.facts[0]
    assert controller.add_manual_play("goblins", command_id="play") is original
    clock.advance(2_800_000_000)
    changed_card = controller.correct_manual_play(play.event_id, card_id="giant", command_id="card")
    assert changed_card.estimated_elixir == 1
    changed_time = controller.correct_manual_play(play.event_id, match_time_ns=2_800_000_000, command_id="time")
    assert changed_time.estimated_elixir == 1
    assert changed_time.recent_confirmed_plays[0].match_time_ns == 2_800_000_000
    assert changed_time.recent_confirmed_plays[0].status == "CORRECTED"
    assert controller.correct_manual_play(play.event_id, match_time_ns=2_800_000_000, command_id="time") is changed_time
    assert controller.facts[0] is source and source.card_id == "goblins"
    assert all(isinstance(fact, UserCorrectionFact) for fact in controller.facts[1:])
    assert tuple(f.runtime_sequence for f in controller.facts) == (1, 2, 3)


def test_correcting_time_can_change_effective_balance(match):
    controller, clock = match
    controller.start_match()
    old = controller.add_manual_play("giant").recent_confirmed_plays[0]
    clock.advance(28 * SECOND)
    assert controller.refresh().estimated_elixir == 10
    assert controller.correct_manual_play(old.event_id, match_time_ns=28 * SECOND).estimated_elixir == 5


def test_invalid_corrections_and_command_conflicts_are_atomic(match):
    controller, _ = match
    controller.start_match()
    first = controller.add_manual_play("goblins", command_id="click").recent_confirmed_plays[0]
    for event, kwargs in [(EventId.new(), {"card_id": "giant"}), (first.event_id, {}),
                          (first.event_id, {"card_id": "unknown"}), (first.event_id, {"match_time_ns": -1}),
                          (first.event_id, {"match_time_ns": 1}), (first.event_id, {"match_time_ns": True})]:
        with pytest.raises(ValueError):
            controller.correct_manual_play(event, **kwargs)
    with pytest.raises(ValueError, match="command ID"):
        controller.add_manual_play("giant", command_id="click")
    assert len(controller.facts) == 1


def test_match_creates_no_files_connections_or_workers(match, tmp_path, monkeypatch):
    import sqlite3
    from threading import Thread

    def forbidden(*args, **kwargs):
        pytest.fail("manual match invoked persistence or started a worker")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(Thread, "start", forbidden)
    controller, clock = match
    controller.start_match()
    event = controller.add_manual_play("giant").recent_confirmed_plays[0]
    controller.correct_manual_play(event.event_id, card_id="cannon")
    clock.advance(SECOND)
    controller.refresh()
    controller.end_match()
    assert not tuple(tmp_path.iterdir())
