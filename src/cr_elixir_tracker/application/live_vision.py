"""Fixed client profiles and provisional suggestions from the existing Vision pipeline."""

from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from cr_elixir_tracker.capture.client import (
    LETTERBOXED_CLIENT_SIZE,
    LETTERBOXED_PROTECTED_X,
    CaptureError,
    ClientFrame,
)
from cr_elixir_tracker.vision.models import FramePacket, VisionOutput
from cr_elixir_tracker.vision.pipeline import PipelineConfig, VisionPipeline
from cr_elixir_tracker.vision.profiles import Rect, VisionProfile
from cr_elixir_tracker.vision.recognition import TemplateRecognizer
from . import object_vision
from .cr_tracker_vision import CRTrackerPipeline
from .object_vision import ObjectVisionPipeline


# Verified Pilot game_original_xyxy [623,0,1298,1200] in 1920x1200,
# and opponent_half_local_xywh [45,105,585,425]. The river starts before
# the last 35 rows of the Pilot half. Keep river pixels out of the MVP.
_ARENA = Rect(45, 105, 585, 390)
_STATIC_TOWERS = (Rect(105, 151, 105, 159), Rect(285, 105, 105, 123),
                  Rect(465, 151, 105, 159))
PROFILES = {
    (675, 1200): VisionProfile("mvp-native-game-675x1200", 675, 1200,
                              {"arena_event": _ARENA}, "mvp-provisional-v1",
                              {f"tower_{i}": rect for i, rect in enumerate(_STATIC_TOWERS)}),
    LETTERBOXED_CLIENT_SIZE: VisionProfile("mvp-letterboxed-1920x1200", *LETTERBOXED_CLIENT_SIZE,
                              {"arena_event": replace(_ARENA, x=_ARENA.x + 623)}, "mvp-provisional-v1",
                              {f"tower_{i}": replace(rect, x=rect.x+623) for i, rect in enumerate(_STATIC_TOWERS)}),
}
GROUP_NS = 450_000_000
# Hold until the unchanged 240 ms track deadline and 100 ms allowed sampling
# gap have passed, so related tracks can settle before one review is shown.
SETTLE_NS = GROUP_NS + 340_000_000
REARM_NS = 750_000_000
REARM_RADIUS = 100
MINIMUM_SCORE = 0.70
MINIMUM_MARGIN = 0.08


def make_pipeline(size: tuple[int, int], root: Path, allowed_cards=frozenset(), *,
                  expected_manifest_sha256=None) -> VisionPipeline:
    profile = PROFILES[size]
    encoded = (root / "manifest.json").read_bytes()
    digest = sha256(encoded).hexdigest()
    if expected_manifest_sha256 is not None and digest != expected_manifest_sha256:
        raise ValueError("Template manifest differs from the frozen Audit configuration.")
    manifest = json.loads(encoded)
    enabled = {card["card_id"] for card in manifest["cards"] if card["enabled"]}
    if allowed_cards and enabled != set(allowed_cards):
        raise ValueError("Provisional templates must match the enabled MVP card catalog.")
    recognizer = TemplateRecognizer.load(manifest, root, minimum_score=MINIMUM_SCORE,
                                        minimum_margin=MINIMUM_MARGIN)
    resources = {entry["path"]: {"sha256": entry["sha256"], "status": entry["status"]}
                 for card in manifest["cards"] for entry in card["templates"]}
    config = PipelineConfig(
        config_ref="live-mvp-v1", profile_ref=profile.profile_id,
        template_resources={"manifest_sha256": digest, "assets": resources},
    )
    if manifest["config_version"] == "mvp-red-objects-v1":
        profile = replace(profile, template_manifest_ref=manifest["config_version"])
        return ObjectVisionPipeline(profile, recognizer, replace(config, config_ref="mvp-live-objects-v1"), manifest)
    return VisionPipeline(profile, recognizer, config)


@dataclass(frozen=True, slots=True)
class PlaySuggestion:
    suggestion_id: str
    candidate_ids: tuple[str, ...]
    card_id: str | None
    confidence: float
    match_time_ns: int
    status: str
    side: str = "TOP_RED"
    identity_candidate_id: str | None = None


