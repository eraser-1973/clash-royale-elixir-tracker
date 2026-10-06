"""Independent synthetic annotations exercise real offline Vision orchestration."""

from dataclasses import replace

import pytest

from cr_elixir_tracker.replay.frame_replay import FrameReplay, GroundTruthPlay


def test_short_sequence_detects_two_plays_without_duplicate(golden_sequence):
    result = golden_sequence.run()
    finalized = [o for o in result.outputs if o.lifecycle_outcome == "FINALIZED"]
    assert [o.predicted_card_id for o in finalized] == ["card_01", "card_02"]
    assert result.duplicate_count == 0
    assert result.baseline_metrics.event_recall == 1.0
    assert result.baseline_metrics.card_recognition_accuracy == 1.0
    assert result.baseline_metrics.duplicate_rate == 0.0
    assert result.baseline_metrics.unknown_rate == 0.0
    assert result.baseline_metrics.matched_count == 2
    assert result.baseline_metrics.finalized_count == 2
    assert result.onset_to_emitted_ns == (85_000_000, 85_000_000)
    assert [(o.lifecycle_outcome, o.predicted_card_id, o.candidate_onset_monotonic_ns,
             o.captured_at_monotonic_ns) for o in result.outputs] == [
        ("FINALIZED", "card_01", 40_000_000, 120_000_000),
        ("FINALIZED", "card_02", 280_000_000, 360_000_000)]
    assert [{name: getattr(o, name) for name in expected} for o, expected in
            zip(result.outputs, golden_sequence.manifest["expected_outputs"], strict=True)
            ] == golden_sequence.manifest["expected_outputs"]


def test_replay_semantics_repeat_without_mutating_frames(golden_sequence):
    before = [f.image.tobytes() for f in golden_sequence.frames]
    a, b = golden_sequence.run(), golden_sequence.run()
    def semantics(outputs):
        return tuple(replace(o, diagnostics={k: v for k, v in o.diagnostics.items()
                     if k != "stage_durations_ns"}) for o in outputs)
    assert semantics(a.outputs) == semantics(b.outputs)
    assert before == [f.image.tobytes() for f in golden_sequence.frames]
    assert all(not f.image.flags.writeable for f in golden_sequence.frames)
    assert a.baseline_metrics == b.baseline_metrics
    assert len(a.per_frame_processing_ns) == 14
    assert all(t > 0 for t in a.per_frame_processing_ns)
    assert a.processed_fps > 0
    assert a.metadata["frame_geometry"] == (1280, 720)
    assert a.metadata["roi_geometry"] == (80, 80, 1120, 560)
    assert a.metadata["profile_ref"] == golden_sequence.manifest["hashes"]["profile"]
    assert a.metadata["numpy_version"]
    assert a.metadata["opencv_version"]
    assert a.metadata["cpu"]


def test_missing_annotations_do_not_invent_accuracy(golden_sequence):
    result = golden_sequence.run(annotations=None)
    assert result.duplicate_count is None
    assert result.baseline_metrics.event_recall is None
    assert result.baseline_metrics.card_recognition_accuracy is None
    assert result.baseline_metrics.duplicate_rate is None
    assert result.baseline_metrics.unknown_rate == 0.0


@pytest.mark.parametrize("replacement", ["card_08", None])
def test_wrong_or_unknown_card_still_matches_event(golden_sequence, replacement):
    annotations = (GroundTruthPlay("independent-1", 40_000_000, "card_08"),
                   GroundTruthPlay("independent-2", 280_000_000, "card_02"))
    if replacement is None:
        result = golden_sequence.run(annotations=annotations, minimum_score=0.9999999,
                                     minimum_margin=1.9)
        assert result.baseline_metrics.unknown_rate == 1.0
        assert result.baseline_metrics.card_recognition_accuracy == 0.0
    else:
        result = golden_sequence.run(annotations=annotations)
        assert result.baseline_metrics.card_recognition_accuracy == 0.5
    assert result.baseline_metrics.event_recall == 1.0
    assert result.duplicate_count == 0


def test_overlapping_windows_keep_both_feasible_event_matches(golden_sequence):
    # First output is eligible for both annotations; nearest-first loses GT 0ms.
    annotations = (GroundTruthPlay("early", 0, "card_01"),
                   GroundTruthPlay("late", 50_000_000, "card_02"))
    result = golden_sequence.run(annotations=annotations, tolerance_ns=240_000_000)
    assert result.baseline_metrics.matched_count == 2
    assert result.baseline_metrics.event_recall == 1.0


