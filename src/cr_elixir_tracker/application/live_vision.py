"""Fixed client profiles and provisional suggestions from the existing Vision pipeline."""

from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from cr_elixir_tracker.capture.client import CaptureError, ClientFrame
from cr_elixir_tracker.vision.models import FramePacket, VisionOutput
from cr_elixir_tracker.vision.pipeline import PipelineConfig, VisionPipeline
from cr_elixir_tracker.vision.profiles import Rect, VisionProfile
from cr_elixir_tracker.vision.recognition import TemplateRecognizer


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
    (1920, 1200): VisionProfile("mvp-letterboxed-1920x1200", 1920, 1200,
                              {"arena_event": replace(_ARENA, x=_ARENA.x + 623)}, "mvp-provisional-v1",
                              {f"tower_{i}": replace(rect, x=rect.x+623) for i, rect in enumerate(_STATIC_TOWERS)}),
}
GROUP_NS = 450_000_000
# Hold until the unchanged 240 ms track deadline and 100 ms allowed sampling
# gap have passed, so related tracks can settle before one review is shown.
SETTLE_NS = GROUP_NS + 340_000_000
REARM_NS = 750_000_000
REARM_RADIUS = 100


def make_pipeline(size: tuple[int, int], root: Path, allowed_cards=frozenset()) -> VisionPipeline:
    profile = PROFILES[size]
    encoded = (root / "manifest.json").read_bytes()
    manifest = json.loads(encoded)
    enabled = {card["card_id"] for card in manifest["cards"] if card["enabled"]}
    if allowed_cards and enabled != set(allowed_cards):
        raise ValueError("Provisional templates must match the enabled MVP card catalog.")
    recognizer = TemplateRecognizer.load(manifest, root)
    resources = {entry["path"]: {"sha256": entry["sha256"], "status": entry["status"]}
                 for card in manifest["cards"] for entry in card["templates"]}
    return VisionPipeline(profile, recognizer, PipelineConfig(
        config_ref="live-mvp-v1", profile_ref=profile.profile_id,
        template_resources={"manifest_sha256": sha256(encoded).hexdigest(), "assets": resources},
    ))


@dataclass(frozen=True, slots=True)
class PlaySuggestion:
    suggestion_id: str
    candidate_ids: tuple[str, ...]
    card_id: str | None
    confidence: float
    match_time_ns: int
    status: str
    side: str = "TOP_RED"


@dataclass(slots=True)
class _Group:
    observations: list[tuple[VisionOutput, tuple[int, int]]] = field(default_factory=list)

    @property
    def onset(self):
        return min(output.estimated_play_at_monotonic_ns for output, _ in self.observations)


def _intersects(a, b):
    return (a.x < b.x+b.width and b.x < a.x+a.width
            and a.y < b.y+b.height and b.y < a.y+a.height)


def _near_recent(onset, location, observed_at, other_location):
    return (abs(onset-observed_at) <= REARM_NS
            and max(abs(location[0]-other_location[0]), abs(location[1]-other_location[1])) <= REARM_RADIUS)


class LiveVision:
    """Translate finalized tracks to provisional, single-charge review groups."""

    def __init__(self, pipeline, session_id: str, generation: int, started_ns: int):
        self.pipeline = pipeline
        self.session_id = session_id
        self.generation = generation
        self.started_ns = started_ns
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
        if any(_intersects(bounds, mask) for mask in profile.masks.values()):
            return None
        return bounds.x+bounds.width//2, bounds.y+bounds.height//2

    def process(self, captured: ClientFrame) -> tuple[PlaySuggestion, ...]:
        profile = self.pipeline.profile
        if profile.frame_width == 1920:
            # Same size alone does not imply the supported letterboxed layout.
            for border in (captured.image[::8, 0:610:8], captured.image[::8, 1310::8]):
                if np.count_nonzero(np.max(border, axis=2) > 24) > border.shape[0]*border.shape[1]//100:
                    raise CaptureError("UNSUPPORTED_VIEWPORT", "Expected a centered portrait game with dark side bars.")
        frame = FramePacket.create(
            f"{self.session_id}:{captured.sequence}", self.session_id, self.generation,
            captured.captured_ns, captured.sequence, captured.image, profile.profile_id,
        )
        outputs = sorted(self.pipeline.process(frame), key=lambda o: (o.estimated_play_at_monotonic_ns, o.candidate_id))
        for output in outputs:
            location = self._location(output)
            if location is None or output.candidate_id in self._seen:
                continue
            self._seen.add(output.candidate_id)
            onset = output.estimated_play_at_monotonic_ns
            if any(_near_recent(onset, location, previous, xy) for previous, xy in self._recent):
                continue
            group = next((g for g in self._groups if abs(onset-g.onset) <= GROUP_NS
                          or (abs(onset-g.onset) <= REARM_NS and any(
                              _near_recent(onset, location, member.estimated_play_at_monotonic_ns, xy)
                              for member, xy in g.observations))), None)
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
            if len(ids) > 1:
                card, status = None, "AMBIGUOUS"
            elif card == "goblins":
                # This match uses blue-only development data. Goblin Gang must
                # never be asserted as Goblins using this unvalidated signal.
                card, status = None, "UNKNOWN — CROSS-SIDE GOBLINS MATCH"
            complete.append(PlaySuggestion(f"vision:{self.session_id}:{self.generation}:{event.candidate_id}",
                ids, card, max(o.combined_confidence for o, _ in group.observations),
                group.onset-self.started_ns, status))
            self._recent.extend((o.estimated_play_at_monotonic_ns, xy) for o, xy in group.observations)
        self._groups = pending
        self._recent = [(n, xy) for n, xy in self._recent if captured.captured_ns-n <= REARM_NS+SETTLE_NS]
        return tuple(sorted(complete, key=lambda s: (s.match_time_ns, s.suggestion_id)))

