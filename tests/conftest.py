"""Shared immutable synthetic replay inputs, outside production Vision."""

from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pytest

from cr_elixir_tracker.replay.frame_replay import FrameReplay, GroundTruthPlay
from cr_elixir_tracker.vision.candidates import CandidateConfig
from cr_elixir_tracker.vision.models import FramePacket
from cr_elixir_tracker.vision.pipeline import PipelineConfig, VisionPipeline
from cr_elixir_tracker.vision.profiles import VisionProfile
from cr_elixir_tracker.vision.recognition import TemplateRecognizer


_DEFAULT = object()


class GoldenSequence:
    def __init__(self, root):
        manifest_path, npz_path = root / "short-sequence-manifest.json", root / "short-sequence.npz"
        for path in (root, manifest_path, npz_path):
            if path.is_symlink():
                raise ValueError("fixture resources must not be symlinks")
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        m = self.manifest
        if m["npz_file"] != "short-sequence.npz":
            raise ValueError("fixture must use the fixed local NPZ resource")
        if sha256(npz_path.read_bytes()).hexdigest() != m["hashes"]["npz"]:
            raise ValueError("NPZ hash mismatch")
        for name in ("profile", "config", "template_manifest"):
            encoded = json.dumps(m[name], sort_keys=True, separators=(",", ":")).encode()
            if sha256(encoded).hexdigest() != m["hashes"][name]:
                raise ValueError(f"{name} hash mismatch")
        self.profile = VisionProfile.from_mapping(m["profile"])
        with np.load(npz_path, allow_pickle=False) as archive:
            images, captures, sequences = archive["frames"], archive["captures_ns"], archive["source_sequences"]
            if (images.shape != (m["frame_count"], 720, 1280, 3) or images.dtype != np.uint8
                    or captures.dtype != np.int64 or sequences.dtype != np.int64
                    or captures.shape != (m["frame_count"],) or sequences.shape != captures.shape):
                raise ValueError("invalid fixed fixture arrays")
            self.assets = {f"card_{i:02}.png": archive[f"template_card_{i:02}"].tobytes()
                           for i in range(1, 9)}
            self.frames = tuple(FramePacket(f"golden-{i}", None, None, int(t), int(s), image,
                                            self.profile.profile_id)
                                for i, (image, t, s) in enumerate(zip(images, captures, sequences, strict=True)))
        self.annotations = tuple(GroundTruthPlay(**item) for item in m["annotations"])
        self.template_resources = {entry["path"]: {"sha256": entry["sha256"]}
                                   for card in m["template_manifest"]["cards"]
                                   for entry in card["templates"]}
        # Verify PNG bytes even before any pipeline or Vision processing is run.
        TemplateRecognizer(m["template_manifest"], self.assets)

    def run(self, *, frames=None, annotations=_DEFAULT, tolerance_ns=None, **recognizer_changes):
        m = self.manifest
        clock = [0]
        config = dict(m["config"])
        recognizer_parameters = {**config.pop("recognizer"), **recognizer_changes}
        config["candidates"] = CandidateConfig(**config["candidates"])
        pipeline = VisionPipeline(self.profile,
            TemplateRecognizer(m["template_manifest"], self.assets, **recognizer_parameters),
            PipelineConfig(**config, config_ref=m["hashes"]["config"],
                           profile_ref=m["hashes"]["profile"], template_resources=self.template_resources),
            monotonic_ns=lambda: clock[0])
        def recorded_frames():
            for frame in self.frames if frames is None else frames:
                clock[0] = frame.captured_at_monotonic_ns + m["synthetic_emission_delay_ns"]
                yield frame
        return FrameReplay(self.annotations if annotations is _DEFAULT else annotations,
                           tolerance_ns=m["match_tolerance_ns"] if tolerance_ns is None else tolerance_ns
                           ).run(recorded_frames(), pipeline)


@pytest.fixture(scope="session")
def golden_sequence():
    return GoldenSequence(Path(__file__).parent / "golden" / "vision")


@pytest.fixture
def golden_loader():
    return GoldenSequence
