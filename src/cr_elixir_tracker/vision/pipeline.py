"""Capture-time orchestration of the fixed-profile, bounded Vision baseline.

Outputs are observations, not accepted plays or application facts. Confidence
composition is a versioned evidence heuristic, not a calibrated probability.
Create a new pipeline for each run/session/generation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from time import monotonic_ns, perf_counter_ns

import cv2
import numpy as np

from .candidates import CandidateConfig, CandidateOutcome, CandidateTracker
from .models import FramePacket, RecognitionResult, VisionOutput, _freeze
from .preprocess import PreprocessedRoi, change_evidence, preprocess_roi
from .profiles import Rect, VisionProfile
from .recognition import TemplateRecognizer


CONFIDENCE_FORMULA_VERSION = "event-card-permyriad-v1"


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    """Detached parameters and caller-supplied frozen resource provenance.

    Mask rectangles in the profile exclude pixels from birth proposals. Event
    and card weights are integers summing to 10000. Unknown/cancelled outputs
    retain the event confidence as combined confidence, with no card implied.
    """

    preprocess: Mapping[str, object] = field(default_factory=lambda: {
        "gray": True, "blur_kernel": 3, "clahe_clip_x100": 200,
        "clahe_tile_grid": (8, 8), "edge_low": 50, "edge_high": 150,
    })
    candidates: CandidateConfig = field(default_factory=CandidateConfig)
    roi_name: str = "arena_event"
    change_threshold: int = 20
    event_weight_permyriad: int = 6000
    card_weight_permyriad: int = 4000
    config_version: str = "vision-pipeline-v1"
    config_ref: str = "inline-pipeline-config"
    profile_ref: str = "inline-vision-profile"
    template_resources: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("roi_name", "config_version", "config_ref", "profile_ref"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        for name in ("event_weight_permyriad", "card_weight_permyriad"):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= 10_000:
                raise ValueError(f"{name} must be an integer in [0, 10000]")
        if self.event_weight_permyriad + self.card_weight_permyriad != 10_000:
            raise ValueError("confidence weights must sum to 10000")
        if type(self.change_threshold) is not int or not 0 <= self.change_threshold <= 255:
            raise ValueError("change_threshold must be an integer in [0, 255]")
        if not isinstance(self.candidates, CandidateConfig):
            raise TypeError("candidates must be CandidateConfig")
        if not isinstance(self.preprocess, Mapping) or not isinstance(self.template_resources, Mapping):
            raise TypeError("preprocess and template_resources must be mappings")
        object.__setattr__(self, "preprocess", _freeze(self.preprocess))
        object.__setattr__(self, "template_resources", _freeze(self.template_resources))
        # Reuse the shared parameter validator; configuration errors precede state.
        preprocess_roi(np.zeros((8, 8, 3), np.uint8), self.preprocess)


@dataclass(frozen=True, slots=True)
class _CandidateView:
    first_frame: Mapping[str, object]
    best_frame: Mapping[str, object]
    best_bounds: Rect
    patch: np.ndarray
    contrast: float
    sharpness: float
    sequence_gaps: int


def _lineage(frame: FramePacket) -> dict[str, object]:
    return {"frame_id": frame.frame_id, "source_sequence": frame.source_sequence,
            "captured_at_monotonic_ns": frame.captured_at_monotonic_ns,
            "session_id": frame.session_id, "generation": frame.generation,
            "profile_id": frame.profile_id}


def _combined(event: float, recognition: RecognitionResult, config: PipelineConfig) -> float:
    if recognition.predicted_card_id is None:
        return event
    event_part = round(event * 10_000)
    card_part = round(recognition.card_confidence * 10_000)
    return ((config.event_weight_permyriad * event_part
             + config.card_weight_permyriad * card_part + 5000) // 10_000) / 10_000


class VisionPipeline:
    """Single-owner streaming integration; only accumulating patches are kept.

    Best-view ordering uses raw grayscale contrast then Laplacian sharpness;
    ties keep the earliest capture. Recognition applies its own identical
    template/patch normalization to raw BGR, never to the tracker CLAHE patch.
    Stage elapsed times are diagnostics only and excluded from deterministic
    semantic comparisons. All lifecycle decisions use frame capture time.
    """

    def __init__(self, profile: VisionProfile, recognizer: TemplateRecognizer,
                 config: PipelineConfig, *, monotonic_ns: Callable[[], int] = monotonic_ns):
        if not isinstance(profile, VisionProfile):
            raise TypeError("profile must be VisionProfile")
        if not isinstance(recognizer, TemplateRecognizer):
            raise TypeError("recognizer must be TemplateRecognizer")
        if not isinstance(config, PipelineConfig):
            raise TypeError("config must be PipelineConfig")
        if not callable(monotonic_ns):
            raise TypeError("monotonic_ns must be callable")
        if config.roi_name not in profile.rois:
            raise ValueError("configured ROI is absent from profile")
        self.profile, self.recognizer, self.config = profile, recognizer, config
        self._clock = monotonic_ns
        self._tracker = CandidateTracker(config.candidates)
        self._previous: PreprocessedRoi | None = None
        self._last_frame: FramePacket | None = None
        self._views: dict[str, _CandidateView] = {}
        roi = profile.rois[config.roi_name]
        eligible = np.ones((roi.height, roi.width), dtype=bool)
        for mask in profile.masks.values():
            left, top = max(mask.x, roi.x), max(mask.y, roi.y)
            right = min(mask.x + mask.width, roi.x + roi.width)
            bottom = min(mask.y + mask.height, roi.y + roi.height)
            if left < right and top < bottom:
                eligible[top - roi.y:bottom - roi.y, left - roi.x:right - roi.x] = False
        if not np.any(eligible):
            raise ValueError("profile masks exclude the entire configured ROI")
        self._mask = np.frombuffer(eligible.tobytes(), dtype=bool).reshape(eligible.shape)
        self._provenance = _freeze({
            "config_ref": config.config_ref, "profile_ref": config.profile_ref,
            "template_manifest_ref": profile.template_manifest_ref,
            "template_resources": config.template_resources,
            "config_version": config.config_version,
            "confidence_formula_version": CONFIDENCE_FORMULA_VERSION,
            "config": {"preprocess": config.preprocess, "candidates": asdict(config.candidates),
                       "roi_name": config.roi_name, "change_threshold": config.change_threshold,
                       "event_weight_permyriad": config.event_weight_permyriad,
                       "card_weight_permyriad": config.card_weight_permyriad},
            "profile": {"profile_id": profile.profile_id,
                        "frame_width": profile.frame_width, "frame_height": profile.frame_height,
                        "rois": {name: asdict(rect) for name, rect in profile.rois.items()},
                        "masks": {name: asdict(rect) for name, rect in profile.masks.items()}},
            "recognizer_parameters": {"minimum_score": recognizer.minimum_score,
                                      "minimum_margin": recognizer.minimum_margin,
                                      "canonical_size": recognizer.size,
                                      "match_method": recognizer.method_name},
        })

    @property
    def retained_patch_count(self) -> int:
        """Number of accumulating candidate views, bounded by max_tracks."""
        return len(self._views)

    def _observe(self, outcome: CandidateOutcome, frame: FramePacket,
                 roi: np.ndarray, sequence_gap: int) -> _CandidateView:
        old = self._views.get(outcome.candidate_id)
        # Missing/ambiguous frames cannot replace a previously observed view.
        if (old is not None and (outcome.last_evidence_captured_at_monotonic_ns
                                 != frame.captured_at_monotonic_ns
                                 or outcome.diagnostics["ambiguity"])):
            view = _CandidateView(old.first_frame, old.best_frame, old.best_bounds,
                                  old.patch, old.contrast, old.sharpness,
                                  old.sequence_gaps + sequence_gap)
        else:
            bounds = outcome.bounds
            raw = roi[bounds.y:bounds.y + bounds.height, bounds.x:bounds.x + bounds.width]
            gray = cv2.cvtColor(raw, cv2.COLOR_BGR2GRAY)
            contrast = float(np.std(gray))
            sharpness = float(np.var(cv2.Laplacian(gray, cv2.CV_64F)))
            if old is None or (contrast, sharpness) > (old.contrast, old.sharpness):
                owned = np.frombuffer(raw.tobytes(), dtype=np.uint8).reshape(raw.shape)
                view = _CandidateView(_freeze(_lineage(frame)) if old is None else old.first_frame,
                                      _freeze(_lineage(frame)), bounds, owned, contrast, sharpness,
                                      sequence_gap if old is None else old.sequence_gaps + sequence_gap)
            else:
                view = _CandidateView(old.first_frame, old.best_frame, old.best_bounds,
                                      old.patch, old.contrast, old.sharpness,
                                      old.sequence_gaps + sequence_gap)
        self._views[outcome.candidate_id] = view
        return view

    def process(self, frame: FramePacket) -> tuple[VisionOutput, ...]:
        if not isinstance(frame, FramePacket):
            raise TypeError("frame must be FramePacket")
        self.profile.validate_frame(frame)
        previous_frame = self._last_frame
        if previous_frame is not None:
            if (frame.session_id, frame.generation) != (previous_frame.session_id, previous_frame.generation):
                raise ValueError("session/generation changed; create a new pipeline")
            if frame.source_sequence <= previous_frame.source_sequence:
                raise ValueError("source_sequence must strictly increase")
            if frame.captured_at_monotonic_ns <= previous_frame.captured_at_monotonic_ns:
                raise ValueError("capture time must strictly increase")
        sequence_gap = 0 if previous_frame is None else frame.source_sequence - previous_frame.source_sequence - 1
        capture_gap = 0 if previous_frame is None else frame.captured_at_monotonic_ns - previous_frame.captured_at_monotonic_ns
        started = perf_counter_ns()
        roi = self.profile.crop(frame, self.config.roi_name)
        current = preprocess_roi(roi, self.config.preprocess)
        preprocessed_at = perf_counter_ns()
        # First capture provides the baseline and establishes the tracker clock.
        evidence = change_evidence(current if self._previous is None else self._previous,
                                   current, self._mask, threshold=self.config.change_threshold)
        changed_at = perf_counter_ns()
        outcomes = self._tracker.update(frame.captured_at_monotonic_ns, evidence)
        tracked_at = perf_counter_ns()
        self._previous, self._last_frame = current, frame
        stages = {"preprocess": preprocessed_at - started, "change": changed_at - preprocessed_at,
                  "track": tracked_at - changed_at, "recognize": 0}
        outputs = []
        for outcome in outcomes:
            if outcome.kind not in ("ACCUMULATING", "FINALIZED", "CANCELLED"):
                self._views.pop(outcome.candidate_id, None)
                continue
            view = self._observe(outcome, frame, roi, sequence_gap)
            if outcome.kind == "ACCUMULATING":
                continue
            self._views.pop(outcome.candidate_id, None)
            recognition = RecognitionResult(None, 0.0, (), 0.0, {"reason": "not_finalized"})
            recognition_duration = 0
            if outcome.kind == "FINALIZED":
                recognition_started = perf_counter_ns()
                recognition = self.recognizer.recognize(view.patch)
                recognition_duration = perf_counter_ns() - recognition_started
            roi_bounds = self.profile.rois[self.config.roi_name]
            bounds = outcome.bounds
            diagnostics = {
                **self._provenance, "candidate": outcome.diagnostics,
                "observed_evidence_ns": outcome.observed_evidence_ns,
                "source_frame": _lineage(frame), "candidate_first_frame": view.first_frame,
                "best_patch_frame": view.best_frame, "best_patch_bounds_roi": asdict(view.best_bounds),
                "best_patch_quality": {"contrast": view.contrast, "sharpness": view.sharpness},
                "bounds_roi": asdict(bounds),
                "bounds_frame": asdict(Rect(bounds.x + roi_bounds.x, bounds.y + roi_bounds.y,
                                           bounds.width, bounds.height)),
                "source_sequence_gap": sequence_gap,
                "candidate_source_sequence_gaps": view.sequence_gaps,
                "capture_interval_ns": capture_gap,
                "stage_durations_ns": {**stages, "recognize": recognition_duration},
                "recognition": recognition.diagnostics, "recognition_margin": recognition.margin,
                "changed_ratio": evidence.changed_ratio,
                "component_geometry": tuple(asdict(component) for component in evidence.components),
                "tracker_track_count": self._tracker.track_count,
            }
            outputs.append(VisionOutput(
                frame_id=frame.frame_id, candidate_id=outcome.candidate_id,
                session_id=frame.session_id, generation=frame.generation,
                source_sequence=frame.source_sequence, profile_id=frame.profile_id,
                first_observed_at_monotonic_ns=view.first_frame["captured_at_monotonic_ns"],
                candidate_onset_monotonic_ns=outcome.candidate_onset_monotonic_ns,
                estimated_play_at_monotonic_ns=outcome.candidate_onset_monotonic_ns,
                last_evidence_captured_at_monotonic_ns=outcome.last_evidence_captured_at_monotonic_ns,
                captured_at_monotonic_ns=frame.captured_at_monotonic_ns,
                emitted_at_monotonic_ns=self._clock(), evidence_duration_ns=outcome.evidence_duration_ns,
                lifecycle_outcome=outcome.kind, predicted_card_id=recognition.predicted_card_id,
                event_confidence=outcome.event_confidence, card_confidence=recognition.card_confidence,
                combined_confidence=_combined(outcome.event_confidence, recognition, self.config),
                top_scores=recognition.top_scores, diagnostics=diagnostics,
            ))
        return tuple(outputs)
