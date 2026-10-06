"""Synthetic engineering checks for the configured eight-card matcher."""

from hashlib import sha256
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from cr_elixir_tracker.persistence.assets import AssetReference, AssetStore
from cr_elixir_tracker.persistence.audit import FrozenConfigBundle, content_hash
from cr_elixir_tracker.vision.recognition import TemplateRecognizer


def _fixture(*, duplicate_first=False):
    assets = {}
    cards = []
    patches = []
    for index in range(8):
        gray = np.random.default_rng(index + 17).integers(24, 232, (24, 24), dtype=np.uint8)
        if duplicate_first and index == 1:
            gray = patches[0].copy()
        patches.append(gray)
        encoded = cv2.imencode(".png", gray)[1].tobytes()
        path = f"card_{index + 1:02d}.png"
        assets[path] = encoded
        cards.append({"card_id": f"card_{index + 1:02d}", "enabled": True,
                      "templates": [{"path": path, "sha256": sha256(encoded).hexdigest()}]})
    manifest = {"schema_version": 1, "config_version": "synthetic-v1",
                "canonical_size": {"width": 24, "height": 24},
                "match_method": "TM_CCOEFF_NORMED", "cards": cards}
    return manifest, assets, patches


def test_recognizer_returns_none_when_margin_is_ambiguous():
    manifest, assets, patches = _fixture(duplicate_first=True)
    result = TemplateRecognizer(manifest, assets, minimum_score=0.70,
                                minimum_margin=0.08).recognize(patches[0])
    assert result.predicted_card_id is None
    assert result.top1_score >= result.top2_score
    assert result.margin < 0.08


def test_recognizer_identifies_known_bgr_patch_without_mutating_input():
    manifest, assets, patches = _fixture()
    source = cv2.cvtColor(patches[3], cv2.COLOR_GRAY2BGR)
    before = source.copy()
    result = TemplateRecognizer(manifest, assets).recognize(source)
    assert result.predicted_card_id == "card_04"
    assert result.top_scores[0][0] == "card_04"
    assert result.top1_score > result.top2_score
    assert result.margin == pytest.approx(result.top1_score - result.top2_score)
    assert 0 < result.card_confidence <= 1
    assert len(result.diagnostics["template_scores"]) == 8
    assert np.array_equal(source, before)


@pytest.mark.parametrize("count", [7, 9])
def test_manifest_requires_exactly_eight_enabled_cards(count):
    manifest, assets, _ = _fixture()
    manifest["cards"] = manifest["cards"][:count]
    if count == 9:
        manifest["cards"].append({**manifest["cards"][0], "card_id": "card_09"})
    with pytest.raises(ValueError, match="eight enabled"):
        TemplateRecognizer(manifest, assets)


def test_corrupt_template_hash_is_rejected():
    manifest, assets, _ = _fixture()
    assets["card_01.png"] = b"corrupt"
    with pytest.raises(ValueError, match="SHA-256"):
        TemplateRecognizer(manifest, assets)


def test_constant_candidate_is_unknown_even_if_matching_backend_returns_one():
    manifest, assets, _ = _fixture()
    result = TemplateRecognizer(manifest, assets).recognize(np.full((24, 24), 128, np.uint8))
    assert result.predicted_card_id is None
    assert result.card_confidence == 0


def _orthogonal_fixture(*, contrast=32, inverse_competitors=False):
    """Equal-mean stripes: a self-match scores 1, orthogonal stripes score 0."""
    manifest, assets, _ = _fixture()
    rows, columns = np.indices((24, 24))
    target = np.where(columns % 2, 128 + contrast, 128 - contrast).astype(np.uint8)
    rival = (256 - target.astype(np.int16)).astype(np.uint8) if inverse_competitors else np.where(
        rows % 2, 128 + contrast, 128 - contrast,
    ).astype(np.uint8)
    for index, card in enumerate(manifest["cards"]):
        encoded = cv2.imencode(".png", target if index == 0 else rival)[1].tobytes()
        entry = card["templates"][0]
        assets[entry["path"]] = encoded
        entry["sha256"] = sha256(encoded).hexdigest()
    return manifest, assets, target


@pytest.mark.parametrize("inverse, expected_margin, expected_confidence", [
    (False, 1, 0.7), (True, 2, 1),
])
def test_confidence_supports_legal_margin_threshold_of_one(inverse, expected_margin, expected_confidence):
    manifest, assets, patch = _orthogonal_fixture(inverse_competitors=inverse)
    result = TemplateRecognizer(manifest, assets, minimum_margin=1.0).recognize(patch)
    assert result.predicted_card_id == "card_01"
    assert result.margin == pytest.approx(expected_margin)
    assert result.card_confidence == expected_confidence


