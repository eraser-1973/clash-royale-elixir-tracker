"""Validate curated patches, without training or publishing assets.

Usage: python -m tools.vision.validate_dataset DATASET/manifest.json
Canonical roles are TemplateSource=train, Validation=tune, Heldout=test.
If Heldout influences tuning, promote its entire match/session to Validation
and collect a new independent Heldout before reporting evaluation results.
Coverage checks apply to the declared corpus, not separately to each split.
The report lists actual split/card/kind coverage; absent Heldout classes support
no card accuracy claim. This tool reports no performance metrics.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path, PurePosixPath

import cv2
import numpy as np
import yaml

from cr_elixir_tracker.config import canonical_hash
from cr_elixir_tracker.vision.profiles import VisionProfile


SPLIT_ROLES = {"TemplateSource": "train", "Validation": "tune", "Heldout": "test"}
NEGATIVE_LABELS = frozenset({"no-play", "effects", "moving-units", "tower-attacks",
                             "UI-animation", "similar-activity"})


@dataclass(frozen=True)
class ValidationReport:
    error_codes: tuple[str, ...]
    errors: tuple[str, ...]
    coverage: dict[str, dict] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return not self.error_codes


def read_document(path: str | Path) -> dict:
    """Read JSON or safe YAML; extensions are explicit, no guessed format."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        value = json.loads(text)
    elif path.suffix.lower() in {".yaml", ".yml"}:
        value = yaml.safe_load(text)
    else:
        raise ValueError("document must be JSON or YAML")
    if not isinstance(value, dict):
        raise ValueError("document must be a mapping")
    return value


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _number(value: object) -> bool:
    return type(value) in (int, float) and isfinite(value) and value >= 0


def _digest(value: object) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def _image_path(value: object) -> bool:
    return (isinstance(value, str) and bool(value) and ":" not in value
            and "\\" not in value and not value.startswith("/")
            and all(p not in {"", ".", ".."} for p in value.split("/"))
            and PurePosixPath(value).suffix.lower() == ".png")


