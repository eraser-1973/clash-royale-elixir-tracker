"""Deterministic ROI normalization and frame-pair change diagnostics.

These diagnostics describe pixel changes. Interpreting a game event requires
later spatial and temporal tracking; a changed pixel is not a play event.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

import cv2
import numpy as np


def _readonly_copy(image: np.ndarray) -> np.ndarray:
    # Immutable bytes own the pixels, so setflags(write=True) cannot reopen them.
    return np.frombuffer(image.tobytes(order="C"), dtype=image.dtype).reshape(image.shape)


def _gray_image(image: np.ndarray, name: str) -> None:
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
            or image.ndim != 2 or 0 in image.shape):
        raise ValueError(f"{name} must be a non-empty grayscale uint8 array")


def _bounded_int(value: object, name: str, minimum: int, maximum: int) -> int:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


@dataclass(frozen=True, slots=True)
class PreprocessedRoi:
    """Owned, read-only normalized grayscale and Canny edge pixels."""

    gray: np.ndarray
    edges: np.ndarray

    def __post_init__(self) -> None:
        _gray_image(self.gray, "gray")
        _gray_image(self.edges, "edges")
        if self.gray.shape != self.edges.shape:
            raise ValueError("gray and edges must have the same shape")
        object.__setattr__(self, "gray", _readonly_copy(self.gray))
        object.__setattr__(self, "edges", _readonly_copy(self.edges))


@dataclass(frozen=True, slots=True)
class ChangeComponent:
    """Eight-connected changed-pixel region in ROI-local coordinates."""

    x: int
    y: int
    width: int
    height: int
    pixel_count: int
    mean_magnitude: float


@dataclass(frozen=True, slots=True)
class ChangeEvidence:
    """A stateless description of masked pixel differences between two ROIs.

    The mean magnitude averages absolute differences over eligible pixels,
    including unchanged ones. Snapshots retain appearance for later tracking.
    """

    previous_gray: np.ndarray
    current_gray: np.ndarray
    difference: np.ndarray
    changed_mask: np.ndarray
    eligible_pixel_count: int
    changed_pixel_count: int
    changed_ratio: float
    mean_magnitude: float
    components: tuple[ChangeComponent, ...]

    def __post_init__(self) -> None:
        for name in ("previous_gray", "current_gray", "difference"):
            image = getattr(self, name)
            _gray_image(image, name)
            object.__setattr__(self, name, _readonly_copy(image))
        mask = self.changed_mask
        if not isinstance(mask, np.ndarray) or mask.dtype != np.bool_ or mask.shape != self.difference.shape:
            raise ValueError("changed_mask must be a matching boolean array")
        if self.previous_gray.shape != self.difference.shape or self.current_gray.shape != self.difference.shape:
            raise ValueError("evidence image shapes must match")
        object.__setattr__(self, "changed_mask", _readonly_copy(mask))


def preprocess_roi(image: np.ndarray, config: Mapping[str, object]) -> PreprocessedRoi:
    """Convert BGR ROI to grayscale, blur, CLAHE-normalize, then find edges.

    Required config: gray=True, odd blur_kernel, positive clahe_clip_x100.
    Optional explicit defaults: clahe_tile_grid=(8, 8), edge_low=50,
    edge_high=150. The clip limit equals clahe_clip_x100 / 100.
    """
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
            or image.ndim != 3 or image.shape[2] != 3 or 0 in image.shape[:2]):
        raise ValueError("image must be a non-empty HxWx3 BGR uint8 array")
    if not isinstance(config, Mapping):
        raise TypeError("config must be a mapping")
    allowed = {"gray", "blur_kernel", "clahe_clip_x100", "clahe_tile_grid", "edge_low", "edge_high"}
    unknown = set(config) - allowed
    if unknown:
        raise ValueError(f"unknown preprocessing parameters: {sorted(unknown)}")
    if config.get("gray") is not True:
        raise ValueError("gray must be True")
    kernel = _bounded_int(config.get("blur_kernel"), "blur_kernel", 1, 255)
    if kernel % 2 != 1:
        raise ValueError("blur_kernel must be odd")
    clip_x100 = _bounded_int(config.get("clahe_clip_x100"), "clahe_clip_x100", 1, 100_000)
    grid = config.get("clahe_tile_grid", (8, 8))
    if not isinstance(grid, (tuple, list)) or len(grid) != 2:
        raise ValueError("clahe_tile_grid must have two positive integers")
    tiles = tuple(_bounded_int(value, "clahe_tile_grid", 1, 255) for value in grid)
    low = _bounded_int(config.get("edge_low", 50), "edge_low", 0, 255)
    high = _bounded_int(config.get("edge_high", 150), "edge_high", 0, 255)
    if high < low:
        raise ValueError("edge_high must be at least edge_low")

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (kernel, kernel), 0)
    normalized = cv2.createCLAHE(clipLimit=clip_x100 / 100, tileGridSize=tiles).apply(blurred)
    edges = cv2.Canny(normalized, low, high)
    return PreprocessedRoi(normalized, edges)


def change_evidence(
    previous: PreprocessedRoi | np.ndarray,
    current: PreprocessedRoi | np.ndarray,
    mask: np.ndarray | None,
    *,
    threshold: int = 20,
) -> ChangeEvidence:
    """Describe absolute grayscale differences inside an eligibility mask.

    Pixels with magnitude strictly greater than threshold count as changed.
    None includes every pixel. A mask uses True/nonzero for eligible pixels.
    Connected components use eight-neighbor connectivity.
    """
    previous_gray = previous.gray if isinstance(previous, PreprocessedRoi) else previous
    current_gray = current.gray if isinstance(current, PreprocessedRoi) else current
    _gray_image(previous_gray, "previous")
    _gray_image(current_gray, "current")
    if previous_gray.shape != current_gray.shape:
        raise ValueError("previous and current shapes must match")
    limit = _bounded_int(threshold, "threshold", 0, 255)
    if mask is None:
        eligible = np.ones(previous_gray.shape, dtype=bool)
    else:
        if (not isinstance(mask, np.ndarray) or mask.shape != previous_gray.shape
                or mask.dtype not in (np.bool_, np.uint8)):
            raise ValueError("mask must be a matching boolean or uint8 array")
        eligible = mask.astype(bool)
    eligible_count = int(np.count_nonzero(eligible))
    if eligible_count == 0:
        raise ValueError("mask must include at least one pixel")

    difference = cv2.absdiff(previous_gray, current_gray)
    difference[~eligible] = 0
    changed = (difference > limit) & eligible
    count = int(np.count_nonzero(changed))
    component_count, labels, stats, _ = cv2.connectedComponentsWithStats(
        changed.astype(np.uint8), connectivity=8,
    )
    # One label-indexed reduction keeps magnitude work O(pixels + components),
    # including dense speckles that the tracker will later reject by size.
    magnitude_sums = (np.bincount(labels.ravel(), weights=difference.ravel(),
                                  minlength=component_count)
                      if component_count > 1 else ())
    components = tuple(
        ChangeComponent(
            int(stats[label, cv2.CC_STAT_LEFT]), int(stats[label, cv2.CC_STAT_TOP]),
            int(stats[label, cv2.CC_STAT_WIDTH]), int(stats[label, cv2.CC_STAT_HEIGHT]),
            int(stats[label, cv2.CC_STAT_AREA]),
            float(magnitude_sums[label] / stats[label, cv2.CC_STAT_AREA]),
        )
        for label in range(1, component_count)
    )
    return ChangeEvidence(
        previous_gray, current_gray, difference, changed,
        eligible_count, count, count / eligible_count,
        float(np.sum(difference, dtype=np.uint64) / eligible_count), components,
    )