@pytest.mark.parametrize("contrast, expected_quality, expected_confidence", [
    (20, 5000, 0.7438), (32, 10000, 0.8438),
])
def test_confidence_uses_bounded_score_margin_and_patch_quality_ramps(
    contrast, expected_quality, expected_confidence,
):
    manifest, assets, patch = _orthogonal_fixture(contrast=contrast)
    result = TemplateRecognizer(manifest, assets).recognize(patch)
    assert result.top1_score == pytest.approx(1)
    assert result.top2_score == pytest.approx(0)
    assert result.margin == pytest.approx(1)
    assert result.diagnostics["patch_quality_permyriad"] == expected_quality
    # R_score=10000; R_margin=round(10000 * .92 / 1.92)=4792.
    # Integer weighted rounding gives 7438 or 8438 permyriad.
    assert result.card_confidence == expected_confidence


@pytest.mark.parametrize("extra", [None, {"card_id": "typo", "enabled": "true"}])
def test_manifest_rejects_malformed_card_entries_instead_of_silently_ignoring_them(extra):
    manifest, assets, _ = _fixture()
    manifest["cards"].append(extra)
    with pytest.raises(ValueError, match="card entry|enabled"):
        TemplateRecognizer(manifest, assets)


@pytest.mark.parametrize("method", ["TM_SQDIFF", ["TM_CCOEFF_NORMED"]])
def test_manifest_rejects_unsupported_matching_methods(method):
    manifest, assets, _ = _fixture()
    manifest["match_method"] = method
    with pytest.raises(ValueError, match="matching method"):
        TemplateRecognizer(manifest, assets)


def test_multiple_templates_are_max_aggregated_before_distinct_card_ranking():
    manifest, assets, patches = _fixture()
    perfect = assets["card_04.png"]
    poor = cv2.imencode(".png", patches[7])[1].tobytes()
    assets.update({"04_poor.png": poor, "04_same.png": perfect})
    manifest["cards"][3]["templates"].extend([
        {"path": "04_poor.png", "sha256": sha256(poor).hexdigest()},
        {"path": "04_same.png", "sha256": sha256(perfect).hexdigest()},
    ])
    result = TemplateRecognizer(manifest, assets).recognize(patches[3])
    assert result.predicted_card_id == "card_04"
    assert result.top1_score == pytest.approx(1)
    assert result.top2_score < 0.2
    assert result.margin > 0.8
    assert len(result.top_scores) == len({card for card, _ in result.top_scores}) == 8
    assert len(result.diagnostics["template_scores"]) == 10


def test_low_score_returns_unknown_with_ranked_diagnostics():
    manifest, assets, _ = _fixture()
    unrelated = np.random.default_rng(555).integers(24, 232, (24, 24), dtype=np.uint8)
    result = TemplateRecognizer(manifest, assets).recognize(unrelated)
    assert result.top1_score < 0.70
    assert result.predicted_card_id is None
    assert result.card_confidence == 0
    assert len(result.top_scores) == 8
    assert len(result.diagnostics["template_scores"]) == 8


def test_semantics_are_deterministic_across_repeated_calls_and_manifest_order():
    manifest, assets, patch = _orthogonal_fixture()
    first = TemplateRecognizer(manifest, assets)
    result = first.recognize(patch)
    manifest["cards"].reverse()
    reordered = TemplateRecognizer(manifest, dict(reversed(tuple(assets.items()))))
    assert reordered.recognize(patch) == first.recognize(patch) == result
    assert result.top_scores[1][0] == "card_02"  # Stable ID tie-break among rivals.
    with pytest.raises(TypeError):
        result.diagnostics["reason"] = "changed"


def test_missing_template_is_rejected():
    manifest, assets, _ = _fixture()
    del assets["card_01.png"]
    with pytest.raises(ValueError, match="missing template asset"):
        TemplateRecognizer(manifest, assets)


@pytest.mark.parametrize("kind, error", [
    ("not_png", "must be PNG"), ("undecodable", "corrupt template image"),
    ("wrong_size", "canonical_size mismatch"), ("constant", "low-quality template"),
    ("sixteen_bit", "uint8"),
])
def test_hash_verified_template_still_requires_decodable_quality_pixels(kind, error):
    manifest, assets, _ = _fixture()
    if kind == "not_png":
        encoded = b"not a PNG even though its digest matches"
    elif kind == "undecodable":
        encoded = b"\x89PNG\r\n\x1a\n"
    else:
        pixels = {
            "wrong_size": np.zeros((12, 24), np.uint8),
            "constant": np.full((24, 24), 128, np.uint8),
            "sixteen_bit": np.arange(576, dtype=np.uint16).reshape(24, 24),
        }[kind]
        encoded = cv2.imencode(".png", pixels)[1].tobytes()
    assets["card_01.png"] = encoded
    manifest["cards"][0]["templates"][0]["sha256"] = sha256(encoded).hexdigest()
    with pytest.raises(ValueError, match=error):
        TemplateRecognizer(manifest, assets)