@dataclass(slots=True)
class _Group:
    observations: list[tuple[VisionOutput, tuple[int, int]]] = field(default_factory=list)

    @property
    def onset(self):
        return min(output.estimated_play_at_monotonic_ns for output, _ in self.observations)

    def accepts(self, output, location, object_mode):
        onset = output.estimated_play_at_monotonic_ns
        if not object_mode and abs(onset-self.onset) <= GROUP_NS:
            return True
        if abs(onset-self.onset) > REARM_NS:
            return False
        if output.diagnostics.get("recognition_reason") == "accepted" and any(
                old.diagnostics.get("recognition_reason") == "accepted" for old, _ in self.observations):
            return False
        return any(_near_recent(onset, location, old.estimated_play_at_monotonic_ns, xy)
                   for old, xy in self.observations)


def _intersects(a, b):
    return (a.x < b.x+b.width and b.x < a.x+a.width
            and a.y < b.y+b.height and b.y < a.y+a.height)


def _near_recent(onset, location, observed_at, other_location):
    return (abs(onset-observed_at) <= REARM_NS
            and max(abs(location[0]-other_location[0]), abs(location[1]-other_location[1])) <= REARM_RADIUS)


class LiveVision:
    """Translate finalized tracks to provisional, single-charge review groups."""

    def __init__(self, pipeline, session_id: str, generation: int, started_ns: int, *, capture_epoch: int = 0):
        self.pipeline = pipeline
        self.session_id = session_id
        self.generation = generation
        self.started_ns = started_ns
        self.capture_epoch = capture_epoch
        self._seen: set[str] = set()
        self._groups: list[_Group] = []
        self._recent: list[tuple[int, tuple[int, int]]] = []

    def _location(self, output: VisionOutput) -> tuple[int, int] | None:
        if ((output.session_id, output.generation, output.profile_id)
                != (self.session_id, self.generation, self.pipeline.profile.profile_id)
                or output.lifecycle_outcome != "FINALIZED"
                or output.estimated_play_at_monotonic_ns < self.started_ns):
            return None
        geometry = output.diagnostics.get("bounds_frame")
        if not geometry:
            return None
        bounds = Rect(**geometry)
        profile = self.pipeline.profile
        roi = profile.rois["arena_event"]
        if (bounds.x < roi.x or bounds.y < roi.y or bounds.x+bounds.width > roi.x+roi.width
                or bounds.y+bounds.height > roi.y+roi.height):
            return None
        if (output.diagnostics.get("recognition_reason") != "accepted"
                and any(_intersects(bounds, mask) for mask in profile.masks.values())):
            return None
        return bounds.x+bounds.width//2, bounds.y+bounds.height//2

    def process(self, captured: ClientFrame) -> tuple[PlaySuggestion, ...]:
        return self.process_audit(captured)[1]

    def process_audit(self, captured: ClientFrame) -> tuple[tuple[VisionOutput, ...], tuple[PlaySuggestion, ...]]:
        profile = self.pipeline.profile
        if (profile.frame_width, profile.frame_height) == LETTERBOXED_CLIENT_SIZE:
            # Same size alone does not imply the supported letterboxed layout.
            left_edge, right_edge = LETTERBOXED_PROTECTED_X
            for start, end in ((0, left_edge), (right_edge, profile.frame_width)):
                border = captured.image[::8, start:end:8]
                visible = np.ones(border.shape[:2], dtype=bool)
                for x1, y1, x2, y2 in captured.sidebar_exclusions:
                    x1, x2 = max(start, x1), min(end, x2)
                    if x1 < x2:
                        visible[(y1+7)//8:(y2+7)//8, (x1-start+7)//8:(x2-start+7)//8] = False
                sample_count = np.count_nonzero(visible)
                if not sample_count or np.count_nonzero((np.max(border, axis=2) > 24) & visible) > sample_count//100:
                    raise CaptureError("UNSUPPORTED_VIEWPORT", "Expected a centered portrait game with dark side bars.")
        frame = FramePacket.create(
            f"{self.session_id}:{captured.sequence}", self.session_id, self.generation,
            captured.captured_ns, captured.sequence, captured.image, profile.profile_id,
        )
        outputs = sorted(self.pipeline.process(frame), key=lambda o: (o.estimated_play_at_monotonic_ns, o.candidate_id))
        if self.capture_epoch:
            # A fresh tracker starts candidate numbering at one after a capture gap.
            outputs = [replace(o, candidate_id=f"resume-{self.capture_epoch}:{o.candidate_id}") for o in outputs]
        for output in outputs:
            if output.insufficient_patch_quality:
                continue  # Keep the raw observation below; it cannot seed or suppress a review.
            location = self._location(output)
            if location is None or output.candidate_id in self._seen:
                continue
            self._seen.add(output.candidate_id)
            onset = output.estimated_play_at_monotonic_ns
            is_object = output.diagnostics.get("recognition_reason") == "accepted"
            if not is_object and any(_near_recent(onset, location, previous, xy) for previous, xy in self._recent):
                continue
            group = next((g for g in self._groups if g.accepts(
                output, location, isinstance(self.pipeline, (ObjectVisionPipeline, CRTrackerPipeline)))), None)
            if group is None:
                group = _Group()
                self._groups.append(group)
            group.observations.append((output, location))

        pending = []
        complete = []
        for group in self._groups:
            if captured.captured_ns < group.onset+SETTLE_NS:
                pending.append(group)
                continue
            event, _ = min(group.observations, key=lambda r: (r[0].estimated_play_at_monotonic_ns, r[0].candidate_id))
            ids = tuple(sorted(entry.candidate_id for entry, _ in group.observations))
            card = event.predicted_card_id
            status = "PROVISIONAL" if card else "UNKNOWN"
            verified = next((o for o, _ in group.observations
                             if o.diagnostics.get("recognition_reason") == "accepted"), None)
            if verified is not None:
                card = verified.predicted_card_id
                status = "PROVISIONAL"
            elif isinstance(self.pipeline, ObjectVisionPipeline):
                card, status = None, "UNKNOWN"
            elif len(ids) > 1:
                card, status = None, "AMBIGUOUS"
            elif card == "goblins":
                # This match uses blue-only development data. Goblin Gang must
                # never be asserted as Goblins using this unvalidated signal.
                card, status = None, "UNKNOWN — CROSS-SIDE GOBLINS MATCH"
            complete.append(PlaySuggestion(f"vision:{self.session_id}:{self.generation}:{event.candidate_id}",
                ids, card, max(o.combined_confidence for o, _ in group.observations),
                (verified.estimated_play_at_monotonic_ns if verified else group.onset)-self.started_ns,
                status, identity_candidate_id=verified.candidate_id if verified else None))
            self._recent.extend((o.estimated_play_at_monotonic_ns, xy) for o, xy in group.observations)
        self._groups = pending
        self._recent = [(n, xy) for n, xy in self._recent if captured.captured_ns-n <= REARM_NS+SETTLE_NS]
        evidence = tuple(output for output in outputs if output.lifecycle_outcome == "FINALIZED"
                         and (output.session_id, output.generation, output.profile_id)
                         == (self.session_id, self.generation, profile.profile_id))
        return evidence, tuple(sorted(complete, key=lambda s: (s.match_time_ns, s.suggestion_id)))

def audit_vision_config() -> dict[str, object]:
    """Freeze live adapter settings; the resource manifest selects the recognition path."""
    defaults = PipelineConfig()
    return {
        "profiles": [{
            "profile_id": profile.profile_id,
            "frame_width": profile.frame_width,
            "frame_height": profile.frame_height,
            "template_manifest_ref": profile.template_manifest_ref,
            "rois": {name: asdict(rect) for name, rect in profile.rois.items()},
            "masks": {name: asdict(rect) for name, rect in profile.masks.items()},
        } for profile in PROFILES.values()],
        "pipeline_version": defaults.config_version,
        "preprocess": dict(defaults.preprocess),
        "candidates": {name: str(value) if type(value) is float else value
                       for name, value in asdict(defaults.candidates).items()},
        "candidate_decimal_encoding": "shortest round-trip decimal string",
        "recognition_minimum_score": str(MINIMUM_SCORE),
        "recognition_minimum_margin": str(MINIMUM_MARGIN),
        "insufficient_patch_quality_route": "RECORD_ONLY",
        "reviewed_object_profile": {"manifest_version": "mvp-red-objects-v1",
                                    "scan_ns": object_vision.SCAN_NS,
                                    "confirm_gap_ns": object_vision.CONFIRM_GAP_NS,
                                    "rearm_ns": object_vision.REARM_NS,
                                    "association_pixels_per_second": object_vision.ASSOCIATION_PIXELS_PER_SECOND,
                                    "search_step": object_vision.SEARCH_STEP},
        "change_threshold": defaults.change_threshold,
        "event_weight_permyriad": defaults.event_weight_permyriad,
        "card_weight_permyriad": defaults.card_weight_permyriad,
        "group_ns": GROUP_NS,
        "settle_ns": SETTLE_NS,
        "rearm_ns": REARM_NS,
        "rearm_radius": REARM_RADIUS,
    }
