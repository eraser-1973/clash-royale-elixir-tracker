"""Synthetic end-to-end orchestration checks, not real-match accuracy claims."""

from dataclasses import FrozenInstanceError, replace
from hashlib import sha256

import cv2
import numpy as np
import pytest

from cr_elixir_tracker.vision.candidates import CandidateConfig
from cr_elixir_tracker.vision.models import FramePacket
from cr_elixir_tracker.vision.pipeline import PipelineConfig, VisionPipeline
from cr_elixir_tracker.vision.profiles import Rect, VisionProfile
from cr_elixir_tracker.vision.recognition import TemplateRecognizer


MS = 1_000_000


@pytest.fixture
def setup():
    patches = [np.random.default_rng(i + 81).integers(40, 230, (12, 12), dtype=np.uint8)
               for i in range(8)]
    assets, cards = {}, []
    for i, patch in enumerate(patches):
        path = f"card_{i}.png"
        encoded = cv2.imencode(".png", patch)[1].tobytes()
        assets[path] = encoded
        cards.append({"card_id": f"card_{i}", "enabled": True,
                      "templates": [{"path": path, "sha256": sha256(encoded).hexdigest()}]})
    manifest = {"schema_version": 1, "config_version": "synthetic-v1",
                "canonical_size": {"width": 12, "height": 12},
                "match_method": "TM_CCOEFF_NORMED", "cards": cards}
    profile = VisionProfile("fixed", 100, 68, {"arena_event": Rect(2, 2, 96, 64)},
                            "templates-v1")
    config = PipelineConfig(
        preprocess={"gray": True, "blur_kernel": 1, "clahe_clip_x100": 200,
                    "clahe_tile_grid": (1, 1)},
        config_ref="frozen-config-sha256", profile_ref="frozen-profile-sha256",
        template_resources={"card_0.png": {"sha256": cards[0]["templates"][0]["sha256"]}},
    )
    return profile, TemplateRecognizer(manifest, assets), config, patches