@pytest.mark.parametrize("key, value", [
    ("schema_version", 2), ("schema_version", True),
    ("config_version", ""), ("config_version", " "),
])
def test_manifest_requires_supported_schema_and_nonempty_config_version(key, value):
    manifest, assets, _ = _fixture()
    manifest[key] = value
    with pytest.raises(ValueError, match="versions"):
        TemplateRecognizer(manifest, assets)


def test_duplicate_enabled_ids_and_cards_without_templates_are_rejected():
    manifest, assets, _ = _fixture()
    manifest["cards"][1]["card_id"] = "card_01"
    with pytest.raises(ValueError, match="unique"):
        TemplateRecognizer(manifest, assets)
    manifest["cards"][1]["card_id"] = "card_02"
    manifest["cards"][1]["templates"] = []
    with pytest.raises(ValueError, match="at least one"):
        TemplateRecognizer(manifest, assets)


def test_disabled_cards_do_not_require_assets_or_compete_with_the_eight_enabled_ids():
    manifest, assets, patches = _fixture()
    manifest["cards"].append({"card_id": "card_09", "enabled": False})
    result = TemplateRecognizer(manifest, assets).recognize(patches[0])
    assert result.predicted_card_id == "card_01"
    assert len(result.top_scores) == 8


@pytest.mark.parametrize("key, value", [
    ("minimum_score", float("nan")), ("minimum_score", 1.0),
    ("minimum_margin", -0.1), ("minimum_margin", 2.0), ("minimum_margin", True),
])
def test_invalid_recognition_thresholds_are_rejected(key, value):
    manifest, assets, _ = _fixture()
    with pytest.raises(ValueError, match=key):
        TemplateRecognizer(manifest, assets, **{key: value})


@pytest.mark.parametrize("path", ["../outside.png", "a/../card.png", "a//card.png", "C:/card.png"])
def test_template_paths_cannot_escape_asset_root(path):
    manifest, assets, _ = _fixture()
    manifest["cards"][0]["templates"][0]["path"] = path
    with pytest.raises(ValueError, match="relative PNG path"):
        TemplateRecognizer(manifest, assets)


def test_tiny_patch_is_unknown_and_does_not_reuse_previous_recognition():
    manifest, assets, patches = _fixture()
    recognizer = TemplateRecognizer(manifest, assets)
    assert recognizer.recognize(patches[0]).predicted_card_id == "card_01"
    result = recognizer.recognize(patches[0][:8, :8])
    assert result.predicted_card_id is None
    assert result.card_confidence == 0
    assert result.top1_score is None and result.top2_score is None
    assert result.diagnostics["reason"] == "insufficient_patch_quality"


@pytest.mark.parametrize("patch", [
    np.zeros((24, 24), np.float32), np.empty((0, 24), np.uint8),
    np.zeros((24, 24, 4), np.uint8), [1, 2],
])
def test_candidate_patch_requires_nonempty_uint8_gray_or_bgr_pixels(patch):
    manifest, assets, _ = _fixture()
    with pytest.raises(ValueError, match="candidate_patch"):
        TemplateRecognizer(manifest, assets).recognize(patch)


def test_candidates_and_templates_share_gray_and_resize_normalization():
    manifest, assets, patches = _fixture()
    for path, encoded in tuple(assets.items()):
        pixels = cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_GRAYSCALE)
        bgr_encoded = cv2.imencode(".png", cv2.cvtColor(pixels, cv2.COLOR_GRAY2BGR))[1].tobytes()
        assets[path] = bgr_encoded
        index = int(path[5:7]) - 1
        manifest["cards"][index]["templates"][0]["sha256"] = sha256(bgr_encoded).hexdigest()
    enlarged = np.repeat(np.repeat(patches[3], 2, axis=0), 2, axis=1)
    result = TemplateRecognizer(manifest, assets).recognize(enlarged)
    assert result.predicted_card_id == "card_04"
    assert result.top1_score == pytest.approx(1)


