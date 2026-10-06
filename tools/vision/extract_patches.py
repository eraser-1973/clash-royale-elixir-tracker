"""Extract every explicit annotation with exact fixed-profile ROI geometry.

Usage: python -m tools.vision.extract_patches --annotations annotations.yaml
       --video recording.avi --output dataset
Annotations contain schema_version, dataset_version, split_roles, card_labels,
profile and samples (sample_id, timestamp_ms, roi, kind, label, match_id,
session_id, split; optional used_for_tuning). No selection/filter/training occurs.
Output must be empty. Failed extraction can leave partial files for inspection.
OpenCV seek/decode positions are observations, not promises of exact media time.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re

import cv2
import yaml

from cr_elixir_tracker.config import canonical_hash
from cr_elixir_tracker.vision.profiles import VisionProfile
from tools.vision.validate_dataset import _metadata_errors, _number, read_document, validate_manifest


def _file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _observation(value: float) -> float | None:
    return float(value) if isfinite(value) and value >= 0 else None


def extract_patches(annotations_path: str | Path, video_path: str | Path,
                    output_directory: str | Path) -> dict:
    """Seek annotated milliseconds, persist lossless crops and return manifest."""
    annotations_path, video_path, output = map(Path, (annotations_path, video_path, output_directory))
    annotation = read_document(annotations_path)
    profile = VisionProfile.from_mapping(annotation.get("profile"))
    profile_hash = canonical_hash(annotation["profile"])
    if not video_path.is_file():
        raise ValueError("video must be an existing file")
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError("output directory must be empty and not a symlink")
    video_hash = _file_hash(video_path)
    source = {"source_id": video_hash, "video_path": str(video_path.resolve()),
              "video_sha256": video_hash, "annotation_path": str(annotations_path.resolve()),
              "annotation_sha256": _file_hash(annotations_path)}
    manifest = {key: annotation.get(key) for key in (
        "schema_version", "dataset_version", "split_roles", "card_labels", "profile")}
    for flag in ("heldout_used_for_tuning", "template_source_used_for_tuning"):
        if flag in annotation:
            manifest[flag] = annotation[flag]
    manifest.update(profile_hash=profile_hash, sources=[source], samples=[])
    raw_samples = annotation.get("samples")
    if not isinstance(raw_samples, list) or not raw_samples:
        raise ValueError("annotations require a nonempty samples list")
    for raw in raw_samples:
        if not isinstance(raw, dict):
            raise ValueError("sample annotation must be a mapping")
        sample_id = raw.get("sample_id")
        if not isinstance(sample_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", sample_id):
            raise ValueError("sample_id must contain only ASCII letters, digits, underscore or hyphen")
        if not _number(raw.get("timestamp_ms")):
            raise ValueError("timestamp_ms must be finite and nonnegative")
        sample = {key: raw.get(key) for key in (
            "sample_id", "roi", "kind", "label", "match_id", "session_id", "split")}
        if "used_for_tuning" in raw:
            sample["used_for_tuning"] = raw["used_for_tuning"]
        sample.update(path=f"patches/{sample_id}.png", sha256="0" * 64,
                      profile_hash=profile_hash, source_id=video_hash,
                      source_timestamp_ms=raw["timestamp_ms"])
        manifest["samples"].append(sample)
    # Dummy hashes are not patch identities yet; preflight metadata separately
    # from duplicate-image checks, which require the actual encoded bytes.
    preflight = _metadata_errors(manifest, check_image_duplicates=False)
    if preflight:
        raise ValueError("; ".join(f"{code}: {detail}" for code, detail in preflight))
    capture = cv2.VideoCapture(str(video_path.resolve()))
    try:
        if not capture.isOpened():
            raise ValueError("video cannot be opened by OpenCV")
        source.update(decode_backend=capture.getBackendName(),
                      fps=_observation(capture.get(cv2.CAP_PROP_FPS)),
                      frame_count=_observation(capture.get(cv2.CAP_PROP_FRAME_COUNT)))
        output.mkdir(parents=True, exist_ok=True)
        (output / "patches").mkdir()
        for sample in manifest["samples"]:
            timestamp = sample["source_timestamp_ms"]
            fps, count = source["fps"], source["frame_count"]
            if fps and count and timestamp >= count * 1000 / fps:
                raise ValueError("annotation timestamp is outside video")
            if not capture.set(cv2.CAP_PROP_POS_MSEC, timestamp):
                raise ValueError("video backend rejected timestamp seek")
            success, frame = capture.read()
            if not success:
                raise ValueError("annotated frame could not be decoded")
            patch = profile.crop(frame, sample["roi"])
            ok, encoded = cv2.imencode(".png", patch)
            if not ok:
                raise ValueError("PNG encoding failed")
            payload = encoded.tobytes()
            # Byte I/O avoids cv2.imwrite's Windows Unicode path limitations.
            (output / sample["path"]).write_bytes(payload)
            sample["sha256"] = sha256(payload).hexdigest()
            sample["decoded_timestamp_ms"] = _observation(capture.get(cv2.CAP_PROP_POS_MSEC))
            position = _observation(capture.get(cv2.CAP_PROP_POS_FRAMES))
            sample["decoded_frame_index"] = int(position) - 1 if position and position.is_integer() else None
            sample["decoded_frame_shape"] = list(frame.shape)
        report = validate_manifest(manifest, output)
        if not report.valid:
            raise ValueError("; ".join(report.errors))
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=True) + "\n",
                                              encoding="utf-8")
        return manifest
    finally:
        capture.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", required=True, type=Path)
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        manifest = extract_patches(args.annotations, args.video, args.output)
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError, cv2.error) as exc:
        parser.exit(1, f"extraction failed: {exc}\n")
    print(json.dumps({"manifest": str(args.output / "manifest.json"),
                      "sample_count": len(manifest["samples"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
