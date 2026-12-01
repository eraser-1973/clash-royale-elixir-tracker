"""Turn CRTracker deployment cues and nearby units into opponent play evidence."""

from dataclasses import asdict, dataclass
from math import hypot
from time import monotonic_ns

from cr_elixir_tracker.vision.models import VisionOutput
from cr_elixir_tracker.vision.profiles import Rect
from .cr_tracker_detector import Unit


CARD_BY_UNIT = {
    "giant": "giant", "baby-dragon": "baby_dragon", "musketeer": "musketeer",
    "cannon": "cannon", "bomber": "bomber", "mini-pekka": "mini_pekka",
    "goblin": "goblins", "minion": "minions",
    "knight": "knight", "inferno-tower": "inferno_tower",
}
GROUP_SIZE = {"goblins": 4, "minions": 3}
OPPONENT = 1
SCAN_NS = 100_000_000
CUE_EXPIRY_NS = 600_000_000
MAX_DEPLOYMENT_NS = 2_800_000_000
RECENT_UNIT_NS = 550_000_000
UNIT_STEP_LIMIT = 42
GOBLINS_OBSERVATION_NS = 400_000_000
STATIONARY_UNITS = frozenset({"cannon", "inferno-tower"})
BUILDING_RECENT_NS = 750_000_000
BUILDING_STEP_LIMIT = 18
CUE_RADIUS = 45
UNIT_RADIUS = 74


def _center(unit):
    left, top, right, bottom = unit.box
    return (left + right) / 2, (top + bottom) / 2