def test_duplicate_is_separate_from_unrelated_false_positive(golden_sequence):
    annotations = (GroundTruthPlay("one", 40_000_000, "card_01"),)
    duplicate = golden_sequence.run(annotations=annotations, tolerance_ns=250_000_000)
    assert duplicate.duplicate_count == 1
    assert duplicate.baseline_metrics.duplicate_rate == 0.5  # / finalized outputs
    assert duplicate.baseline_metrics.false_positive_count == 0
    unrelated = golden_sequence.run(annotations=annotations)
    assert unrelated.duplicate_count == 0
    assert unrelated.baseline_metrics.false_positive_count == 1


def test_gaps_are_recorded_even_without_output_at_gap(golden_sequence):
    frames = tuple(replace(f, source_sequence=f.source_sequence + (2 if i >= 5 else 0))
                   for i, f in enumerate(golden_sequence.frames))
    result = golden_sequence.run(frames=frames)
    assert result.dropped_source_sequence_count == 2
    assert result.source_sequence_gaps == ((4, 7, 2),)
    assert result.baseline_metrics.event_recall == 1.0


@pytest.mark.parametrize("bad", ["time", "sequence", "session"])
def test_unordered_or_mixed_context_is_rejected(golden_sequence, bad):
    frames = list(golden_sequence.frames)
    if bad == "time":
        frames[1] = replace(frames[1], captured_at_monotonic_ns=0)
    elif bad == "sequence":
        frames[1] = replace(frames[1], source_sequence=0)
    else:
        frames[1] = replace(frames[1], session_id="other", generation=1)
    with pytest.raises(ValueError):
        golden_sequence.run(frames=frames)


def test_empty_replay_exposes_unavailable_denominators(golden_sequence):
    result = golden_sequence.run(frames=())
    assert result.outputs == ()
    assert result.processed_fps is None
    assert result.baseline_metrics.event_recall == 0.0
    assert result.baseline_metrics.card_recognition_accuracy is None
    assert result.baseline_metrics.unknown_rate is None


def test_cancelled_outputs_do_not_enter_recognition_denominator(golden_sequence):
    frames = tuple(replace(f, image=golden_sequence.frames[0].image) if 2 <= i <= 6 else f
                   for i, f in enumerate(golden_sequence.frames))
    result = golden_sequence.run(frames=frames)
    assert [o.lifecycle_outcome for o in result.outputs] == ["CANCELLED", "FINALIZED"]
    assert result.outputs[0].top_scores == ()
    assert result.baseline_metrics.finalized_count == 1
    assert result.baseline_metrics.unknown_count == 0
    assert result.baseline_metrics.unknown_rate == 0.0
    assert result.baseline_metrics.event_recall == 0.5


@pytest.mark.parametrize("resource", ["npz", "profile", "config", "template_manifest", "template"])
def test_golden_loader_rejects_changed_resources(golden_loader, tmp_path, resource):
    import json
    import shutil
    from pathlib import Path
    root = Path(__file__).parent / "vision"
    shutil.copyfile(root / "short-sequence.npz", tmp_path / "short-sequence.npz")
    manifest = json.loads((root / "short-sequence-manifest.json").read_text(encoding="utf-8"))
    if resource == "npz":
        with (tmp_path / "short-sequence.npz").open("ab") as stream:
            stream.write(b"changed")
    elif resource == "template":
        manifest["template_manifest"]["cards"][0]["templates"][0]["sha256"] = "0" * 64
        # Keep manifest hash valid: verify the PNG bytes independently too.
        from hashlib import sha256
        manifest["hashes"]["template_manifest"] = sha256(json.dumps(
            manifest["template_manifest"], sort_keys=True, separators=(",", ":")
        ).encode()).hexdigest()
    else:
        manifest["hashes"][resource] = "0" * 64
    (tmp_path / "short-sequence-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="hash|SHA-256"):
        golden_loader(tmp_path)


@pytest.mark.parametrize("tolerance", [-1, True, 1.5])
def test_bad_matching_tolerance_is_rejected(tolerance):
    with pytest.raises(ValueError):
        FrameReplay(tolerance_ns=tolerance)
