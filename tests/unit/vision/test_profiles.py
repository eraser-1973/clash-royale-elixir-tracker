from dataclasses import FrozenInstanceError

import numpy as np
import pytest

from cr_elixir_tracker.vision.models import FramePacket
from cr_elixir_tracker.vision.profiles import Rect, VisionProfile


def frame(image: np.ndarray, profile_id: str = "fixed-v1") -> FramePacket:
    return FramePacket.create("frame-1", None, None, 100, 1, image, profile_id)


def test_profile_rejects_roi_outside_fixed_frame() -> None:
    with pytest.raises(ValueError, match="outside frame"):
        VisionProfile("fixed-v1", 1280, 720,
                      {"arena_event": Rect(1200, 650, 200, 100)}, "templates-v1")


@pytest.mark.parametrize("coordinates", [(-1, 0, 1, 1), (0, -1, 1, 1),
                                           (0, 0, 0, 1), (0, 0, 1, -1)])
def test_rect_rejects_negative_origin_or_nonpositive_size(coordinates: tuple[int, ...]) -> None:
    with pytest.raises(ValueError):
        Rect(*coordinates)


def test_rect_rejects_noninteger_coordinates() -> None:
    with pytest.raises(TypeError):
        Rect(True, 0, 1, 1)


def test_profile_accepts_edge_touching_rois_and_masks() -> None:
    profile = VisionProfile("fixed-v1", 4, 3,
                            {"arena_event": Rect(2, 1, 2, 2), "timer": Rect(0, 0, 1, 1)},
                            "templates-v1", masks={"ignore_effect": Rect(3, 2, 1, 1)})
    assert profile.rois["arena_event"] == Rect(2, 1, 2, 2)
    assert profile.masks["ignore_effect"] == Rect(3, 2, 1, 1)


def test_profile_rejects_mask_outside_fixed_frame() -> None:
    with pytest.raises(ValueError, match="outside frame"):
        VisionProfile("fixed-v1", 4, 3, {"arena_event": Rect(0, 0, 2, 2)},
                      "templates-v1", masks={"ignore": Rect(3, 2, 2, 1)})


def test_from_mapping_snapshots_mutable_regions() -> None:
    source = {
        "profile_id": "fixed-v1", "frame_width": 4, "frame_height": 3,
        "rois": {"arena_event": {"x": 1, "y": 1, "width": 2, "height": 2},
                 "timer": {"x": 0, "y": 0, "width": 1, "height": 1}},
        "masks": {"ignore_effect": {"x": 3, "y": 0, "width": 1, "height": 1}},
        "template_manifest_ref": "templates-v1",
    }
    profile = VisionProfile.from_mapping(source)
    source["rois"]["arena_event"]["x"] = 0
    source["masks"].clear()

    assert profile.rois["arena_event"] == Rect(1, 1, 2, 2)
    assert profile.masks["ignore_effect"] == Rect(3, 0, 1, 1)
    with pytest.raises(TypeError):
        profile.rois["timer"] = Rect(0, 0, 2, 2)
    with pytest.raises(FrozenInstanceError):
        profile.frame_width = 8


@pytest.mark.parametrize("shape,dtype", [((3, 5, 3), np.uint8), ((4, 4, 3), np.uint8),
                                         ((3, 4, 1), np.uint8), ((3, 4, 4), np.uint8),
                                         ((3, 4, 3), np.float32)])
def test_validate_frame_rejects_mismatched_shape_or_dtype(shape, dtype) -> None:
    profile = VisionProfile("fixed-v1", 4, 3, {"arena_event": Rect(1, 1, 2, 2)},
                            "templates-v1")
    with pytest.raises(ValueError):
        profile.validate_frame(np.zeros(shape, dtype=dtype))


def test_validate_frame_rejects_wrong_profile_id() -> None:
    profile = VisionProfile("fixed-v1", 4, 3, {"arena_event": Rect(1, 1, 2, 2)},
                            "templates-v1")
    with pytest.raises(ValueError, match="profile_id"):
        profile.validate_frame(frame(np.zeros((3, 4, 3), dtype=np.uint8), "other"))


def test_crop_returns_read_only_view_of_exact_coordinates() -> None:
    profile = VisionProfile("fixed-v1", 4, 3, {"arena_event": Rect(1, 1, 2, 2)},
                            "templates-v1")
    image = np.arange(3 * 4 * 3, dtype=np.uint8).reshape(3, 4, 3)
    packet = frame(image)

    crop = profile.crop(packet, "arena_event")

    assert crop.shape == (2, 2, 3)
    assert np.array_equal(crop, image[1:3, 1:3])
    assert np.shares_memory(crop, packet.image)
    assert not crop.flags.writeable
    with pytest.raises(ValueError):
        crop[0, 0, 0] = 255
    assert np.array_equal(image, np.arange(36, dtype=np.uint8).reshape(3, 4, 3))


def test_crop_rejects_unknown_region() -> None:
    profile = VisionProfile("fixed-v1", 4, 3, {"arena_event": Rect(1, 1, 2, 2)},
                            "templates-v1")
    with pytest.raises(KeyError):
        profile.crop(frame(np.zeros((3, 4, 3), dtype=np.uint8)), "other")


def test_crop_array_returns_read_only_view_without_changing_source() -> None:
    profile = VisionProfile("fixed-v1", 4, 3, {"arena_event": Rect(1, 1, 2, 2)},
                            "templates-v1")
    image = np.arange(36, dtype=np.uint8).reshape(3, 4, 3)
    original = image.copy()

    crop = profile.crop(image, "arena_event")

    assert np.array_equal(crop, original[1:3, 1:3])
    assert np.shares_memory(crop, image)
    assert not crop.flags.writeable
    assert image.flags.writeable
    assert np.array_equal(image, original)