def _metadata_errors(manifest: Mapping, *, check_image_duplicates: bool = True) -> list[tuple[str, str]]:
    """Shared preflight so extraction rejects invalid labels before writing."""
    errors = []

    def error(code, detail):
        errors.append((code, detail))

    if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1
            or not _text(manifest.get("dataset_version"))):
        error("INVALID_VERSION", "schema_version=1 and dataset_version required")
    if manifest.get("split_roles") != SPLIT_ROLES:
        error("INVALID_SPLIT_ROLES", "declare TemplateSource=train, Validation=tune, Heldout=test")
    labels = manifest.get("card_labels")
    if (not isinstance(labels, list) or len(labels) != 8
            or not all(_text(label) for label in labels) or len(set(labels)) != 8):
        error("INVALID_CARD_LABELS", "declare exactly eight distinct configured card labels")
        labels = []
    try:
        profile = VisionProfile.from_mapping(manifest.get("profile"))
        profile_hash = canonical_hash(manifest["profile"])
    except (KeyError, TypeError, ValueError):
        profile, profile_hash = None, None
        error("INVALID_PROFILE", "profile must satisfy fixed VisionProfile geometry")
    if not _digest(manifest.get("profile_hash")) or manifest.get("profile_hash") != profile_hash:
        error("PROFILE_HASH_MISMATCH", "profile_hash must hash the complete embedded profile")
    for flag in ("heldout_used_for_tuning", "template_source_used_for_tuning"):
        if flag in manifest and type(manifest[flag]) is not bool:
            error("INVALID_TUNING_METADATA", flag)
        elif manifest.get(flag) is True:
            code = "HELDOUT_USED_FOR_TUNING" if flag.startswith("heldout") else "TEMPLATE_USED_FOR_TUNING"
            error(code, "promote reused data to Validation and replace independent Heldout")
    sources = {}
    raw_sources = manifest.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        error("INVALID_SOURCE", "nonempty sources required")
        raw_sources = []
    for source in raw_sources:
        if not isinstance(source, Mapping) or not _text(source.get("source_id")):
            error("INVALID_SOURCE", "source_id required")
            continue
        sid = source["source_id"]
        if (sid in sources or not _text(source.get("video_path"))
                or not _digest(source.get("video_sha256"))
                or not _text(source.get("annotation_path"))
                or not _digest(source.get("annotation_sha256"))):
            error("INVALID_SOURCE", f"{sid}: distinct ID, paths and encoded source hashes required")
        sources[sid] = source
        for key in ("fps", "frame_count"):
            if source.get(key) is not None and not _number(source[key]):
                error("INVALID_DECODE_METADATA", f"{sid}: {key}")
        if source.get("decode_backend") is not None and not _text(source["decode_backend"]):
            error("INVALID_DECODE_METADATA", f"{sid}: decode_backend")
    samples = manifest.get("samples")
    if not isinstance(samples, list) or not samples:
        error("INVALID_SAMPLES", "nonempty samples list required")
        samples = []
    coverage, negative_coverage = set(), set()
    seen_ids, seen_paths = set(), set()
    groups = {"match_id": {}, "session_id": {}, "image": {}, "frame": {}}
    for index, sample in enumerate(samples):
        if not isinstance(sample, Mapping):
            error("INVALID_SAMPLE", f"sample {index} must be a mapping")
            continue
        name = f"sample {index}"
        sample_id = sample.get("sample_id")
        if not _text(sample_id) or sample_id in seen_ids:
            error("DUPLICATE_OR_INVALID_SAMPLE_ID", name)
        else:
            seen_ids.add(sample_id)
        path = sample.get("path")
        if not _image_path(path):
            error("BAD_IMAGE_PATH", name)
        elif path in seen_paths:
            error("DUPLICATE_IMAGE_PATH", name)
        else:
            seen_paths.add(path)
        if not _digest(sample.get("sha256")):
            error("INVALID_IMAGE_HASH", name)
        if sample.get("profile_hash") != profile_hash:
            error("PROFILE_HASH_MISMATCH", name)
        roi = sample.get("roi")
        if not _text(roi) or profile is None or roi not in profile.rois:
            error("INVALID_ROI", name)
        kind, label = sample.get("kind"), sample.get("label")
        if kind == "positive" and _text(label) and label in labels:
            coverage.add(label)
        elif kind == "negative" and _text(label) and label in NEGATIVE_LABELS:
            negative_coverage.add(label)
        else:
            error("INVALID_LABEL", f"{name}: positive configured card or named negative required")
        split = sample.get("split")
        if not _text(split) or split not in SPLIT_ROLES.values():
            error("INVALID_SPLIT", name)
            split = "invalid"
        used = sample.get("used_for_tuning", False)
        if type(used) is not bool:
            error("INVALID_TUNING_METADATA", name)
        elif used and split in {"train", "test"}:
            error("HELDOUT_USED_FOR_TUNING" if split == "test" else "TEMPLATE_USED_FOR_TUNING", name)
        for key in ("match_id", "session_id"):
            group = sample.get(key)
            if not _text(group):
                error("INVALID_GROUP", f"{name}: {key} required")
            else:
                groups[key].setdefault(group, set()).add(split)
        sid, timestamp = sample.get("source_id"), sample.get("source_timestamp_ms")
        if not _text(sid) or sid not in sources:
            error("INVALID_SOURCE", name)
        if not _number(timestamp):
            error("INVALID_TIMESTAMP", name)
        elif _text(sid):
            source = sources.get(sid, {})
            fps, count = source.get("fps"), source.get("frame_count")
            if _number(fps) and fps > 0 and _number(count) and count > 0 and timestamp >= count * 1000 / fps:
                error("INVALID_TIMESTAMP", f"{name}: outside recorded video duration")
        for key in ("decoded_timestamp_ms", "decoded_frame_index"):
            value = sample.get(key)
            if value is not None and (not _number(value) or (key.endswith("index") and type(value) is not int)):
                error("INVALID_DECODE_METADATA", f"{name}: {key}")
        if "decoded_frame_shape" in sample and profile is not None:
            shape = sample["decoded_frame_shape"]
            if (not isinstance(shape, list) or any(type(v) is not int for v in shape)
                    or shape != [profile.frame_height, profile.frame_width, 3]):
                error("INVALID_DECODE_METADATA", f"{name}: decoded_frame_shape")
        if check_image_duplicates and _digest(sample.get("sha256")):
            groups["image"].setdefault(sample["sha256"], set()).add(split)
        if _text(sid) and _number(timestamp):
            # All crops of a source frame share context, regardless of ROI.
            # Always retain requested time when decode metadata is optional.
            # Typed decoded identities also catch different seeks resolving to
            # one frame without comparing a frame ordinal with milliseconds.
            source_hash = sources.get(sid, {}).get("video_sha256", sid)
            if not _digest(source_hash):
                source_hash = sid
            identities = [("requested_timestamp_ms", timestamp)]
            decoded_index = sample.get("decoded_frame_index")
            if type(decoded_index) is int and decoded_index >= 0:
                identities.append(("decoded_frame_index", decoded_index))
            decoded_timestamp = sample.get("decoded_timestamp_ms")
            if _number(decoded_timestamp):
                identities.append(("decoded_timestamp_ms", decoded_timestamp))
            for namespace, position in identities:
                groups["frame"].setdefault((source_hash, namespace, position), set()).add(split)
    if coverage != set(labels) or not labels:
        error("MISSING_CARD_COVERAGE", "every declared card needs a positive sample")
    if negative_coverage != NEGATIVE_LABELS:
        error("MISSING_NEGATIVE_COVERAGE", "all six negative activity labels required")
    for group, entries in groups.items():
        code = {"match_id": "MATCH_SPLIT_LEAKAGE", "session_id": "SESSION_SPLIT_LEAKAGE",
                "image": "IMAGE_SPLIT_LEAKAGE", "frame": "FRAME_SPLIT_LEAKAGE"}[group]
        for identity, splits in entries.items():
            if len(splits) > 1:
                error(code, f"{identity}: {sorted(splits)}")
    return errors


