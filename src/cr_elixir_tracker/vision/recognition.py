"""Verified, fixed-deck template recognition for a single candidate patch.

``top_scores`` and per-template diagnostics are normalized correlation
qualities, not probabilities. Detection and acceptance remain outside Vision.
"""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
from math import isfinite
from pathlib import Path, PurePosixPath

import cv2
import numpy as np

from cr_elixir_tracker.vision.models import RecognitionResult


_METHODS = {
    "TM_CCOEFF_NORMED": cv2.TM_CCOEFF_NORMED,
    "TM_CCORR_NORMED": cv2.TM_CCORR_NORMED,
}
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _size(value: object) -> tuple[int, int]:
    if not isinstance(value, Mapping) or set(value) != {"width", "height"}:
        raise ValueError("canonical_size needs width and height")
    width, height = value["width"], value["height"]
    if type(width) is not int or type(height) is not int or width < 8 or height < 8:
        raise ValueError("canonical_size dimensions must be integers >= 8")
    return width, height


def _path(value: object) -> str:
    if (type(value) is not str or not value or "\\" in value or ":" in value
            or value.startswith("/") or value.endswith("/")
            or any(part in ("", ".", "..") for part in value.split("/"))
            or PurePosixPath(value).suffix.lower() != ".png"):
        raise ValueError("template path must be a relative PNG path without traversal")
    return value


def _digest(value: object) -> str:
    if (type(value) is not str or len(value) != 64
            or any(char not in "0123456789abcdef" for char in value)):
        raise ValueError("template SHA-256 must be lowercase hexadecimal")
    return value


def _gray(image: np.ndarray, name: str) -> np.ndarray:
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.size == 0:
        raise ValueError(f"{name} must be nonempty uint8 grayscale or BGR")
    if image.ndim == 2:
        return image
    if image.ndim == 3 and image.shape[2] == 3:
        return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    raise ValueError(f"{name} must be HxW grayscale or HxWx3 BGR")


def _normalize(image: np.ndarray, size: tuple[int, int], name: str) -> np.ndarray:
    gray = _gray(image, name)
    interpolation = cv2.INTER_AREA if gray.shape[1] > size[0] or gray.shape[0] > size[1] else cv2.INTER_LINEAR
    normalized = cv2.resize(gray, size, interpolation=interpolation)
    return np.ascontiguousarray(normalized)


def _permyriad(value: float, low: float, high: float) -> int:
    """Piecewise linear ramp: 0 below low, 10000 above high."""
    return min(10_000, max(0, round(10_000 * (value - low) / (high - low))))


