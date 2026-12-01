"""Search the opponent arena at reviewed object sizes. Keep motion evidence intact."""
from dataclasses import asdict, dataclass
from time import monotonic_ns

import cv2

from cr_elixir_tracker.vision.models import VisionOutput
from cr_elixir_tracker.vision.pipeline import VisionPipeline
from cr_elixir_tracker.vision.profiles import Rect


SCAN_NS = 100_000_000
CONFIRM_GAP_NS = 350_000_000
REARM_NS = 1_200_000_000
SEARCH_STEP = 3
ASSOCIATION_PIXELS_PER_SECOND = 100


def _center_delta(a, b):
    return abs(2*(a.x-b.x)+a.width-b.width), abs(2*(a.y-b.y)+a.height-b.height)


def _near(a, b, travel=0):
    dx, dy = _center_delta(a, b)
    return dx <= max(a.width, b.width)+2*travel and dy <= max(a.height, b.height)+2*travel


@dataclass
class _Track:
    card: str
    box: Rect
    onset: int
    seen: int
    reported: bool


class ObjectVisionPipeline(VisionPipeline):
    def __init__(self, profile, recognizer, config, manifest):
        super().__init__(profile, recognizer, config)
        dimensions = {}
        for card in manifest["cards"]:
            for entry in card["templates"]:
                x1, y1, x2, y2 = entry["bbox_xyxy_half_open"]
                width, height = x2-x1, y2-y1
                if entry["side"] != "TOP_RED" or not (16 <= width <= 200 and 16 <= height <= 200):
                    raise ValueError("Unsupported red object template geometry")
                dimensions[entry["path"]] = width, height
        self.search_templates = []
        for card, path, pixels in recognizer.template_images():
            width, height = dimensions[path]
            coarse = cv2.resize(pixels, (round(width / SEARCH_STEP), round(height / SEARCH_STEP)),
                                interpolation=cv2.INTER_AREA)
            self.search_templates.append((card, width, height, coarse))
        self._object_tracks = []
        self._last_scan = None
        self._next_object_id = 0

    def _objects(self, frame):
        roi = self.profile.rois[self.config.roi_name]
        arena = self.profile.crop(frame, self.config.roi_name)
        gray = cv2.cvtColor(arena, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, None, fx=1/SEARCH_STEP, fy=1/SEARCH_STEP, interpolation=cv2.INTER_AREA)
        proposals = []
        for card, width, height, template in self.search_templates:
            scores = cv2.matchTemplate(small, template, cv2.TM_CCOEFF_NORMED)
            # Consider two spatially separate instances per template.
            for _ in range(2):
                _, score, _, (col, row) = cv2.minMaxLoc(scores)
                if score < self.recognizer.minimum_score:
                    break
                x, y = col*SEARCH_STEP, row*SEARCH_STEP
                h, w = template.shape
                scores[max(0,row-h//2):row+h//2+1, max(0,col-w//2):col+w//2+1] = -1
                if x+width > roi.width or y+height > roi.height:
                    continue
                box = Rect(roi.x+x, roi.y+y, width, height)
                cx, cy = box.x+width//2, box.y+height//2
                if any(m.x <= cx < m.x+m.width and m.y <= cy < m.y+m.height for m in self.profile.masks.values()):
                    continue
                proposals.append((score, card, box))
        hits = []
        for score, card, box in sorted(proposals, key=lambda p: -p[0]):
            if any(_near(box, b) for _, b, _ in hits):
                continue
            patch = frame.image[box.y:box.y+box.height, box.x:box.x+box.width]
            identity = self.recognizer.recognize(patch)
            if identity.predicted_card_id == card:
                hits.append((score, box, identity))
        return hits

    def process(self, frame):
        outputs = list(super().process(frame))
        now = frame.captured_at_monotonic_ns
        if self._last_scan is not None and now-self._last_scan < SCAN_NS:
            return tuple(outputs)
        baseline = self._last_scan is None or now-self._last_scan > REARM_NS
        self._last_scan = now
        self._object_tracks = [t for t in self._object_tracks if now-t.seen <= REARM_NS]
        for score, box, identity in self._objects(frame):
            card = identity.predicted_card_id
            compatible = (t for t in self._object_tracks if t.card == card and t.seen != now
                          and _near(t.box, box, (now-t.seen)*ASSOCIATION_PIXELS_PER_SECOND//1_000_000_000))
            track = min(compatible, key=lambda t: sum(_center_delta(t.box, box)), default=None)
            if track is None:
                self._object_tracks.append(_Track(card, box, now, now, baseline))
                continue
            if now-track.seen > CONFIRM_GAP_NS and not track.reported:
                track.onset = now
            track.box, track.seen = box, now
            if track.reported or track.onset == now:
                continue
            track.reported = True
            self._next_object_id += 1
            outputs.append(VisionOutput(
                frame_id=frame.frame_id, candidate_id=f"red-object-{self._next_object_id}",
                session_id=frame.session_id, generation=frame.generation, profile_id=frame.profile_id,
                source_sequence=frame.source_sequence, first_observed_at_monotonic_ns=track.onset,
                candidate_onset_monotonic_ns=track.onset, estimated_play_at_monotonic_ns=track.onset,
                last_evidence_captured_at_monotonic_ns=now, captured_at_monotonic_ns=now,
                emitted_at_monotonic_ns=max(now, monotonic_ns()), evidence_duration_ns=now-track.onset,
                lifecycle_outcome="FINALIZED", predicted_card_id=card, card_confidence=identity.card_confidence,
                event_confidence=score, combined_confidence=(score*self.config.event_weight_permyriad
                    +identity.card_confidence*self.config.card_weight_permyriad)/10000,
                top_scores=identity.top_scores, diagnostics={
                    "bounds_frame":asdict(box), "recognition_bounds_frame":asdict(box),
                    "recognition_reason":"accepted", "recognition_margin":identity.margin,
                    "recognition_frame_id":frame.frame_id, "localization_score":score,
                }))
        return tuple(outputs)
