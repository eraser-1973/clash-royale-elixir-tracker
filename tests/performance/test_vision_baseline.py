"""Warmed synthetic large-ROI feasibility cost, not real-game target evidence."""

from dataclasses import asdict
import json
from math import ceil
from statistics import median


def nearest_rank_p95(values):
    return sorted(values)[ceil(0.95 * len(values)) - 1]


def test_warmed_vision_processing_baseline(golden_sequence):
    settings = golden_sequence.manifest["performance"]
    # A fresh pipeline for every replay prevents prior-session tracking leakage.
    # Warm-up runs are excluded; packets/resources are loaded before all timing.
    for _ in range(settings["warmup_runs"]):
        golden_sequence.run()
    runs = [golden_sequence.run() for _ in range(settings["measured_runs"])]
    frame_ms = [cost / 1e6 for run in runs for cost in run.per_frame_processing_ns]
    run_ms = [sum(run.per_frame_processing_ns) / 1e6 for run in runs]
    fps = [run.processed_fps for run in runs]
    result = runs[-1]
    measured = {
        "scope": "synthetic fixed-profile placeholder cards, not held-out/generalization/Stable Target",
        "timing_scope": "Measured wall elapsed process() only; excludes loading, construction and matching",
        "warmup_runs": settings["warmup_runs"], "measured_runs": len(runs),
        "frame_sample_count": len(frame_ms),
        "frame_ms_median": median(frame_ms), "frame_ms_p95": nearest_rank_p95(frame_ms),
        "run_ms_median": median(run_ms), "run_ms_p95": nearest_rank_p95(run_ms),
        "processed_fps_median": median(fps), "processed_fps_p95": nearest_rank_p95(fps),
        "percentile_definition": "nearest rank ceil(0.95 * sample count)",
        "baseline_metrics": asdict(result.baseline_metrics),
        "onset_to_emitted_ns": result.onset_to_emitted_ns,
        "latency_kind": golden_sequence.manifest["latency_kind"],
        "hashes": golden_sequence.manifest["hashes"],
        "environment": {key: result.metadata[key] for key in (
            "cpu", "platform", "python_version", "numpy_version", "opencv_version",
            "opencv_threads", "frame_geometry", "roi_geometry")},
        "feasibility_ceiling_ms_per_frame": settings["maximum_p95_ms_per_frame"],
        "ceiling_scope": settings["ceiling_scope"],
    }
    print("VISION_BASELINE " + json.dumps(measured, sort_keys=True))
    assert len(frame_ms) == 98
    assert all(run.baseline_metrics.event_recall == 1.0 for run in runs)
    assert all(run.baseline_metrics.card_recognition_accuracy == 1.0 for run in runs)
    assert all(run.duplicate_count == 0 for run in runs)
    assert measured["frame_ms_p95"] < settings["maximum_p95_ms_per_frame"]
