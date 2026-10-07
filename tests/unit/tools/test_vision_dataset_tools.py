"""Real synthetic video/PNG fixtures; no recordings or card assets are supplied."""

import copy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
import pytest
import yaml

from cr_elixir_tracker.config import canonical_hash
from tools.vision.extract_patches import extract_patches
from tools.vision.validate_dataset import validate_manifest


PROFILE = {
    "profile_id": "synthetic-v1", "frame_width": 64, "frame_height": 48,
    "rois": {"event": {"x": 8, "y": 10, "width": 20, "height": 16}},
    "template_manifest_ref": "synthetic-placeholder-v1",
}
LABELS = [f"illustrative-card-{n}" for n in range(8)]
NEGATIVES = ["no-play", "effects", "moving-units", "tower-attacks",
             "UI-animation", "similar-activity"]
ROLES = {"TemplateSource": "train", "Validation": "tune", "Heldout": "test"}


@pytest.fixture
def corpus(tmp_path):
    # Removing exact ROI cropping, frame seeking, encoded-byte hashes or Unicode
    # safe PNG I/O must fail tests using this real video.
    video = tmp_path / "录像.avi"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    assert writer.isOpened(), "test environment must support MJPG AVI"
    rng = np.random.default_rng(19)
    for _ in range(16):
        writer.write(rng.integers(0, 256, (48, 64, 3), dtype=np.uint8))
    writer.release()
    annotations = {
        "schema_version": 1, "dataset_version": "synthetic-v1",
        "split_roles": ROLES, "card_labels": LABELS, "profile": PROFILE,
        "samples": [
            {"sample_id": f"p{n}", "timestamp_ms": n * 100, "roi": "event",
             "kind": "positive", "label": label, "match_id": "match-train",
             "session_id": "session-train", "split": "train"}
            for n, label in enumerate(LABELS)
        ] + [
            {"sample_id": f"n{n}", "timestamp_ms": (n + 8) * 100, "roi": "event",
             "kind": "negative", "label": label, "match_id": f"match-{n}",
             "session_id": f"session-{n}", "split": "tune" if n % 2 else "test"}
            for n, label in enumerate(NEGATIVES)
        ],
    }
    annotation_path = tmp_path / "标注.yaml"
    annotation_path.write_text(yaml.safe_dump(annotations), encoding="utf-8")
    output = tmp_path / "数据集"
    manifest = extract_patches(annotation_path, video, output)
    return manifest, output, video, annotation_path, annotations


def test_extractor_seeks_exact_profile_roi_and_writes_provenance(corpus):
    manifest, output, video, annotation_path, _ = corpus
    assert validate_manifest(manifest, output).valid
    assert json.loads((output / "manifest.json").read_text(encoding="utf-8")) == manifest
    assert len(manifest["samples"]) == 14
    source = manifest["sources"][0]
    assert source["video_sha256"] == sha256(video.read_bytes()).hexdigest()
    assert source["annotation_sha256"] == sha256(annotation_path.read_bytes()).hexdigest()
    assert source["fps"] == 10
    assert source["frame_count"] == 16
    assert source["decode_backend"]
    sample = manifest["samples"][3]
    assert sample["source_timestamp_ms"] == 300
    assert sample["decoded_frame_index"] == 3
    assert sample["decoded_timestamp_ms"] == pytest.approx(300)
    encoded = (output / sample["path"]).read_bytes()
    patch = cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_UNCHANGED)
    capture = cv2.VideoCapture(str(video))
    capture.set(cv2.CAP_PROP_POS_MSEC, 300)
    success, frame = capture.read()
    capture.release()
    assert success
    np.testing.assert_array_equal(patch, frame[10:26, 8:28])
    assert sample["sha256"] == sha256(encoded).hexdigest()
    assert sample["profile_hash"] == canonical_hash(PROFILE)


def test_validator_reports_per_split_coverage_without_claiming_missing_classes(corpus):
    manifest, output, *_ = corpus
    report = validate_manifest(manifest, output)
    assert report.coverage == {
        "train": {"samples": 8, "positive": 8, "negative": 0,
                  "card_labels": LABELS, "negative_labels": []},
        "tune": {"samples": 3, "positive": 0, "negative": 3,
                 "card_labels": [], "negative_labels": ["effects", "similar-activity", "tower-attacks"]},
        "test": {"samples": 3, "positive": 0, "negative": 3,
                 "card_labels": [], "negative_labels": ["UI-animation", "moving-units", "no-play"]},
    }


