from dataclasses import replace

import numpy as np

from cr_elixir_tracker.application.cr_tracker_vision import CRTrackerPipeline, Unit
from cr_elixir_tracker.application.live_vision import LiveVision, PROFILES
from cr_elixir_tracker.capture.client import ClientFrame


def frame(sequence):
    return ClientFrame(np.zeros((1200, 675, 3), np.uint8), sequence,
                       1_000_000_000 + sequence * 120_000_000)


GIANT = Unit("giant", 1, .92, (200, 240, 235, 290))
CLOCK = Unit("clock", 1, .88, (203, 267, 225, 288))
GOBLINS = tuple(Unit("goblin", 1, .87, (x, 243, x+17, 277))
                for x in (187, 207, 223, 243))
GANG = (*GOBLINS[:3], Unit("spear-goblin", 1, .9, (231, 239, 250, 274)))


def drive(hits, **kwargs):
    pipeline = CRTrackerPipeline(PROFILES[675, 1200], lambda _: next(hits, ()), **kwargs)
    live = LiveVision(pipeline, "match", 1, frame(0).captured_ns)
    events = []
    for index in range(24):
        _, suggestions = live.process_audit(frame(index))
        events.extend(suggestions)
    return events


def test_cr_tracker_charges_confirmed_new_opponent_deployment_once():
    events = drive(iter([(), (CLOCK,), (CLOCK, GIANT), (CLOCK, GIANT), (GIANT,)]))
    assert [event.card_id for event in events] == ["giant"]
    assert events[0].match_time_ns == 120_000_000


def test_cr_tracker_ignores_visible_units_without_new_spawn_cue_and_blue_units():
    blue = replace(GIANT, side=0)
    events = drive(iter([(GIANT,), (GIANT,), (), (CLOCK, blue), (CLOCK, blue)]))
    assert not events


def test_two_nearby_clock_detections_cannot_both_charge_one_unit():
    other_clock = replace(CLOCK, box=(253, 267, 275, 288))
    events = drive(iter([(), (CLOCK, other_clock), (GIANT,), (GIANT,)]))
    assert [event.card_id for event in events] == ["giant"]


def test_cr_tracker_waits_for_deployment_animation_and_rejects_preexisting_unit():
    ongoing_clock = [(CLOCK,)] * 11
    assert [e.card_id for e in drive(iter([(), *ongoing_clock, (GIANT,), (GIANT,)]))] == ["giant"]
    assert not drive(iter([(GIANT,), (GIANT,), (CLOCK, GIANT), (CLOCK, GIANT), (GIANT,)]))


def test_cr_tracker_keeps_swarms_as_one_play_and_does_not_charge_goblin_gang():
    assert [e.card_id for e in drive(iter([(), (CLOCK,), (CLOCK, *GOBLINS), *([GOBLINS] * 6)]))] == ["goblins"]
    assert not drive(iter([(), (CLOCK,), (CLOCK, *GANG), GANG]))
    # A rear Spear Goblin may become detectable after the melee Goblins.
    spear = Unit("spear-goblin", 1, .9, (235, 237, 251, 259))
    assert not drive(iter([(), (CLOCK,), (CLOCK, *GOBLINS), GOBLINS,
                           (*GOBLINS, spear), *([GOBLINS] * 6)]))


def test_goblins_confirmation_survives_a_partial_group_while_observing():
    evidence = [(), (CLOCK,), (CLOCK, *GOBLINS), (CLOCK, *GOBLINS),
                (CLOCK, *GOBLINS[:3]), (CLOCK, *GOBLINS[:3]), GOBLINS[:3]]
    assert [event.card_id for event in drive(iter(evidence))] == ["goblins"]
    assert not drive(iter([(), (CLOCK,), (CLOCK, *GOBLINS), *([(CLOCK, *GOBLINS[:3])] * 6)]))


def test_cannon_confirmation_survives_missed_frames_and_charges_once():
    cannon = replace(GIANT, label="cannon")
    evidence = [(), (CLOCK,), (CLOCK, cannon), (CLOCK,), (CLOCK,), (CLOCK,),
                (CLOCK, cannon), (CLOCK,), (CLOCK,), (CLOCK, cannon)]
    assert [event.card_id for event in drive(iter(evidence))] == ["cannon"]
    assert not drive(iter([(cannon,), (cannon,), (CLOCK, cannon), (CLOCK, cannon)]))
    blue = replace(cannon, side=0)
    assert not drive(iter([(), (CLOCK, blue), (CLOCK,), (CLOCK, blue)]))


def test_cannon_observations_at_distinct_positions_are_not_combined():
    cannon = replace(GIANT, label="cannon")
    another = replace(cannon, box=(235, 240, 270, 290))
    assert not drive(iter([(), (CLOCK,), (CLOCK, cannon), (CLOCK,), (CLOCK, another)]))


def test_cr_tracker_final_deck_detects_knight_and_stationary_inferno_tower():
    knight = replace(GIANT, label="knight")
    tower = replace(GIANT, label="inferno-tower")
    allowed = frozenset({"knight", "inferno_tower"})
    assert [e.card_id for e in drive(iter([(), (CLOCK,), (CLOCK, knight), (CLOCK, knight)]),
                                    enabled_cards=allowed)] == ["knight"]
    assert [e.card_id for e in drive(iter([(), (CLOCK,), (CLOCK, tower), (CLOCK,), (CLOCK,), (CLOCK, tower)]),
                                    enabled_cards=allowed)] == ["inferno_tower"]
    for excluded in (replace(GIANT, label="cannon"), replace(knight, side=0),
                     replace(tower, label="inferno-dragon")):
        assert not drive(iter([(), (CLOCK,), (CLOCK, excluded), (CLOCK, excluded)]),
                         enabled_cards=allowed)
    assert not drive(iter([(), (CLOCK,), *([(CLOCK, *GOBLINS)] * 6)]), enabled_cards=allowed)


