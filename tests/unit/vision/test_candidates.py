"""Synthetic grayscale arena fixtures; these are not real-game accuracy tests."""

from dataclasses import FrozenInstanceError, replace

import numpy as np
import pytest

from cr_elixir_tracker.vision.candidates import CandidateConfig, CandidateTracker
from cr_elixir_tracker.vision.preprocess import change_evidence


MS = 1_000_000


def scene(*units):
    image = np.zeros((48, 96), dtype=np.uint8)
    for x, y, value in units:
        image[y:y + 6, x:x + 6] = value
    return image


def update(tracker, time_ms, previous, current):
    return tracker.update(time_ms * MS, change_evidence(previous, current, None))


def finals(outputs):
    return [o for o in outputs if o.kind == "FINALIZED"]


def test_static_new_birth_accumulates_presence_finalizes_once_then_rearms():
    tracker = CandidateTracker(CandidateConfig())
    blank, unit = scene(), scene((10, 10, 180))
    outputs = list(update(tracker, 0, blank, unit))
    for t in (40, 80, 120):
        outputs.extend(update(tracker, t, unit, unit))
    result, = finals(outputs)
    assert result.candidate_onset_monotonic_ns == 0
    assert result.captured_at_monotonic_ns == 80 * MS
    assert result.observed_evidence_ns == 80 * MS
    assert len({o.candidate_id for o in outputs}) == 1
    update(tracker, 300, unit, blank)
    outputs = update(tracker, 380, blank, blank)
    assert tracker.is_armed
    assert any(o.kind == "REARMED" for o in outputs)


def test_noise_cancels_and_rearms_without_event():
    tracker = CandidateTracker(CandidateConfig())
    blank, flash = scene(), scene((10, 10, 180))
    outputs = list(update(tracker, 0, blank, flash))
    outputs.extend(update(tracker, 40, flash, blank))
    outputs.extend(update(tracker, 80, blank, blank))
    outputs.extend(update(tracker, 120, blank, blank))
    outputs.extend(update(tracker, 160, blank, blank))
    assert not finals(outputs)
    assert any(o.kind == "CANCELLED" and o.diagnostics["reason"] == "evidence_lost" for o in outputs)
    assert any(o.kind == "SUPPRESSED" for o in outputs)
    assert tracker.is_armed


def test_same_appearance_second_birth_after_local_rearm():
    tracker = CandidateTracker(CandidateConfig())
    blank, unit = scene(), scene((10, 10, 180))
    outputs = []
    for t, a, b in ((0, blank, unit), (40, unit, unit), (80, unit, unit),
                    (120, unit, blank), (160, blank, blank), (200, blank, blank),
                    (240, blank, unit), (280, unit, unit), (320, unit, unit)):
        outputs.extend(update(tracker, t, a, b))
    assert len(finals(outputs)) == 2
    assert len({o.candidate_id for o in finals(outputs)}) == 2


def test_two_independent_same_appearance_births_are_not_motion_or_cooldown():
    tracker = CandidateTracker(CandidateConfig(association_radius_px=32))
    blank, first = scene(), scene((10, 10, 180))
    both = scene((10, 10, 180), (30, 10, 180))
    outputs = list(update(tracker, 0, blank, first))
    outputs.extend(update(tracker, 40, first, both))
    for t in (80, 120, 160):
        outputs.extend(update(tracker, t, both, both))
    results = finals(outputs)
    assert len(results) == 2
    assert {o.candidate_onset_monotonic_ns for o in results} == {0, 40 * MS}


def test_independent_candidates_cancel_and_finalize_separately():
    tracker = CandidateTracker(CandidateConfig())
    blank = scene()
    both = scene((10, 10, 180), (70, 10, 220))
    survivor = scene((70, 10, 220))
    outputs = list(update(tracker, 0, blank, both))
    outputs.extend(update(tracker, 40, both, survivor))
    outputs.extend(update(tracker, 80, survivor, survivor))
    assert len(finals(outputs)) == 1
    assert finals(outputs)[0].bounds.x == 70
    assert any(o.kind == "CANCELLED" and o.bounds.x == 10 for o in outputs)


def test_preexisting_moving_entity_and_its_disappearance_are_not_births():
    tracker = CandidateTracker(CandidateConfig())
    previous = scene((10, 10, 180))
    outputs = []
    for t, x in enumerate((12, 14, 16, 18, 20, 22)):
        current = scene((x, 10, 180))
        outputs.extend(update(tracker, t * 40, previous, current))
        previous = current
    outputs.extend(update(tracker, 240, previous, scene()))
    assert not any(o.kind in ("ACCUMULATING", "FINALIZED") for o in outputs)


