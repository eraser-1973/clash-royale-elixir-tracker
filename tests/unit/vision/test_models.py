from dataclasses import FrozenInstanceError

import numpy as np
import pytest

from cr_elixir_tracker.vision.models import (
    CandidateEvidence,
    FramePacket,
    RecognitionResult,
    VisionOutput,
)


def test_frame_packet_owns_contiguous_read_only_pixels() -> None:
    source = np.arange(8 * 8 * 3, dtype=np.uint8).reshape(8, 8, 3)[:, ::-1]
    original = source.copy()

    frame = FramePacket.create("f-1", None, None, 100, 1, source, "fixed-v1")

    assert frame.image.flags.c_contiguous
    assert not frame.image.flags.writeable
    assert np.array_equal(frame.image, original)
    source[:] = 0
    assert np.array_equal(frame.image, original)
    with pytest.raises(ValueError):
        frame.image[0, 0, 0] = 255
    with pytest.raises(ValueError):
        frame.image.setflags(write=True)
    with pytest.raises(ValueError):
        frame.image.view().setflags(write=True)
    with pytest.raises(FrozenInstanceError):
        frame.frame_id = "changed"


@pytest.mark.parametrize(
    "image",
    [np.zeros((8, 8), dtype=np.uint8), np.zeros((8, 8, 3), dtype=np.float32)],
)
def test_frame_packet_rejects_non_bgr_uint8_image(image: np.ndarray) -> None:
    with pytest.raises(ValueError):
        FramePacket.create("f-1", None, None, 100, 1, image, "fixed-v1")


def test_candidate_evidence_keeps_capture_lineage_and_duration() -> None:
    candidate = CandidateEvidence(
        candidate_id="c-1", frame_id="f-3", session_id="s-1", generation=2,
        source_sequence=3, profile_id="fixed-v1",
        first_observed_at_monotonic_ns=100, candidate_onset_monotonic_ns=120,
        last_evidence_captured_at_monotonic_ns=180,
        captured_at_monotonic_ns=200, evidence_duration_ns=60,
        lifecycle_outcome="FINALIZED", event_confidence=0.8,
        diagnostics={"component": {"box": [1, 2, 3, 4]}},
    )

    assert candidate.evidence_duration_ns == 60
    assert candidate.session_id == "s-1"
    assert candidate.source_sequence == 3
    assert candidate.profile_id == "fixed-v1"
    with pytest.raises(TypeError):
        candidate.diagnostics["other"] = 1
    with pytest.raises(TypeError):
        candidate.diagnostics["component"]["box"] = (0, 0, 0, 0)
    assert candidate.diagnostics["component"]["box"] == (1, 2, 3, 4)


def test_recognition_result_preserves_unknown_card_and_top_matches() -> None:
    scores = [["card-a", 0.7], ["card-b", 0.6]]
    result = RecognitionResult(None, 0.3, scores, 0.1, {"reason": "ambiguous"})
    scores[0][1] = 0.0

    assert result.predicted_card_id is None
    assert result.top_scores == (("card-a", 0.7), ("card-b", 0.6))
    with pytest.raises(FrozenInstanceError):
        result.card_confidence = 1.0


def test_vision_output_keeps_independent_scores_and_timestamps() -> None:
    output = VisionOutput(
        frame_id="f-3", candidate_id="c-1", session_id="s-1", generation=2,
        source_sequence=3, profile_id="fixed-v1",
        first_observed_at_monotonic_ns=100, candidate_onset_monotonic_ns=120,
        estimated_play_at_monotonic_ns=90,
        last_evidence_captured_at_monotonic_ns=180,
        captured_at_monotonic_ns=200, emitted_at_monotonic_ns=210,
        evidence_duration_ns=60, lifecycle_outcome="FINALIZED",
        predicted_card_id=None, event_confidence=0.8, card_confidence=0.2,
        combined_confidence=0.4, top_scores=(("card-a", 0.7),),
        diagnostics={"gap_ns": 20},
    )

    assert output.event_confidence == 0.8
    assert output.card_confidence == 0.2
    assert output.combined_confidence == 0.4
    assert output.estimated_play_at_monotonic_ns == 90
    assert output.emitted_at_monotonic_ns == 210
    with pytest.raises(TypeError):
        output.diagnostics["gap_ns"] = 0


@pytest.mark.parametrize("field,value", [
    ("event_confidence", -0.01), ("card_confidence", 1.01),
    ("combined_confidence", float("nan")),
    ("captured_at_monotonic_ns", 170),
    ("emitted_at_monotonic_ns", 190),
    ("evidence_duration_ns", 50),
])
def test_vision_output_rejects_invalid_score_or_time(field: str, value: object) -> None:
    fields = dict(
        frame_id="f-3", candidate_id="c-1", session_id=None, generation=None,
        source_sequence=3, profile_id="fixed-v1",
        first_observed_at_monotonic_ns=100, candidate_onset_monotonic_ns=120,
        estimated_play_at_monotonic_ns=115,
        last_evidence_captured_at_monotonic_ns=180,
        captured_at_monotonic_ns=200, emitted_at_monotonic_ns=210,
        evidence_duration_ns=60, lifecycle_outcome="FINALIZED",
        predicted_card_id=None, event_confidence=0.8, card_confidence=0.2,
        combined_confidence=0.4, top_scores=(), diagnostics={},
    )
    fields[field] = value
    with pytest.raises((TypeError, ValueError)):
        VisionOutput(**fields)