def test_configured_cross_correlation_method_changes_scores_and_margin():
    manifest, assets, patch = _orthogonal_fixture()
    manifest["match_method"] = "TM_CCORR_NORMED"
    result = TemplateRecognizer(manifest, assets, minimum_margin=0.04).recognize(patch)
    assert result.predicted_card_id == "card_01"
    assert result.top1_score == pytest.approx(1)
    # Equal mean 128, contrast 32, orthogonal stripes: cosine = 128²/(128²+32²).
    assert result.top2_score == pytest.approx(16 / 17)
    assert result.margin == pytest.approx(1 / 17)


def test_confidence_score_ramp_reduces_confidence_for_imperfect_known_patch():
    manifest, assets, target = _orthogonal_fixture(inverse_competitors=True)
    rows, _ = np.indices((24, 24))
    # Orthogonal noise gives NCC 1/sqrt(2); all rivals are the inverse target.
    patch = (target.astype(np.int16) + np.where(rows % 2, 32, -32)).astype(np.uint8)
    result = TemplateRecognizer(manifest, assets).recognize(patch)
    assert result.predicted_card_id == "card_01"
    assert result.top1_score == pytest.approx(0.70710678)
    assert result.margin == pytest.approx(1.41421356)
    # S=237, M=6949, Q=10000; weighted rounded integer = 4203.
    assert result.card_confidence == 0.4203


def test_low_score_is_unknown_even_when_the_margin_gate_passes():
    manifest, assets, target = _orthogonal_fixture(inverse_competitors=True)
    rows, _ = np.indices((24, 24))
    patch = (target.astype(np.int16) + np.where(rows % 2, 32, -32)).astype(np.uint8)
    result = TemplateRecognizer(manifest, assets, minimum_score=0.80).recognize(patch)
    assert result.top1_score == pytest.approx(0.70710678)
    assert result.margin > 1
    assert result.predicted_card_id is None
    assert result.card_confidence == 0


def test_load_reads_and_verifies_manifest_named_pngs(tmp_path):
    manifest, assets, patches = _fixture()
    for path, encoded in assets.items():
        (tmp_path / path).write_bytes(encoded)
    loaded = TemplateRecognizer.load(manifest, tmp_path)
    assert loaded.recognize(patches[4]) == TemplateRecognizer(manifest, assets).recognize(patches[4])
    (tmp_path / "card_01.png").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA-256"):
        TemplateRecognizer.load(manifest, tmp_path)


def test_load_reports_missing_template(tmp_path):
    manifest, _, _ = _fixture()
    with pytest.raises(FileNotFoundError):
        TemplateRecognizer.load(manifest, tmp_path)


def test_recognizer_consumes_existing_frozen_config_and_verified_asset_store_bytes(tmp_path):
    manifest, assets, patches = _fixture()
    store = AssetStore(tmp_path / "immutable-assets")
    resources = {**manifest, "assets": []}
    for path, encoded in assets.items():
        reference = store.put(encoded, "image/png")
        resources["assets"].append({**asdict(reference), "logical_path": path, "role": "template"})
    resource_hash = content_hash(resources)
    root = Path(__file__).resolve().parents[3]
    bodies = {}
    for name, filename in (
        ("game_rules", "standard-1v1-friendly.example.yaml"),
        ("card_catalog", "cards.example.yaml"), ("time_sync", "time-sync.example.yaml"),
    ):
        body = yaml.safe_load((root / "configs" / filename).read_text(encoding="utf-8"))
        body.pop("content_hash", None)
        body.setdefault("config_version", "fixture-v1")
        bodies[name] = body
    for name in ("vision", "confidence_policy", "durability_profile", "target_metrics"):
        bodies[name] = {"schema_version": 1, "config_version": "fixture-v1"}
    bodies["vision"]["resource_manifest_ref"] = "sha256:" + resource_hash
    bundle = FrozenConfigBundle(1, bodies, {name: content_hash(body) for name, body in bodies.items()},
                                resources, resource_hash)
    verified_bytes = {}
    for entry in bundle.resource_manifest["assets"]:
        reference = AssetReference(entry["relative_path"], entry["sha256"],
                                   entry["byte_length"], entry["media_type"])
        assert Path(reference.relative_path).suffix == ""  # Actual Plan3 filenames have no extension.
        verified_bytes[entry["logical_path"]] = store.read_verified(reference)
    recognizer = TemplateRecognizer(bundle.resource_manifest, verified_bytes)
    assert recognizer.recognize(patches[2]).predicted_card_id == "card_03"
    resources["cards"][2]["card_id"] = "caller-mutated"
    assets.clear()
    verified_bytes.clear()
    assert recognizer.recognize(patches[2]).predicted_card_id == "card_03"
    assert bundle.resource_manifest["cards"][2]["card_id"] == "card_03"