def test_finalized_entity_can_move_after_rearm_without_duplicate():
    tracker = CandidateTracker(CandidateConfig())
    blank, previous = scene(), scene((10, 10, 180))
    outputs = list(update(tracker, 0, blank, previous))
    for t in (40, 80, 120, 160, 200):
        outputs.extend(update(tracker, t, previous, previous))
    assert tracker.is_armed
    for t, x in ((240, 18), (280, 26), (320, 34), (360, 42)):
        current = scene((x, 10, 180))
        outputs.extend(update(tracker, t, previous, current))
        previous = current
    assert len(finals(outputs)) == 1


def test_rearmed_region_replacement_reports_uncertainty_and_retains_static_identity():
    # A retired track must not silently consume the replacement's only changed
    # frame; a large appearance change is not proof of a second deployment.
    tracker = CandidateTracker(CandidateConfig())
    first, replacement = scene((10, 10, 100)), scene((10, 10, 230))
    initial = list(update(tracker, 0, scene(), first))
    for t in (40, 80, 120, 160, 200):
        initial.extend(update(tracker, t, first, first))
    original, = finals(initial)
    assert any(o.kind == "REARMED" for o in initial)
    changed = update(tracker, 240, first, replacement)
    cancelled, = [o for o in changed if o.kind == "CANCELLED"]
    assert cancelled.candidate_id != original.candidate_id
    assert cancelled.candidate_onset_monotonic_ns == 240 * MS
    assert cancelled.diagnostics["reason"] == "released_region_change"
    assert cancelled.diagnostics["ambiguity"]
    assert cancelled.event_confidence == 0
    assert np.all(cancelled.patch == 230)
    assert tracker.track_count == 1
    later = [o for t in (280, 320, 360) for o in update(tracker, t, replacement, replacement)]
    assert not any(o.kind in ("ACCUMULATING", "FINALIZED", "CANCELLED") for o in later)
    assert tracker.track_count == 1


def test_small_sampling_gap_does_not_count_unobserved_time():
    tracker = CandidateTracker(CandidateConfig(max_sampling_gap_ns=50 * MS, cancel_gap_ns=200 * MS))
    blank, unit = scene(), scene((10, 10, 180))
    outputs = list(update(tracker, 0, blank, unit))
    outputs.extend(update(tracker, 40, unit, unit))
    outputs.extend(update(tracker, 120, unit, unit))
    assert not finals(outputs)
    outputs.extend(update(tracker, 160, unit, unit))
    result, = finals(outputs)
    assert result.observed_evidence_ns == 80 * MS
    assert result.diagnostics["max_sampling_gap_ns"] == 80 * MS
    assert result.event_confidence < 1.0


def test_large_gap_cancels_track_and_never_finalizes_from_elapsed_gap():
    tracker = CandidateTracker(CandidateConfig())
    blank, unit = scene(), scene((10, 10, 180))
    outputs = list(update(tracker, 0, blank, unit))
    outputs.extend(update(tracker, 40, unit, unit))
    outputs.extend(update(tracker, 280, unit, unit))
    for t in (320, 360, 400):
        outputs.extend(update(tracker, t, unit, unit))
    assert not finals(outputs)
    assert any(o.kind == "CANCELLED" and o.diagnostics["reason"] == "sampling_gap" for o in outputs)


def test_recommended_window_finalizes_when_stability_is_insufficient_for_early_result():
    tracker = CandidateTracker(CandidateConfig(stable_duration_ns=200 * MS))
    blank, unit = scene(), scene((10, 10, 180))
    outputs = list(update(tracker, 0, blank, unit))
    for t in (40, 80):
        outputs.extend(update(tracker, t, unit, unit))
    assert not finals(outputs)
    result, = finals(update(tracker, 120, unit, unit))
    assert result.observed_evidence_ns == 120 * MS


def test_maximum_window_times_out_insufficient_observed_evidence():
    config = CandidateConfig(max_sampling_gap_ns=30 * MS, cancel_gap_ns=300 * MS)
    tracker = CandidateTracker(config)
    blank, unit = scene(), scene((10, 10, 180))
    outputs = list(update(tracker, 0, blank, unit))
    for t in (40, 80, 120, 160, 200, 240):
        outputs.extend(update(tracker, t, unit, unit))
    assert not finals(outputs)
    assert any(o.kind == "CANCELLED" and o.diagnostics["reason"] == "maximum_window" for o in outputs)


