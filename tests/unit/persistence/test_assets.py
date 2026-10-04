"""Filesystem contracts for optional, content-addressed diagnostic assets."""

from dataclasses import replace
import os

import pytest

from cr_elixir_tracker.persistence.assets import (
    AssetIntegrityError, AssetReference, AssetStore,
)


ABC_DIGEST = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
ABC_PATH = f"ba/78/{ABC_DIGEST}"


def test_put_publishes_immutable_content_addressed_asset_and_deduplicates(tmp_path):
    store = AssetStore(tmp_path / "assets")

    first = store.put(b"abc", "application/octet-stream")
    second = store.put(b"abc", "application/octet-stream")

    assert first == second == AssetReference(
        relative_path=ABC_PATH, sha256=ABC_DIGEST, byte_length=3,
        media_type="application/octet-stream",
    )
    assert (tmp_path / "assets" / "ba" / "78" / ABC_DIGEST).read_bytes() == b"abc"
    assert store.read_verified(first) == b"abc"


def test_existing_corrupt_asset_is_never_reused_or_overwritten(tmp_path):
    store = AssetStore(tmp_path / "assets")
    ref = store.put(b"abc", "application/octet-stream")
    asset = tmp_path / "assets" / ref.relative_path
    asset.write_bytes(b"bad")

    with pytest.raises(AssetIntegrityError):
        store.put(b"abc", "application/octet-stream")
    with pytest.raises(AssetIntegrityError):
        store.read_verified(ref)
    assert asset.read_bytes() == b"bad"


def test_verified_read_reports_missing_published_asset(tmp_path):
    store = AssetStore(tmp_path / "assets")
    ref = store.put(b"abc", "application/octet-stream")
    (tmp_path / "assets" / ref.relative_path).unlink()

    with pytest.raises(FileNotFoundError):
        store.read_verified(ref)


def test_verified_read_rejects_incorrect_length_and_inconsistent_reference(tmp_path):
    store = AssetStore(tmp_path / "assets")
    ref = store.put(b"abc", "application/octet-stream")

    with pytest.raises(AssetIntegrityError):
        store.read_verified(replace(ref, byte_length=4))
    with pytest.raises(ValueError):
        store.read_verified(replace(ref, sha256="0" * 64))


@pytest.mark.parametrize("path", [
    "../outside", "ba/78/../../../outside", "/tmp/outside",
    r"C:\outside", r"C:outside", r"\\server\share\outside",
    "ba\\78\\" + ABC_DIGEST, "//server/share/outside",
])
def test_verified_read_rejects_noncanonical_or_escaping_paths(tmp_path, path):
    store = AssetStore(tmp_path / "assets")
    ref = store.put(b"abc", "application/octet-stream")

    with pytest.raises(ValueError):
        store.read_verified(replace(ref, relative_path=path))


def test_verified_read_rejects_symlink_escape(tmp_path):
    store = AssetStore(tmp_path / "assets")
    ref = store.put(b"abc", "application/octet-stream")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ABC_DIGEST).write_bytes(b"abc")
    prefix = tmp_path / "assets" / "ba" / "78"
    asset = prefix / ABC_DIGEST
    asset.unlink()
    prefix.rmdir()
    try:
        prefix.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks unavailable")

    with pytest.raises(ValueError):
        store.read_verified(ref)
    with pytest.raises(ValueError):
        store.put(b"abc", "application/octet-stream")


def test_failed_publish_leaves_no_partial_asset_or_temp_file(tmp_path, monkeypatch):
    store = AssetStore(tmp_path / "assets")

    def fail_publish(source, target):
        assert os.path.exists(source)
        assert not os.path.exists(target)
        raise OSError("simulated publish failure")

    monkeypatch.setattr(os, "link", fail_publish)
    with pytest.raises(OSError, match="simulated publish failure"):
        store.put(b"abc", "application/octet-stream")

    directory = tmp_path / "assets" / "ba" / "78"
    assert list(directory.iterdir()) == []