@pytest.mark.parametrize("change,code", [
    (lambda m: m["samples"][8].update(match_id="match-train"), "MATCH_SPLIT_LEAKAGE"),
    (lambda m: m["samples"][8].update(session_id="session-train"), "SESSION_SPLIT_LEAKAGE"),
    (lambda m: m["samples"][0].update(sha256="0" * 64), "IMAGE_HASH_MISMATCH"),
    (lambda m: m["samples"].pop(0), "MISSING_CARD_COVERAGE"),
    (lambda m: m["samples"].pop(8), "MISSING_NEGATIVE_COVERAGE"),
    (lambda m: m["samples"][0].update(label="unknown"), "INVALID_LABEL"),
    (lambda m: m["samples"][0].update(path="../escape.png"), "BAD_IMAGE_PATH"),
    (lambda m: m["samples"][0].update(path="missing.png"), "MISSING_IMAGE"),
    (lambda m: m["samples"][0].update(profile_hash="0" * 64), "PROFILE_HASH_MISMATCH"),
    (lambda m: m["samples"][0].update(source_timestamp_ms=-1), "INVALID_TIMESTAMP"),
    (lambda m: m["samples"][0].update(source_id="absent"), "INVALID_SOURCE"),
    (lambda m: m["samples"][8].update(used_for_tuning=True), "HELDOUT_USED_FOR_TUNING"),
    (lambda m: m["samples"][0].update(used_for_tuning=True), "TEMPLATE_USED_FOR_TUNING"),
    (lambda m: m.update(heldout_used_for_tuning=True), "HELDOUT_USED_FOR_TUNING"),
    (lambda m: m.update(schema_version=2), "INVALID_VERSION"),
    (lambda m: m.update(dataset_version=""), "INVALID_VERSION"),
    (lambda m: m.update(card_labels=LABELS[:7]), "INVALID_CARD_LABELS"),
    (lambda m: m.update(split_roles={"Heldout": "tune"}), "INVALID_SPLIT_ROLES"),
    (lambda m: m["sources"][0].update(video_sha256=[]), "INVALID_SOURCE"),
    (lambda m: m["sources"][0].update(fps=-1), "INVALID_DECODE_METADATA"),
    (lambda m: m["samples"][0].update(decoded_frame_shape=[48, 63, 3]), "INVALID_DECODE_METADATA"),
    (lambda m: m["samples"][0].update(source_timestamp_ms=100000), "INVALID_TIMESTAMP"),
])
def test_validator_reports_contract_errors(corpus, change, code):
    manifest, output, *_ = corpus
    changed = copy.deepcopy(manifest)
    change(changed)
    assert code in validate_manifest(changed, output).error_codes


def test_duplicate_encoded_patch_across_splits_is_leakage(corpus):
    manifest, output, *_ = corpus
    first, second = manifest["samples"][0], manifest["samples"][8]
    (output / second["path"]).write_bytes((output / first["path"]).read_bytes())
    second["sha256"] = first["sha256"]
    assert "IMAGE_SPLIT_LEAKAGE" in validate_manifest(manifest, output).error_codes


def test_validator_checks_actual_decoded_image_size(corpus):
    manifest, output, *_ = corpus
    sample = manifest["samples"][0]
    ok, encoded = cv2.imencode(".png", np.zeros((2, 2, 3), np.uint8))
    assert ok
    (output / sample["path"]).write_bytes(encoded.tobytes())
    sample["sha256"] = sha256(encoded).hexdigest()
    assert "IMAGE_GEOMETRY_MISMATCH" in validate_manifest(manifest, output).error_codes


def test_different_annotations_of_same_decoded_frame_cannot_cross_splits(corpus):
    manifest, output, *_ = corpus
    manifest["samples"][8]["decoded_frame_index"] = 0
    assert "FRAME_SPLIT_LEAKAGE" in validate_manifest(manifest, output).error_codes


@pytest.mark.parametrize("use_timestamp_fallback", [False, True])
def test_different_rois_of_same_source_frame_cannot_cross_splits(corpus, use_timestamp_fallback):
    manifest, output, video, *_ = corpus
    manifest["profile"]["rois"]["other"] = {"x": 32, "y": 10, "width": 20, "height": 16}
    profile_hash = canonical_hash(manifest["profile"])
    manifest["profile_hash"] = profile_hash
    for sample in manifest["samples"]:
        sample["profile_hash"] = profile_hash
        if use_timestamp_fallback:
            sample.pop("decoded_frame_index")
    assert validate_manifest(manifest, output).valid
    heldout = manifest["samples"][8]
    heldout.update(roi="other", source_timestamp_ms=0, decoded_timestamp_ms=0)
    if not use_timestamp_fallback:
        heldout["decoded_frame_index"] = 0
    capture = cv2.VideoCapture(str(video))
    success, frame = capture.read()
    capture.release()
    assert success
    ok, encoded = cv2.imencode(".png", frame[10:26, 32:52])
    assert ok
    payload = encoded.tobytes()
    (output / heldout["path"]).write_bytes(payload)
    heldout["sha256"] = sha256(payload).hexdigest()
    assert heldout["sha256"] != manifest["samples"][0]["sha256"]
    report = validate_manifest(manifest, output)
    assert report.error_codes == ("FRAME_SPLIT_LEAKAGE",)
    assert not report.valid