class TemplateRecognizer:
    """Consume a versioned manifest and encoded PNG bytes supplied by a caller.

    The caller may obtain bytes from a frozen AssetStore reference. This core
    still checks every manifest hash and decoded image before using it.
    """

    def __init__(
        self, manifest: Mapping[str, object], assets: Mapping[str, bytes], *,
        minimum_score: float = 0.70, minimum_margin: float = 0.08,
    ) -> None:
        if not isinstance(manifest, Mapping) or not isinstance(assets, Mapping):
            raise TypeError("manifest and assets must be mappings")
        if (type(manifest.get("schema_version")) is not int
                or manifest["schema_version"] != 1
                or type(manifest.get("config_version")) is not str
                or not manifest["config_version"].strip()):
            raise ValueError("manifest needs supported schema and config versions")
        self.size = _size(manifest.get("canonical_size"))
        self.method_name = manifest.get("match_method")
        if type(self.method_name) is not str or self.method_name not in _METHODS:
            raise ValueError("unsupported template matching method")
        self.method = _METHODS[self.method_name]
        for name, value, upper in (
            ("minimum_score", minimum_score, 1),
            ("minimum_margin", minimum_margin, 2),
        ):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not isfinite(value) or not 0 <= value < upper):
                raise ValueError(f"{name} must be finite and in [0, {upper})")
        self.minimum_score = float(minimum_score)
        self.minimum_margin = float(minimum_margin)
        cards = manifest.get("cards")
        if not isinstance(cards, (tuple, list)):
            raise ValueError("cards must be a sequence")
        for card in cards:
            if not isinstance(card, Mapping):
                raise ValueError("card entry must be a mapping")
            if type(card.get("enabled")) is not bool:
                raise ValueError("card enabled must be a boolean")
        enabled = [card for card in cards if card["enabled"]]
        if len(enabled) != 8:
            raise ValueError("manifest requires exactly eight enabled card IDs")
        ids = [card.get("card_id") for card in enabled]
        if (any(type(card_id) is not str or not card_id.strip() for card_id in ids)
                or len(set(ids)) != 8):
            raise ValueError("eight enabled card IDs must be unique and nonempty")
        templates = []
        seen_paths = set()
        for card in enabled:
            card_id = card["card_id"]
            entries = card.get("templates")
            if not isinstance(entries, (tuple, list)) or not entries:
                raise ValueError(f"{card_id} needs at least one verified template")
            for entry in entries:
                if not isinstance(entry, Mapping):
                    raise ValueError("template entry must be a mapping")
                path = _path(entry.get("path"))
                digest = _digest(entry.get("sha256"))
                if path in seen_paths:
                    raise ValueError("template paths must be unique")
                seen_paths.add(path)
                encoded = assets.get(path)
                if type(encoded) is not bytes:
                    raise ValueError(f"missing template asset: {path}")
                if sha256(encoded).hexdigest() != digest:
                    raise ValueError(f"template SHA-256 mismatch: {path}")
                if not encoded.startswith(_PNG_SIGNATURE):
                    raise ValueError(f"template must be PNG: {path}")
                decoded = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
                if decoded is None:
                    raise ValueError(f"corrupt template image: {path}")
                if decoded.shape[:2] != (self.size[1], self.size[0]):
                    raise ValueError(f"template canonical_size mismatch: {path}")
                normalized = _normalize(decoded, self.size, "template")
                if float(np.std(normalized)) < 8:
                    raise ValueError(f"constant or low-quality template: {path}")
                templates.append((card_id, path, normalized))
        self._card_ids = tuple(sorted(ids))
        self._templates = tuple(sorted(templates, key=lambda item: (item[0], item[1])))

    def template_images(self):
        """Return verified pixels detached from the classifier's internal arrays."""
        return tuple((card, path, pixels.copy()) for card, path, pixels in self._templates)

    @classmethod
    def load(
        cls, manifest: Mapping[str, object], asset_root: str | Path, *,
        minimum_score: float = 0.70, minimum_margin: float = 0.08,
    ) -> TemplateRecognizer:
        """Read manifest-named files beneath a nonsymlink asset root."""
        root = Path(asset_root)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("asset_root must be a real directory")
        resolved_root = root.resolve(strict=True)
        if not isinstance(manifest, Mapping) or not isinstance(manifest.get("cards"), (tuple, list)):
            raise ValueError("manifest cards must be a sequence")
        assets = {}
        for card in manifest["cards"]:
            if not isinstance(card, Mapping) or card.get("enabled") is not True:
                continue
            entries = card.get("templates")
            if not isinstance(entries, (tuple, list)):
                raise ValueError("templates must be a sequence")
            for entry in entries:
                if not isinstance(entry, Mapping):
                    raise ValueError("template entry must be a mapping")
                relative = _path(entry.get("path"))
                candidate = resolved_root.joinpath(*relative.split("/"))
                if any(part.is_symlink() for part in (candidate, *candidate.parents) if part != resolved_root and resolved_root in part.parents):
                    raise ValueError("template path cannot cross a symlink")
                resolved = candidate.resolve(strict=True)
                if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
                    raise ValueError("template path must stay inside asset_root")
                assets[relative] = resolved.read_bytes()
        return cls(manifest, assets, minimum_score=minimum_score,
                   minimum_margin=minimum_margin)

    def recognize(self, candidate_patch: np.ndarray) -> RecognitionResult:
        gray = _gray(candidate_patch, "candidate_patch")
        # A tiny/flat patch has no trustworthy normalized correlation.
        if (gray.shape[0] < max(8, self.size[1] // 2)
                or gray.shape[1] < max(8, self.size[0] // 2)):
            return RecognitionResult(None, 0.0, (), 0.0,
                                     {"reason": "insufficient_patch_quality"})
        normalized = _normalize(gray, self.size, "candidate_patch")
        contrast = float(np.std(normalized))
        quality = _permyriad(contrast, 8, 32)
        if quality == 0:
            return RecognitionResult(None, 0.0, (), 0.0,
                                     {"reason": "insufficient_patch_quality",
                                      "contrast": contrast})
        by_card = {card_id: float("-inf") for card_id in self._card_ids}
        template_scores = []
        for card_id, path, template in self._templates:
            score = float(cv2.matchTemplate(normalized, template, self.method)[0, 0])
            if not isfinite(score):
                return RecognitionResult(None, 0.0, (), 0.0,
                                         {"reason": "nonfinite_match_score"})
            template_scores.append((card_id, path, score))
            by_card[card_id] = max(by_card[card_id], score)
        ranking = tuple(sorted(by_card.items(), key=lambda item: (-item[1], item[0])))
        top1, top2 = ranking[0][1], ranking[1][1]
        margin = max(0.0, top1 - top2)
        accepted = top1 >= self.minimum_score and margin >= self.minimum_margin
        if accepted:
            score_part = _permyriad(top1, self.minimum_score, 1)
            margin_part = _permyriad(margin, self.minimum_margin, 2)
            confidence = (5000 * score_part + 3000 * margin_part + 2000 * quality + 5000) // 10000
        else:
            confidence = 0
        return RecognitionResult(
            ranking[0][0] if accepted else None, confidence / 10_000,
            ranking, margin,
            {"template_scores": tuple(template_scores),
             "patch_quality_permyriad": quality,
             "reason": "accepted" if accepted else "below_score_or_margin"},
        )