def test_two_tracks_competing_for_one_patch_cancel_with_ambiguity():
    tracker = CandidateTracker(CandidateConfig(association_radius_px=24))
    blank = scene()
    both = scene((10, 10, 180), (30, 10, 180))
    merged = scene((20, 10, 180))
    outputs = list(update(tracker, 0, blank, both))
    outputs.extend(update(tracker, 40, both, merged))
    outputs.extend(update(tracker, 80, merged, merged))
    assert not finals(outputs)
    assert any(o.diagnostics.get("ambiguity") for o in outputs)


def test_disappearing_lookalike_does_not_steal_stationary_survivor():
    tracker = CandidateTracker(CandidateConfig(association_radius_px=32))
    both = scene((10, 10, 180), (30, 10, 180))
    survivor = scene((30, 10, 180))
    outputs = list(update(tracker, 0, scene(), both))
    outputs.extend(update(tracker, 40, both, survivor))
    outputs.extend(update(tracker, 80, survivor, survivor))
    result, = finals(outputs)
    assert result.bounds.x == 30
    assert any(o.kind == "CANCELLED" and o.bounds.x == 10 for o in outputs)


def test_tolerated_appearance_change_keeps_nearer_independent_identity():
    tracker = CandidateTracker(CandidateConfig(association_radius_px=32))
    both = scene((10, 10, 180), (30, 10, 180))
    changed = scene((10, 10, 185), (30, 10, 180))
    outputs = list(update(tracker, 0, scene(), both))
    for t in (40, 80, 120):
        outputs.extend(update(tracker, t, both if t == 40 else changed, changed))
    assert {o.bounds.x for o in finals(outputs)} == {10, 30}
    assert not any(o.kind == "CANCELLED" for o in outputs)


def test_two_same_appearance_tracks_moving_together_use_alternative_matches():
    tracker = CandidateTracker(CandidateConfig())
    both = scene((10, 10, 180), (30, 10, 180))
    moved = scene((24, 10, 180), (44, 10, 180))
    outputs = list(update(tracker, 0, scene(), both))
    outputs.extend(update(tracker, 40, both, moved))
    outputs.extend(update(tracker, 80, moved, moved))
    assert {o.bounds.x for o in finals(outputs)} == {24, 44}
    assert len({o.candidate_id for o in finals(outputs)}) == 2
    assert not any(o.kind == "CANCELLED" for o in outputs)


def test_failed_assignment_branch_does_not_prune_valid_later_relocation():
    tracker = CandidateTracker(CandidateConfig(appearance_rmse=10, association_radius_px=6))
    blank = np.zeros((12, 20), dtype=np.uint8)
    initial = blank.copy()
    initial[4:8, 0:4] = [50, 90, 140, 40]
    initial[4:8, 6:10] = [50, 100, 150, 50]
    current = blank.copy()
    current[4:8, 0:10] = [50, 100, 150, 50, 100, 150, 50, 80, 130, 30]
    outputs = list(update(tracker, 0, blank, initial))
    first_id = next(o.candidate_id for o in outputs if o.bounds.x == 0)
    second_id = next(o.candidate_id for o in outputs if o.bounds.x == 6)
    for t in (40, 80, 120):
        outputs.extend(update(tracker, t, initial if t == 40 else current, current))
    assert {o.candidate_id: o.bounds.x for o in finals(outputs)} == {first_id: 6, second_id: 0}
    assert not any(o.kind == "CANCELLED" for o in outputs)


def test_association_search_budget_reports_ambiguity_instead_of_evidence_loss():
    tracker = CandidateTracker(CandidateConfig(max_association_steps=2, association_radius_px=32))
    both = scene((70, 2, 220), (10, 10, 180), (30, 10, 180))
    update(tracker, 0, scene(), both)
    outputs = update(tracker, 40, both, both)
    cancelled = [o for o in outputs if o.kind == "CANCELLED"]
    assert len(cancelled) == 2
    assert all(o.diagnostics["reason"] == "association_budget" for o in cancelled)
    assert all(o.diagnostics["ambiguity"] for o in cancelled)
    assert all(o.diagnostics["association_budget_exhausted"] for o in cancelled)
    assert all(o.event_confidence == 0 for o in cancelled)
    independent, = [o for o in outputs if o.bounds.x == 70]
    assert independent.kind == "ACCUMULATING"
    assert not independent.diagnostics["ambiguity"]


def test_equal_minimum_recommended_maximum_window_allows_success_at_deadline():
    tracker = CandidateTracker(CandidateConfig(
        recommended_window_ns=80 * MS, maximum_window_ns=80 * MS,
    ))
    unit = scene((10, 10, 180))
    outputs = list(update(tracker, 0, scene(), unit))
    outputs.extend(update(tracker, 40, unit, unit))
    outputs.extend(update(tracker, 80, unit, unit))
    result, = finals(outputs)
    assert result.captured_at_monotonic_ns == 80 * MS
    assert result.observed_evidence_ns == 80 * MS
    assert not any(o.kind == "CANCELLED" for o in outputs)


