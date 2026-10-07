"""Contracts for deterministic image normalization and local change evidence."""

from dataclasses import FrozenInstanceError
from pathlib import Path

import cv2
import numpy as np
import pytest

from cr_elixir_tracker.vision.preprocess import PreprocessedRoi, change_evidence, preprocess_roi


GOLDEN = Path(__file__).resolve().parents[2] / "golden" / "vision"
CONFIG = {"gray": True, "blur_kernel": 3, "clahe_clip_x100": 200}


def test_preprocess_matches_independent_golden() -> None:
    source = cv2.imdecode(
        np.frombuffer((GOLDEN / "preprocess-input.png").read_bytes(), np.uint8),
        cv2.IMREAD_COLOR,
    )
    expected = cv2.imdecode(
        np.frombuffer((GOLDEN / "preprocess-expected.png").read_bytes(), np.uint8),
        cv2.IMREAD_GRAYSCALE,
    )
    assert source is not None and expected is not None

    actual = preprocess_roi(source, CONFIG)

    assert np.array_equal(actual.gray, expected)
    assert np.array_equal(actual.edges, cv2.Canny(expected, 50, 150))


def test_preprocess_detaches_and_freezes_pixels_without_mutating_source() -> None:
    source = np.arange(5 * 5 * 3, dtype=np.uint8).reshape(5, 5, 3)
    original = source.copy()
    result = preprocess_roi(source, CONFIG)
    gray_before = result.gray.copy()
    source[:] = 0

    assert np.array_equal(result.gray, gray_before)
    assert np.array_equal(original, np.arange(75, dtype=np.uint8).reshape(5, 5, 3))
    for pixels in (result.gray, result.edges):
        with pytest.raises(ValueError):
            pixels.setflags(write=True)
    with pytest.raises(FrozenInstanceError):
        result.gray = source


@pytest.mark.parametrize("config", [
    {"gray": False, "blur_kernel": 3, "clahe_clip_x100": 200},
    {"gray": True, "blur_kernel": 2, "clahe_clip_x100": 200},
    {"gray": True, "blur_kernel": 3, "clahe_clip_x100": 0},
    {"gray": True, "blur_kernel": 3, "clahe_clip_x100": 200, "edge_low": 200, "edge_high": 100},
    {"gray": True, "blur_kernel": 3, "clahe_clip_x100": 200, "clahe_tile_grid": (0, 8)},
])
def test_preprocess_rejects_invalid_parameters(config) -> None:
    with pytest.raises((TypeError, ValueError)):
        preprocess_roi(np.zeros((4, 4, 3), dtype=np.uint8), config)


def test_preprocess_rejects_non_bgr_uint8_roi() -> None:
    with pytest.raises(ValueError, match="BGR uint8"):
        preprocess_roi(np.zeros((4, 4), dtype=np.uint8), CONFIG)


def test_change_evidence_reports_masked_components_and_magnitudes() -> None:
    previous = np.zeros((4, 6), dtype=np.uint8)
    current = previous.copy()
    current[0, 0:2] = [30, 50]
    current[2, 3] = 100
    current[3, 5] = 200  # ignored by the eligibility mask
    mask = np.ones((4, 6), dtype=bool)
    mask[3, 5] = False

    evidence = change_evidence(previous, current, mask, threshold=20)

    assert evidence.changed_pixel_count == 3
    assert evidence.eligible_pixel_count == 23
    assert evidence.changed_ratio == pytest.approx(3 / 23)
    assert evidence.mean_magnitude == pytest.approx(180 / 23)
    assert [(c.x, c.y, c.width, c.height, c.pixel_count, c.mean_magnitude)
            for c in evidence.components] == [
                (0, 0, 2, 1, 2, 40.0), (3, 2, 1, 1, 1, 100.0),
            ]
    assert evidence.difference[3, 5] == 0
    assert not evidence.changed_mask[3, 5]
    with pytest.raises(ValueError):
        evidence.changed_mask.setflags(write=True)
    assert np.array_equal(evidence.previous_gray, previous)
    assert np.array_equal(evidence.current_gray, current)
    current[:] = 0
    mask[:] = False
    assert evidence.current_gray[2, 3] == 100
    with pytest.raises(ValueError):
        evidence.current_gray.setflags(write=True)


def test_change_evidence_uses_strict_threshold_and_accepts_preprocessed_inputs() -> None:
    previous = PreprocessedRoi(np.zeros((3, 3), dtype=np.uint8), np.zeros((3, 3), dtype=np.uint8))
    current = PreprocessedRoi(np.full((3, 3), 20, dtype=np.uint8), np.zeros((3, 3), dtype=np.uint8))

    evidence = change_evidence(previous, current, None, threshold=20)

    assert evidence.changed_pixel_count == 0
    assert evidence.components == ()
    assert evidence.mean_magnitude == 20


def test_many_component_magnitudes_do_not_rescan_all_labels_per_component(monkeypatch) -> None:
    # Reintroducing difference[labels == label] must exceed this scan budget.
    # Keep the actual OpenCV labelling and pixels; only count ndarray comparisons
    # to make the complexity regression independent of machine timing.
    full_roi_scans = []

    class CountedLabels(np.ndarray):
        def __eq__(self, other):
            full_roi_scans.append(self.size)
            return super().__eq__(other)

    connected = cv2.connectedComponentsWithStats

    def counted_connected(*args, **kwargs):
        count, labels, stats, centroids = connected(*args, **kwargs)
        return count, labels.view(CountedLabels), stats, centroids

    monkeypatch.setattr(cv2, "connectedComponentsWithStats", counted_connected)
    previous = np.zeros((128, 128), dtype=np.uint8)
    current = previous.copy()
    current[::8, ::8] = 40
    current[4::8, 4::8] = 80
    evidence = change_evidence(previous, current, None)

    assert len(evidence.components) == 512
    assert sum(c.pixel_count for c in evidence.components) == 512
    assert sorted(c.mean_magnitude for c in evidence.components) == [40.0] * 256 + [80.0] * 256
    assert sum(full_roi_scans) <= 2 * current.size


def test_change_evidence_rejects_invalid_shapes_mask_and_threshold() -> None:
    image = np.zeros((3, 3), dtype=np.uint8)
    with pytest.raises(ValueError):
        change_evidence(image, image[:2], None)
    with pytest.raises(ValueError):
        change_evidence(image, image, np.ones((2, 3), dtype=bool))
    with pytest.raises(ValueError):
        change_evidence(image, image, np.zeros((3, 3), dtype=bool))
    with pytest.raises((TypeError, ValueError)):
        change_evidence(image, image, None, threshold=True)
