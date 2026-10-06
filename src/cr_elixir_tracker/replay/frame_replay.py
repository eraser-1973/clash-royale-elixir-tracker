"""Small offline Vision baseline, to be superseded by Plan 07 evaluation.

Feed recorded packets in strictly increasing capture order to a NEW pipeline
per run/session. The pipeline owns its emitted clock; recorded clocks need a
caller-injected callback in that same capture-time domain. Synthetic clock
latency is not measured processing performance or onset-to-overlay latency.
Annotations are independent inputs, never inferred from Vision predictions.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
import platform
from time import perf_counter_ns

import cv2
import numpy as np

from cr_elixir_tracker.vision.models import FramePacket, VisionOutput, _freeze
from cr_elixir_tracker.vision.pipeline import VisionPipeline


@dataclass(frozen=True, slots=True)
class GroundTruthPlay:
    event_id: str
    onset_ns: int
    card_id: str

    def __post_init__(self):
        if any(type(s) is not str or not s.strip() for s in (self.event_id, self.card_id)):
            raise ValueError("ground truth IDs must be nonempty strings")
        if type(self.onset_ns) is not int or self.onset_ns < 0:
            raise ValueError("ground truth onset must be nonnegative integer nanoseconds")


@dataclass(frozen=True, slots=True)
class BaselineMetrics:
    """None means unavailable/zero denominator, never a perfect default score.

    Recall = matched / annotated plays. Recognition accuracy = correct card /
    matched events (wrong and unknown count as incorrect). Duplicate rate and
    unknown rate use ALL FINALIZED outputs as denominator; CANCELLED excluded.
    Unmatched detections near an already matched GT are duplicates; other
    unmatched detections are reported separately as false positives.
    """

    annotated_count: int | None
    finalized_count: int
    matched_count: int | None
    correct_card_count: int | None
    duplicate_count: int | None
    false_positive_count: int | None
    unknown_count: int
    event_recall: float | None
    duplicate_rate: float | None
    card_recognition_accuracy: float | None
    unknown_rate: float | None


@dataclass(frozen=True, slots=True)
class FrameReplayResult:
    outputs: tuple[VisionOutput, ...]
    processed_fps: float | None
    per_frame_processing_ns: tuple[int, ...]
    onset_to_emitted_ns: tuple[int, ...]
    source_sequence_gaps: tuple[tuple[int, int, int], ...]
    dropped_source_sequence_count: int
    baseline_metrics: BaselineMetrics
    metadata: Mapping[str, object]

    @property
    def duplicate_count(self) -> int | None:
        return self.baseline_metrics.duplicate_count


def _metrics(outputs, annotations, tolerance):
    finalized = [o for o in outputs if o.lifecycle_outcome == "FINALIZED"]
    count = len(finalized)
    unknown = sum(o.predicted_card_id is None for o in finalized)
    unknown_rate = unknown / count if count else None
    if annotations is None:
        return BaselineMetrics(None, count, None, None, None, None, unknown,
                               None, None, None, unknown_rate)
    # Sorted interval matching maximizes cardinality for uniform |onset-GT|
    # tolerance. Earliest admissible pairing preserves feasible later matches;
    # nearest-first can lose them. Card identity intentionally does NOT gate it.
    predictions = sorted(enumerate(finalized), key=lambda item: (item[1].candidate_onset_monotonic_ns, item[0]))
    truth = sorted(enumerate(annotations), key=lambda item: (item[1].onset_ns, item[0]))
    p = g = correct = 0
    matched_predictions, matched_truth = set(), []
    while p < len(predictions) and g < len(truth):
        index, output = predictions[p]
        _, annotation = truth[g]
        onset = output.candidate_onset_monotonic_ns
        if onset < annotation.onset_ns - tolerance:
            p += 1
        elif onset > annotation.onset_ns + tolerance:
            g += 1
        else:
            matched_predictions.add(index)
            matched_truth.append(annotation)
            correct += output.predicted_card_id == annotation.card_id
            p += 1
            g += 1
    duplicates = sum(any(abs(o.candidate_onset_monotonic_ns - gt.onset_ns) <= tolerance
                         for gt in matched_truth)
                     for i, o in enumerate(finalized) if i not in matched_predictions)
    matched = len(matched_predictions)
    return BaselineMetrics(len(annotations), count, matched, correct, duplicates,
                           count - matched - duplicates, unknown,
                           matched / len(annotations) if annotations else None,
                           duplicates / count if count else None,
                           correct / matched if matched else None, unknown_rate)


class FrameReplay:
    def __init__(self, annotations: Iterable[GroundTruthPlay] | None = None, *,
                 tolerance_ns: int = 20_000_000):
        if type(tolerance_ns) is not int or tolerance_ns < 0:
            raise ValueError("tolerance_ns must be nonnegative integer nanoseconds")
        self.annotations = None if annotations is None else tuple(annotations)
        if self.annotations is not None:
            if any(not isinstance(a, GroundTruthPlay) for a in self.annotations):
                raise TypeError("annotations must contain GroundTruthPlay")
            if len({a.event_id for a in self.annotations}) != len(self.annotations):
                raise ValueError("ground truth event IDs must be unique")
        self.tolerance_ns = tolerance_ns

    def run(self, frames: Iterable[FramePacket], pipeline: VisionPipeline) -> FrameReplayResult:
        """Process, without sleeping/resampling or pretending omitted frames exist.

        Per-frame wall elapsed cost times ONLY process(); FPS uses their sum.
        Loading/FramePacket creation/pipeline construction/matching are excluded.
        Gaps count missing source indices strictly between supplied packets;
        missing prefixes/suffixes cannot be inferred. Pipeline validates capture
        order, sequence order and single session/generation/profile context.
        """
        if not isinstance(pipeline, VisionPipeline):
            raise TypeError("pipeline must be VisionPipeline")
        outputs, costs, gaps = [], [], []
        previous = None
        for frame in frames:
            started = perf_counter_ns()
            current = pipeline.process(frame)
            costs.append(perf_counter_ns() - started)
            outputs.extend(current)
            if previous is not None and frame.source_sequence > previous.source_sequence + 1:
                gaps.append((previous.source_sequence, frame.source_sequence,
                             frame.source_sequence - previous.source_sequence - 1))
            previous = frame
        profile, config, recognizer = pipeline.profile, pipeline.config, pipeline.recognizer
        roi = profile.rois[config.roi_name]
        metadata = _freeze({
            "scope": "offline Vision engineering baseline; no Stable Target evaluation",
            "cpu": platform.processor() or platform.machine(),
            "platform": platform.platform(), "python_version": platform.python_version(),
            "numpy_version": np.__version__, "opencv_version": cv2.__version__,
            "opencv_threads": cv2.getNumThreads(),
            "frame_geometry": (profile.frame_width, profile.frame_height),
            "roi_geometry": (roi.x, roi.y, roi.width, roi.height),
            "profile_ref": config.profile_ref, "config_ref": config.config_ref,
            "template_manifest_ref": profile.template_manifest_ref,
            "template_resources": config.template_resources,
            "config_version": config.config_version,
            "config": {"preprocess": config.preprocess, "candidates": asdict(config.candidates),
                       "change_threshold": config.change_threshold,
                       "event_weight_permyriad": config.event_weight_permyriad,
                       "card_weight_permyriad": config.card_weight_permyriad},
            "recognizer_parameters": {"minimum_score": recognizer.minimum_score,
                                      "minimum_margin": recognizer.minimum_margin,
                                      "canonical_size": recognizer.size,
                                      "match_method": recognizer.method_name},
            "match_tolerance_ns": self.tolerance_ns,
            "matching_policy": "maximum-count chronological onset intervals; card-independent",
            "processing_timing": "measured process() wall elapsed only",
            "latency_timing": "FINALIZED onset-to-emitted in caller-supplied capture clock domain",
        })
        return FrameReplayResult(tuple(outputs), len(costs) * 1e9 / sum(costs) if sum(costs) else None,
            tuple(costs), tuple(o.emitted_at_monotonic_ns - o.candidate_onset_monotonic_ns
                               for o in outputs if o.lifecycle_outcome == "FINALIZED"),
            tuple(gaps), sum(gap[2] for gap in gaps),
            _metrics(outputs, self.annotations, self.tolerance_ns), metadata)