def test_extractor_preflight_rejects_cross_roi_source_timestamp_leakage(corpus, tmp_path):
    _, _, video, _, annotations = corpus
    changed = copy.deepcopy(annotations)
    changed["profile"]["rois"]["other"] = {"x": 32, "y": 10, "width": 20, "height": 16}
    changed["samples"][8].update(roi="other", timestamp_ms=0)
    path = tmp_path / "cross-roi.yaml"
    path.write_text(yaml.safe_dump(changed), encoding="utf-8")
    output = tmp_path / "cross-roi-output"
    with pytest.raises(ValueError, match="FRAME_SPLIT_LEAKAGE"):
        extract_patches(path, video, output)
    assert not output.exists()


@pytest.mark.parametrize("identity", ["requested", "decoded_timestamp", "decoded_index", "different_units"])
def test_cross_roi_frame_identities_with_optional_decode_metadata(corpus, identity):
    # Identity must survive optional fields; ordinals and milliseconds must never
    # alias. Real different crop bytes prevent image-duplicate checks masking it.
    manifest, output, video, *_ = corpus
    manifest["profile"]["rois"]["other"] = {"x": 32, "y": 10, "width": 20, "height": 16}
    profile_hash = canonical_hash(manifest["profile"])
    manifest["profile_hash"] = profile_hash
    for sample in manifest["samples"]:
        sample["profile_hash"] = profile_hash
    train, heldout = manifest["samples"][3], manifest["samples"][8]
    train["decoded_timestamp_ms"] = 300  # explicit equal decode identity, no backend roundoff
    heldout.update(roi="other", source_timestamp_ms=350)
    heldout.pop("decoded_frame_index")
    heldout.pop("decoded_timestamp_ms")
    if identity == "requested":
        heldout["source_timestamp_ms"] = 300
    elif identity == "decoded_timestamp":
        heldout["decoded_timestamp_ms"] = 300
    elif identity == "decoded_index":
        heldout["decoded_frame_index"] = 3
    else:
        heldout["source_timestamp_ms"] = 3  # distinct from frame ordinal 3
    capture = cv2.VideoCapture(str(video))
    capture.set(cv2.CAP_PROP_POS_MSEC, 300)
    success, image = capture.read()
    capture.release()
    assert success
    ok, encoded = cv2.imencode(".png", image[10:26, 32:52])
    assert ok
    payload = encoded.tobytes()
    (output / heldout["path"]).write_bytes(payload)
    heldout["sha256"] = sha256(payload).hexdigest()
    assert heldout["sha256"] != train["sha256"]
    assert heldout["match_id"] != train["match_id"]
    assert heldout["session_id"] != train["session_id"]
    report = validate_manifest(manifest, output)
    assert report.error_codes == (() if identity == "different_units" else ("FRAME_SPLIT_LEAKAGE",))


@pytest.mark.parametrize("path", ["C:/outside.png", "/outside.png", "patches\\p0.png",
                                  "patches/./p0.png", "patches//p0.png", "patches/p0.jpg"])
def test_validator_rejects_unsafe_or_non_png_paths(corpus, path):
    manifest, output, *_ = corpus
    manifest["samples"][0]["path"] = path
    assert "BAD_IMAGE_PATH" in validate_manifest(manifest, output).error_codes


@pytest.mark.parametrize("mutation", [
    lambda a: a["profile"].update(frame_width=63),
    lambda a: a["samples"][0].update(roi="unknown"),
    lambda a: a["samples"][0].update(timestamp_ms=5000),
    lambda a: a["samples"][0].update(timestamp_ms=float("nan")),
    lambda a: a["samples"][0].update(sample_id="../escape"),
    lambda a: a["samples"][1].update(sample_id="p0"),
])
def test_extractor_rejects_invalid_annotation_or_frame(corpus, mutation, tmp_path):
    _, _, video, _, annotations = corpus
    bad = copy.deepcopy(annotations)
    mutation(bad)
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError):
        extract_patches(path, video, tmp_path / "bad-output")


def test_extractor_refuses_overwriting_existing_output(corpus):
    _, output, video, annotation_path, _ = corpus
    with pytest.raises(ValueError, match="empty"):
        extract_patches(annotation_path, video, output)


def test_json_annotation_and_both_cli_entrypoints(corpus, tmp_path):
    _, _, video, _, annotations = corpus
    path = tmp_path / "annotations.json"
    path.write_text(json.dumps(annotations), encoding="utf-8")
    output = tmp_path / "cli-output"
    command = [sys.executable, "-m", "tools.vision.extract_patches", "--annotations",
               str(path), "--video", str(video), "--output", str(output)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    command = [sys.executable, "-m", "tools.vision.validate_dataset",
               str(output / "manifest.json")]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["valid"]
    (output / "patches/p0.png").write_bytes(b"broken")
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 1
    assert "IMAGE_HASH_MISMATCH" in json.loads(result.stdout)["error_codes"]