def test_touching_birth_component_preserves_unresolved_multiplicity_diagnostic():
    tracker = CandidateTracker(CandidateConfig())
    touching = scene((10, 10, 180), (16, 10, 180))
    outputs = list(update(tracker, 0, scene(), touching))
    outputs.extend(update(tracker, 40, touching, touching))
    outputs.extend(update(tracker, 80, touching, touching))
    assert len(finals(outputs)) == 1
    assert all(o.diagnostics["proposal_basis"] == "single_connected_component" for o in outputs)
    assert all(o.diagnostics["multiplicity"] == "unresolved" for o in outputs)


def test_new_birth_moves_while_accumulating_without_resetting_onset():
    tracker = CandidateTracker(CandidateConfig())
    previous = scene((10, 10, 180))
    outputs = list(update(tracker, 0, scene(), previous))
    for t, x in ((40, 14), (80, 18), (120, 22)):
        current = scene((x, 10, 180))
        outputs.extend(update(tracker, t, previous, current))
        previous = current
    result, = finals(outputs)
    assert result.candidate_onset_monotonic_ns == 0
    assert result.bounds.x == 18


def test_birth_discovered_after_sampling_gap_is_suppressed():
    tracker = CandidateTracker(CandidateConfig())
    blank, unit = scene(), scene((10, 10, 180))
    update(tracker, 0, blank, blank)
    outputs = list(update(tracker, 160, blank, unit))
    for t in (200, 240, 280):
        outputs.extend(update(tracker, t, unit, unit))
    assert not finals(outputs)
    assert any(o.diagnostics["reason"] == "sampling_gap_birth" for o in outputs)


def test_small_attack_speckles_and_full_frame_flash_do_not_start_candidates():
    tracker = CandidateTracker(CandidateConfig())
    blank = scene()
    speckles = blank.copy()
    speckles[10, 10] = 255
    flash = np.full_like(blank, 255)
    assert update(tracker, 0, blank, speckles) == ()
    assert update(tracker, 40, speckles, blank) == ()
    assert update(tracker, 80, blank, flash) == ()


def test_changed_roi_shape_is_rejected_without_poisoning_valid_state():
    tracker = CandidateTracker(CandidateConfig())
    blank, unit = scene(), scene((10, 10, 180))
    update(tracker, 0, blank, unit)
    wrong = np.zeros((5, 5), dtype=np.uint8)
    with pytest.raises(ValueError, match="shape"):
        tracker.update(40 * MS, change_evidence(wrong, wrong, None))
    assert len(finals(update(tracker, 80, unit, unit))) == 1


def test_capacity_is_bounded_and_reports_untracked_regions():
    tracker = CandidateTracker(CandidateConfig(max_tracks=1))
    outputs = update(tracker, 0, scene(), scene((10, 10, 180), (70, 10, 200)))
    assert tracker.track_count == 1
    assert any(o.kind == "SUPPRESSED" and o.diagnostics["reason"] == "capacity" for o in outputs)


@pytest.mark.parametrize("timestamp", [-1, 0, 39 * MS])
def test_negative_or_stale_capture_time_rejected_without_advancing_state(timestamp):
    tracker = CandidateTracker(CandidateConfig())
    blank, unit = scene(), scene((10, 10, 180))
    update(tracker, 40, blank, unit)
    with pytest.raises(ValueError, match="captured_at_ns"):
        tracker.update(timestamp, change_evidence(unit, unit, None))
    assert len(finals(update(tracker, 120, unit, unit))) == 1


def test_immutable_outcomes_preserve_readonly_patch_and_configuration():
    config = CandidateConfig()
    tracker = CandidateTracker(config)
    unit = scene((10, 10, 180))
    outcome, = update(tracker, 0, scene(), unit)
    unit[:] = 0
    assert np.all(outcome.patch == 180)
    with pytest.raises(ValueError):
        outcome.patch.setflags(write=True)
    with pytest.raises(TypeError):
        outcome.diagnostics["reason"] = "changed"
    with pytest.raises(FrozenInstanceError):
        config.max_tracks = 999


@pytest.mark.parametrize("changes", [
    {"minimum_window_ns": 200 * MS}, {"onset_confirmation_ns": 100 * MS},
    {"max_tracks": 0}, {"max_sampling_gap_ns": 300 * MS},
    {"appearance_rmse": float("nan")}, {"min_component_pixels": 0},
    {"max_association_steps": 0},
])
def test_invalid_config_rejected(changes):
    with pytest.raises((ValueError, TypeError)):
        replace(CandidateConfig(), **changes)