def frame(ms, *units, seq=None, session="session", generation=3, profile="fixed"):
    image = np.zeros((68, 100, 3), np.uint8)
    for x, y, patch in units:
        image[y + 2:y + 14, x + 2:x + 14] = np.repeat(patch[..., None], 3, axis=2)
    return FramePacket(f"frame-{ms}", session, generation, ms * MS,
                       ms // 40 if seq is None else seq, image, profile)


def run(pipeline, frames):
    return [output for item in frames for output in pipeline.process(item)]


def pipeline(setup, **changes):
    profile, recognizer, config, _ = setup
    return VisionPipeline(profile, recognizer, replace(config, **changes),
                          monotonic_ns=lambda: 10_000 * MS)


def test_pipeline_emits_one_output_with_separate_confidences(setup):
    patch = setup[3][0]
    result, = run(pipeline(setup), [frame(0), frame(40, (10, 10, patch)),
                                  frame(80, (10, 10, patch)), frame(120, (10, 10, patch)),
                                  frame(160, (10, 10, patch))])
    assert result.lifecycle_outcome == "FINALIZED"
    assert result.predicted_card_id == "card_0"
    assert result.event_confidence == 1
    assert 0 < result.card_confidence < 1
    event, card = round(result.event_confidence * 10000), round(result.card_confidence * 10000)
    assert result.combined_confidence == ((6000 * event + 4000 * card + 5000) // 10000) / 10000
    assert result.candidate_onset_monotonic_ns == 40 * MS
    assert result.first_observed_at_monotonic_ns == 40 * MS
    assert result.estimated_play_at_monotonic_ns == 40 * MS
    assert result.last_evidence_captured_at_monotonic_ns == 120 * MS
    assert result.evidence_duration_ns == 80 * MS
    assert result.emitted_at_monotonic_ns == 10_000 * MS
    assert result.frame_id == "frame-120"
    assert result.source_sequence == 3
    assert result.diagnostics["candidate_first_frame"]["frame_id"] == "frame-40"
    assert result.diagnostics["best_patch_frame"]["frame_id"] == "frame-40"
    assert result.diagnostics["observed_evidence_ns"] == 80 * MS
    assert result.diagnostics["profile_ref"] == "frozen-profile-sha256"
    assert result.diagnostics["config_ref"] == "frozen-config-sha256"
    assert result.diagnostics["template_manifest_ref"] == "templates-v1"
    assert result.diagnostics["template_resources"]["card_0.png"]["sha256"]
    assert result.diagnostics["confidence_formula_version"]
    assert set(result.diagnostics["stage_durations_ns"]) == {"preprocess", "change", "track", "recognize"}
    assert all(value >= 0 for value in result.diagnostics["stage_durations_ns"].values())
    assert result.diagnostics["bounds_roi"] == {"x": 10, "y": 10, "width": 12, "height": 12}
    assert result.diagnostics["bounds_frame"]["x"] == 12
    with pytest.raises(TypeError):
        result.diagnostics["config_ref"] = "changed"


def test_first_frame_is_baseline_and_moving_preexisting_entity_is_not_birth(setup):
    patch = setup[3][0]
    assert run(pipeline(setup), [frame(t, (10 + t // 40, 10, patch))
                                for t in (0, 40, 80, 120, 160, 200)]) == []


def test_unknown_keeps_event_confidence_without_known_argmax(setup):
    patch = np.full((12, 12), 180, np.uint8)
    result, = run(pipeline(setup), [frame(0), *[frame(t, (10, 10, patch)) for t in (40, 80, 120)]])
    assert result.predicted_card_id is None
    assert result.event_confidence == result.combined_confidence == 1
    assert result.card_confidence == 0


def test_unknown_with_top_scores_does_not_promote_best_card(setup):
    patch = np.random.default_rng(1000).integers(40, 230, (12, 12), dtype=np.uint8)
    result, = run(pipeline(setup), [frame(0), *[frame(t, (10, 10, patch)) for t in (40, 80, 120)]])
    assert result.top_scores
    assert result.predicted_card_id is None
    assert result.combined_confidence == result.event_confidence == 1


def test_cancelled_candidate_has_no_forced_recognition(setup):
    patch = setup[3][0]
    result, = run(pipeline(setup), [frame(0), frame(40, (10, 10, patch)),
                                  frame(80), frame(120), frame(160)])
    assert result.lifecycle_outcome == "CANCELLED"
    assert result.predicted_card_id is None
    assert result.top_scores == ()
    assert result.card_confidence == 0
    assert result.diagnostics["recognition"]["reason"] == "not_finalized"
    assert result.diagnostics["stage_durations_ns"]["recognize"] == 0


def test_same_card_birth_after_rearm_and_simultaneous_births_are_independent(setup):
    patch = setup[3][0]
    p = pipeline(setup)
    results = run(p, [frame(0), *[frame(t, (10, 10, patch), (60, 10, patch)) for t in (40, 80, 120)],
                      frame(160), frame(200), frame(240),
                      *[frame(t, (10, 10, patch)) for t in (280, 320, 360)]])
    assert len(results) == 3
    assert len({r.candidate_id for r in results}) == 3
    assert {r.predicted_card_id for r in results} == {"card_0"}
    assert sorted(r.candidate_onset_monotonic_ns for r in results) == [40 * MS, 40 * MS, 280 * MS]
    assert p.retained_patch_count == 0


def test_visible_finalized_entity_rearms_and_moves_without_duplicate(setup):
    patch = setup[3][0]
    results = run(pipeline(setup), [frame(0), *[frame(t, (10, 10, patch)) for t in (40, 80, 120, 160, 200, 240)],
                                  frame(280, (14, 10, patch)), frame(320, (18, 10, patch))])
    assert len(results) == 1


def test_rearmed_card_replacement_reaches_public_output_as_uncertainty(setup):
    # Replacing card_0 with a persistent card_1 texture must leave an observable
    # diagnosis, even when the next frames are static and have no components.
    first, replacement = setup[3][:2]
    p = pipeline(setup)
    initial = run(p, [frame(0), *[frame(t, (10, 10, first))
                                for t in (40, 80, 120, 160, 200, 240)]])
    original, = initial
    assert original.predicted_card_id == "card_0"
    changed = p.process(frame(280, (10, 10, replacement)))
    result, = changed
    assert result.lifecycle_outcome == "CANCELLED"
    assert result.candidate_id != original.candidate_id
    assert result.predicted_card_id is None
    assert result.event_confidence == result.card_confidence == result.combined_confidence == 0
    assert result.top_scores == ()
    assert result.candidate_onset_monotonic_ns == 280 * MS
    assert result.diagnostics["candidate"]["reason"] == "released_region_change"
    assert result.diagnostics["candidate"]["ambiguity"]
    assert result.diagnostics["candidate_first_frame"]["frame_id"] == "frame-280"
    assert result.diagnostics["bounds_roi"] == {"x": 10, "y": 10, "width": 12, "height": 12}
    assert result.diagnostics["recognition"]["reason"] == "not_finalized"
    assert result.diagnostics["stage_durations_ns"]["recognize"] == 0
    assert run(p, [frame(t, (10, 10, replacement)) for t in (320, 360, 400)]) == []
    assert p.retained_patch_count == 0


def test_small_gap_excludes_unobserved_duration_and_records_sequence_loss(setup):
    patch = setup[3][0]
    config = CandidateConfig(max_sampling_gap_ns=50 * MS, cancel_gap_ns=200 * MS)
    result, = run(pipeline(setup, candidates=config), [frame(0), frame(40, (10, 10, patch)),
                    frame(80, (10, 10, patch)), frame(160, (10, 10, patch)), frame(200, (10, 10, patch))])
    assert result.diagnostics["observed_evidence_ns"] == 80 * MS
    assert result.evidence_duration_ns == 160 * MS
    assert result.diagnostics["candidate"]["max_sampling_gap_ns"] == 80 * MS
    assert result.diagnostics["candidate_source_sequence_gaps"] == 1
    assert result.event_confidence == .625


def test_large_gap_cancels_and_does_not_duplicate_visible_object(setup):
    patch = setup[3][0]
    p = pipeline(setup)
    result, = run(p, [frame(0), frame(40, (10, 10, patch)), frame(80, (10, 10, patch)),
                     *[frame(t, (10, 10, patch)) for t in (320, 360, 400, 440, 480)]])
    assert result.lifecycle_outcome == "CANCELLED"
    assert result.diagnostics["candidate"]["reason"] == "sampling_gap"
    assert result.diagnostics["observed_evidence_ns"] == 40 * MS
    assert p.retained_patch_count == 0


def test_birth_seen_across_gap_stays_suppressed(setup):
    patch = setup[3][0]
    assert run(pipeline(setup), [frame(0), *[frame(t, (10, 10, patch)) for t in (240, 280, 320, 360)]]) == []


def test_best_raw_patch_is_later_quality_view_with_correct_lineage(setup):
    patch = setup[3][0]
    p = pipeline(setup, candidates=CandidateConfig(appearance_rmse=100, stable_rmse=100))
    result, = run(p, [frame(0), frame(40, (10, 10, np.full((12, 12), 180, np.uint8))),
                     frame(80, (10, 10, patch)), frame(120, (10, 10, patch))])
    assert result.predicted_card_id == "card_0"
    assert result.diagnostics["best_patch_frame"]["frame_id"] == "frame-80"
    assert result.diagnostics["candidate_first_frame"]["frame_id"] == "frame-40"
    assert result.diagnostics["best_patch_quality"]["contrast"] > 0
    assert p.retained_patch_count == 0


@pytest.mark.parametrize("bad", [
    {"seq": 0}, {"session": "other"}, {"generation": 4}, {"profile": "other"},
])
def test_invalid_context_is_rejected_without_corrupting_state(setup, bad):
    patch = setup[3][0]
    p = pipeline(setup)
    p.process(frame(0))
    p.process(frame(40, (10, 10, patch)))
    with pytest.raises(ValueError):
        p.process(frame(80, (10, 10, patch), **bad))
    assert p.process(frame(80, (10, 10, patch))) == ()
    result, = p.process(frame(120, (10, 10, patch)))
    assert result.lifecycle_outcome == "FINALIZED"


def test_stale_time_and_wrong_shape_are_rejected_before_advancing(setup):
    p = pipeline(setup)
    p.process(frame(0))
    with pytest.raises(ValueError):
        p.process(frame(0, seq=1))
    malformed = FramePacket("wrong-shape", "session", 3, 40 * MS, 1,
                            np.zeros((4, 4, 3), np.uint8), "fixed")
    with pytest.raises(ValueError):
        p.process(malformed)
    assert p.process(frame(40)) == ()


def test_config_is_detached_and_validated(setup):
    data = {"gray": True, "blur_kernel": 1, "clahe_clip_x100": 200, "clahe_tile_grid": [1, 1]}
    resources = {"asset": {"hash": "original"}}
    config = replace(setup[2], preprocess=data, template_resources=resources)
    data["blur_kernel"] = 2
    resources["asset"]["hash"] = "changed"
    assert config.preprocess["blur_kernel"] == 1
    assert config.template_resources["asset"]["hash"] == "original"
    with pytest.raises(FrozenInstanceError):
        config.card_weight_permyriad = 0
    with pytest.raises(TypeError):
        config.preprocess["gray"] = False


@pytest.mark.parametrize("changes", [
    {"event_weight_permyriad": True}, {"card_weight_permyriad": -1},
    {"event_weight_permyriad": 6001}, {"card_weight_permyriad": 4000.0},
    {"change_threshold": 256}, {"preprocess": {"gray": True, "blur_kernel": 2, "clahe_clip_x100": 200}},
    {"config_ref": ""}, {"roi_name": ""}, {"candidates": {}},
])
def test_invalid_config_is_rejected_at_construction(setup, changes):
    with pytest.raises((TypeError, ValueError)):
        replace(setup[2], **changes)


def test_semantic_outputs_are_deterministic_and_inputs_untouched(setup):
    patch = setup[3][0]
    frames = [frame(0), *[frame(t, (10, 10, patch)) for t in (40, 80, 120)]]
    before = [f.image.copy() for f in frames]
    a, b = run(pipeline(setup), frames), run(pipeline(setup), frames)
    for left, right in zip(a, b, strict=True):
        semantic_a = {key: value for key, value in left.diagnostics.items() if key != "stage_durations_ns"}
        semantic_b = {key: value for key, value in right.diagnostics.items() if key != "stage_durations_ns"}
        assert replace(left, diagnostics=semantic_a) == replace(right, diagnostics=semantic_b)
    assert a
    for f, copy in zip(frames, before, strict=True):
        assert np.array_equal(f.image, copy)


def test_patch_storage_is_bounded_and_released_for_terminal_candidates(setup):
    patch = setup[3][0]
    p = pipeline(setup, candidates=CandidateConfig(max_tracks=1))
    p.process(frame(0))
    assert p.process(frame(40, (10, 10, patch), (60, 10, patch))) == ()
    assert p.retained_patch_count == 1
    p.process(frame(80))
    p.process(frame(120))
    assert p.retained_patch_count == 0


def test_profile_masks_exclude_births_and_clip_to_roi(setup):
    profile, recognizer, config, patches = setup
    profile = replace(profile, masks={"overlay": Rect(0, 0, 26, 30)})
    p = VisionPipeline(profile, recognizer, config, monotonic_ns=lambda: 10_000 * MS)
    results = run(p, [frame(0), *[frame(t, (10, 10, patches[0]), (60, 10, patches[1]))
                                for t in (40, 80, 120)]])
    result, = results
    assert result.predicted_card_id == "card_1"
    assert result.diagnostics["bounds_roi"]["x"] == 60


@pytest.mark.parametrize("event_weight, card_weight", [(10000, 0), (0, 10000)])
def test_zero_weight_boundary_preserves_independent_scores(setup, event_weight, card_weight):
    patch = setup[3][0]
    result, = run(pipeline(setup, event_weight_permyriad=event_weight,
                          card_weight_permyriad=card_weight),
                  [frame(0), *[frame(t, (10, 10, patch)) for t in (40, 80, 120)]])
    assert result.event_confidence == 1
    assert 0 < result.card_confidence < 1
    assert result.combined_confidence == (result.event_confidence if event_weight else result.card_confidence)


def test_all_masked_roi_and_missing_roi_fail_before_processing(setup):
    profile, recognizer, config, _ = setup
    with pytest.raises(ValueError):
        VisionPipeline(replace(profile, masks={"all": Rect(0, 0, 100, 68)}), recognizer, config)
    with pytest.raises(ValueError):
        VisionPipeline(profile, recognizer, replace(config, roi_name="missing"))