def _distance(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


@dataclass(slots=True)
class _Cue:
    first_ns: int
    last_ns: int
    location: tuple[float, float]
    score: float
    emitted: bool = False
    seen_card: str | None = None
    spear_goblin_seen: bool = False
    goblin_evidence: "_GoblinEvidence | None" = None


@dataclass(slots=True, eq=False)
class _Track:
    unit: Unit
    first_ns: int
    last_ns: int
    charged: bool = False
    sightings: int = 1


@dataclass(slots=True)
class _GoblinEvidence:
    tracks: frozenset[_Track]
    first_ns: int
    unit: Unit
    frame_id: str
    sightings: int = 1


class CRTrackerPipeline:
    def __init__(self, profile, detect, *, enabled_cards=None):
        self.profile = profile
        self.detect = detect
        self.card_by_unit = {
            label: card for label, card in CARD_BY_UNIT.items()
            if enabled_cards is None or card in enabled_cards
        }
        self.arena = Rect(636 if profile.frame_width == 1920 else 13, 85, 648, 840)
        self._last_scan = None
        self._cues: list[_Cue] = []
        self._tracks: list[_Track] = []
        self._next_id = 0

    def _track_units(self, hits, now):
        self._tracks = [
            track for track in self._tracks
            if now - track.last_ns <= (
                BUILDING_RECENT_NS if track.unit.label in STATIONARY_UNITS else RECENT_UNIT_NS
            )
        ]
        for unit in hits:
            if unit.side != OPPONENT or unit.label not in self.card_by_unit:
                continue
            location = _center(unit)
            step_limit = BUILDING_STEP_LIMIT if unit.label in STATIONARY_UNITS else UNIT_STEP_LIMIT
            compatible = (track for track in self._tracks
                          if track.unit.label == unit.label and track.last_ns < now
                          and _distance(_center(track.unit), location) <= step_limit)
            track = min(compatible, key=lambda t: _distance(_center(t.unit), location), default=None)
            if track is None:
                self._tracks.append(_Track(unit, now, now))
            else:
                track.unit, track.last_ns = unit, now
                track.sightings += 1

    def _nearby_card(self, hits, cue, now):
        nearby = [track for track in self._tracks if track.last_ns == now and not track.charged
                  and track.first_ns >= cue.first_ns
                  and _distance(_center(track.unit), cue.location) <= UNIT_RADIUS]
        cue.spear_goblin_seen |= any(
            unit.label == "spear-goblin" and unit.side == OPPONENT
            and _distance(_center(unit), cue.location) <= UNIT_RADIUS for unit in hits
        )
        if cue.spear_goblin_seen:
            nearby = [track for track in nearby if track.unit.label != "goblin"]
        by_card = {}
        for track in nearby:
            card = self.card_by_unit[track.unit.label]
            by_card.setdefault(card, []).append(track)
        qualified = [(card, tracks) for card, tracks in by_card.items()
                     if len(tracks) == GROUP_SIZE.get(card, 1)]
        if len(qualified) == 1:
            return qualified[0]
        return None

    def _confirm_goblins(self, cue, match, frame):
        now = frame.captured_at_monotonic_ns
        if cue.spear_goblin_seen:
            cue.goblin_evidence = None
            return None
        evidence = cue.goblin_evidence
        if match is not None:
            card, tracks = match
            if card != "goblins":
                cue.goblin_evidence = None
                return None
            group = frozenset(tracks)
            unit = min((track.unit for track in group), key=lambda hit: (hit.score, hit.box))
            if evidence is None or evidence.tracks != group:
                cue.goblin_evidence = _GoblinEvidence(group, now, unit, frame.frame_id)
                return None
            evidence.sightings += 1
            evidence.unit, evidence.frame_id = unit, frame.frame_id
        if (evidence is None or evidence.sightings < 2
                or now - evidence.first_ns < GOBLINS_OBSERVATION_NS
                or any(track.charged for track in evidence.tracks)
                or sum(track.last_ns == now for track in evidence.tracks) < 2):
            return None
        return "goblins", evidence.tracks, evidence.unit, evidence.frame_id

    def process(self, frame):
        now = frame.captured_at_monotonic_ns
        if self._last_scan is not None and now - self._last_scan < SCAN_NS:
            return ()
        baseline = self._last_scan is None or now - self._last_scan > CUE_EXPIRY_NS
        self._last_scan = now
        self._cues = [cue for cue in self._cues if now - cue.last_ns <= CUE_EXPIRY_NS]
        roi = self.arena
        hits = self.detect(frame.image[roi.y:roi.y+roi.height, roi.x:roi.x+roi.width])
        if baseline:
            self._tracks.clear()
        self._track_units(hits, now)
        play_region = self.profile.rois["arena_event"]
        for hit in hits:
            if hit.label != "clock" or hit.side != OPPONENT:
                continue
            x, y = _center(hit)
            if not (play_region.x <= x + roi.x < play_region.x + play_region.width
                    and play_region.y <= y + roi.y < play_region.y + play_region.height):
                continue
            location = x, y
            cue = next((c for c in self._cues if _distance(c.location, location) <= CUE_RADIUS), None)
            if cue is None:
                self._cues.append(_Cue(now, now, location, hit.score, emitted=baseline))
            else:
                cue.last_ns = now
                cue.score = max(cue.score, hit.score)

        outputs = []
        for cue in self._cues:
            if cue.emitted or not 0 < now - cue.first_ns <= MAX_DEPLOYMENT_NS:
                continue
            match = self._nearby_card(hits, cue, now)
            previous = cue.seen_card
            cue.seen_card = match[0] if match is not None else None
            goblins = self._confirm_goblins(cue, match, frame)
            if goblins is not None:
                card, tracks, unit, recognition_frame_id = goblins
            else:
                if match is None or match[0] == "goblins":
                    continue
                card, tracks = match
                if tracks[0].unit.label in STATIONARY_UNITS:
                    if tracks[0].sightings < 2:
                        continue
                elif card != previous:
                    continue
                unit = min((track.unit for track in tracks), key=lambda hit: hit.score)
                recognition_frame_id = frame.frame_id
            for track in tracks:
                track.charged = True
            bounds = self._output_rect(cue, play_region)
            recognition_bounds = Rect(unit.box[0]+roi.x, unit.box[1]+roi.y,
                                      unit.box[2]-unit.box[0], unit.box[3]-unit.box[1])
            cue.emitted = True
            self._next_id += 1
            outputs.append(VisionOutput(
                frame_id=frame.frame_id, candidate_id=f"cr-tracker-{self._next_id}",
                session_id=frame.session_id, generation=frame.generation,
                source_sequence=frame.source_sequence, profile_id=frame.profile_id,
                first_observed_at_monotonic_ns=cue.first_ns,
                candidate_onset_monotonic_ns=cue.first_ns,
                estimated_play_at_monotonic_ns=cue.first_ns,
                last_evidence_captured_at_monotonic_ns=now, captured_at_monotonic_ns=now,
                emitted_at_monotonic_ns=max(now, monotonic_ns()), evidence_duration_ns=now-cue.first_ns,
                lifecycle_outcome="FINALIZED", predicted_card_id=card,
                event_confidence=cue.score, card_confidence=unit.score,
                combined_confidence=min(cue.score, unit.score), top_scores=((card, unit.score),),
                diagnostics={"bounds_frame": asdict(bounds), "recognition_bounds_frame": asdict(recognition_bounds),
                             "recognition_frame_id": recognition_frame_id, "recognition_reason": "accepted"},
            ))
        return tuple(outputs)

    def _output_rect(self, cue, play_region):
        # LiveVision groups plays at the deployment cue, while audit retains the unit box.
        x = min(round(cue.location[0]) + self.arena.x, play_region.x + play_region.width - 1)
        y = min(round(cue.location[1]) + self.arena.y, play_region.y + play_region.height - 1)
        return Rect(x, y, 1, 1)

