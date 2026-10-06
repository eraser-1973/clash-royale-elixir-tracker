"""Fixed pixel geometry for a single captured window profile."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

import numpy as np

from .models import FramePacket


def _positive_int(value: int, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")
    if value <= 0:
        raise ValueError(f"{name} must be positive")


@dataclass(frozen=True, slots=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        for name in ("x", "y", "width", "height"):
            value = getattr(self, name)
            if type(value) is not int:
                raise TypeError(f"{name} must be an integer")
        if self.x < 0 or self.y < 0:
            raise ValueError("rectangle origin must be non-negative")
        _positive_int(self.width, "width")
        _positive_int(self.height, "height")


def _regions(value: Mapping[str, Rect], width: int, height: int, name: str) -> Mapping[str, Rect]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a mapping")
    result = {}
    for key, rect in value.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"{name} names must be non-empty strings")
        if not isinstance(rect, Rect):
            raise TypeError(f"{name}[{key}] must be a Rect")
        if rect.x + rect.width > width or rect.y + rect.height > height:
            raise ValueError(f"{name}[{key}] is outside frame")
        result[key] = rect
    return MappingProxyType(result)


@dataclass(frozen=True, slots=True)
class VisionProfile:
    profile_id: str
    frame_width: int
    frame_height: int
    rois: Mapping[str, Rect]
    template_manifest_ref: str
    masks: Mapping[str, Rect] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.profile_id, str) or not self.profile_id.strip():
            raise ValueError("profile_id must be a non-empty string")
        if not isinstance(self.template_manifest_ref, str) or not self.template_manifest_ref.strip():
            raise ValueError("template_manifest_ref must be a non-empty string")
        _positive_int(self.frame_width, "frame_width")
        _positive_int(self.frame_height, "frame_height")
        object.__setattr__(self, "rois", _regions(self.rois, self.frame_width, self.frame_height, "rois"))
        object.__setattr__(self, "masks", _regions(self.masks, self.frame_width, self.frame_height, "masks"))

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, object]) -> VisionProfile:
        if not isinstance(mapping, Mapping):
            raise TypeError("profile must be a mapping")

        def read_rects(name: str) -> dict[str, Rect]:
            values = mapping.get(name, {})
            if not isinstance(values, Mapping):
                raise TypeError(f"{name} must be a mapping")
            result = {}
            for key, value in values.items():
                if not isinstance(value, Mapping):
                    raise TypeError(f"{name}[{key}] must be a rectangle mapping")
                result[key] = Rect(value["x"], value["y"], value["width"], value["height"])
            return result

        return cls(mapping["profile_id"], mapping["frame_width"], mapping["frame_height"],
                   read_rects("rois"), mapping["template_manifest_ref"], read_rects("masks"))

    def validate_frame(self, frame: FramePacket | np.ndarray) -> None:
        if isinstance(frame, FramePacket):
            if frame.profile_id != self.profile_id:
                raise ValueError("frame profile_id does not match profile")
            image = frame.image
        else:
            image = frame
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
                or image.shape != (self.frame_height, self.frame_width, 3)):
            raise ValueError("frame must exactly match fixed HxWx3 BGR uint8 profile")

    def crop(self, frame: FramePacket | np.ndarray, roi_name: str) -> np.ndarray:
        self.validate_frame(frame)
        rect = self.rois[roi_name]
        image = frame.image if isinstance(frame, FramePacket) else frame
        crop = image[rect.y:rect.y + rect.height, rect.x:rect.x + rect.width, :]
        crop.setflags(write=False)
        return crop