def validate_manifest(manifest: Mapping, asset_root: str | Path = ".") -> ValidationReport:
    """Validate metadata plus actual encoded PNG bytes beneath asset_root.

    Source videos need not remain present; their original hashes and decode
    provenance are recorded, while image bytes are always verified locally.
    """
    if not isinstance(manifest, Mapping):
        return ValidationReport(("INVALID_MANIFEST",), ("manifest must be a mapping",))
    errors = _metadata_errors(manifest)
    root = Path(asset_root)
    if not root.is_dir() or root.is_symlink():
        errors.append(("BAD_ASSET_ROOT", "asset_root must be a real directory"))
    else:
        root = root.resolve()
        try:
            profile = VisionProfile.from_mapping(manifest.get("profile"))
        except (KeyError, TypeError, ValueError):
            profile = None
        samples = manifest.get("samples", [])
        for sample in samples if isinstance(samples, list) else []:
            if not isinstance(sample, Mapping) or not _image_path(sample.get("path")):
                continue
            path = root.joinpath(*sample["path"].split("/"))
            if (not path.resolve().is_relative_to(root)
                    or any(p.is_symlink() for p in (path, *path.parents) if p != root)):
                errors.append(("BAD_IMAGE_PATH", sample["path"]))
                continue
            try:
                encoded = path.read_bytes()
            except OSError:
                errors.append(("MISSING_IMAGE", sample["path"]))
                continue
            if sha256(encoded).hexdigest() != sample.get("sha256"):
                errors.append(("IMAGE_HASH_MISMATCH", sample["path"]))
            image = None
            if encoded.startswith(b"\x89PNG\r\n\x1a\n"):
                try:
                    image = cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_UNCHANGED)
                except cv2.error:
                    pass
            if image is None:
                errors.append(("INVALID_IMAGE", sample["path"]))
            elif profile and _text(sample.get("roi")) and sample["roi"] in profile.rois:
                rect = profile.rois[sample["roi"]]
                if image.dtype != np.uint8 or image.shape != (rect.height, rect.width, 3):
                    errors.append(("IMAGE_GEOMETRY_MISMATCH", sample["path"]))
    coverage = {}
    samples = manifest.get("samples", [])
    for split in SPLIT_ROLES.values():
        rows = [s for s in samples if isinstance(s, Mapping) and s.get("split") == split] if isinstance(samples, list) else []
        positive = [s for s in rows if s.get("kind") == "positive"]
        negative = [s for s in rows if s.get("kind") == "negative"]
        coverage[split] = {
            "samples": len(rows), "positive": len(positive), "negative": len(negative),
            "card_labels": sorted({s["label"] for s in positive if _text(s.get("label"))}),
            "negative_labels": sorted({s["label"] for s in negative if _text(s.get("label"))}),
        }
    return ValidationReport(tuple(dict.fromkeys(code for code, _ in errors)),
                            tuple(f"{code}: {detail}" for code, detail in errors), coverage)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--asset-root", type=Path, help="defaults to manifest parent")
    args = parser.parse_args(argv)
    try:
        report = validate_manifest(read_document(args.manifest), args.asset_root or args.manifest.parent)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        report = ValidationReport(("INVALID_MANIFEST",), (str(exc),))
    print(json.dumps({"valid": report.valid, **asdict(report)}, ensure_ascii=True))
    return 0 if report.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
