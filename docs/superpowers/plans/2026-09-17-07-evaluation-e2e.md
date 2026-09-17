# Evaluation and End-to-End Validation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建立版本化 Ground Truth、录像对齐、三层评估、自动报告和 Feasibility/Stable Target gates。

**Architecture:** Evaluation Run 显式绑定输入 Session/cutoff、模式、算法配置、资源与 ground truth 版本。Vision、Timeline、Clock restore 和 Elixir 复用生产 Core API，指标计算与 Side Panel 完全解耦。

**Tech Stack:** Python 3.12、pytest、OpenCV/NumPy、标准库 statistics/json/csv/html

**Spec:** `docs/superpowers/specs/2026-09-17-clash-royale-elixir-tracker-design.md`

## Global Constraints

- 对手视角真实圣水是独立 ground truth；人工修正 Timeline 不能替代它。
- 报告区分 Vision、Event-corrected、End-to-End 以及 Raw/Auto Accepted/Human Corrected。
- Ground truth、对齐、匹配、指标阈值均版本化。
- 有 capture gap 或审计不完整的 Session 不可作为完整 End-to-End 样本。
- Time Sync ground-truth error 与 OCR residual 分开。
- Faithful Replay 使用现场实际处理帧；Full-video 是新的 Evaluation Run。
- Target Metrics 是目标，不写成绝对产品保证。

---

### Task 1: Evaluation Run, Ground Truth, and Result Models

**Files:**
- Create: `src/cr_elixir_tracker/evaluation/__init__.py`
- Create: `src/cr_elixir_tracker/evaluation/models.py`
- Test: `tests/unit/evaluation/test_models.py`

**Interfaces:**
- Consumes: `EvaluationRunSpec`, `GroundTruthDataset`, `ReferenceEventTimeline`.
- Produces: validated `EvaluationResult` carrying input/config/resource/ground-truth/matching versions and hashes.

- [ ] **Step 1: Write the failing test**

```python
import pytest
from cr_elixir_tracker.evaluation.models import EvaluationMode, EvaluationRunSpec

def test_full_video_run_requires_video_and_new_config_refs():
    with pytest.raises(ValueError, match="video_source_ref"):
        EvaluationRunSpec(run_id="run-1", mode=EvaluationMode.FULL_VIDEO,
                          session_id="session-1", audit_cutoff=10,
                          video_source_ref=None, config_refs={}, ground_truth_ref="gt-v1")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/evaluation/test_models.py -v`  
Expected: FAIL with missing evaluation package.

- [ ] **Step 3: Write minimal implementation**

Define frozen enums/models for `AUDIT_ONLY`, `FAITHFUL_PROCESSED_FRAMES`, `FULL_VIDEO`; GT play events, GT elixir samples, alignment anchors, processed-frame manifest and report sections. Require audit cutoff for all runs, processed manifest for faithful mode, source video/config for full-video, and canonical hashes for every external input.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/evaluation/test_models.py -v && python -m pytest -q`  
Expected: PASS for all mode invariants and immutable result models.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/evaluation tests/unit/evaluation/test_models.py
git commit -m "feat: define versioned evaluation runs"
```

### Task 2: Dual-view Timeline Alignment

**Files:**
- Create: `src/cr_elixir_tracker/evaluation/alignment.py`
- Test: `tests/unit/evaluation/test_alignment.py`

**Interfaces:**
- Consumes: `fit_alignment(anchors: Sequence[AlignmentAnchor]) -> AlignmentModel`.
- Produces: integer offset/drift mapping `source_time_to_match_time(ns)`, residuals and alignment health.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.evaluation.alignment import AlignmentAnchor, fit_alignment

def test_integer_alignment_maps_both_validated_anchors():
    model = fit_alignment((AlignmentAnchor(1_000, 0), AlignmentAnchor(11_000, 10_010)))
    assert model.source_time_to_match_time(1_000) == 0
    assert model.source_time_to_match_time(11_000) == 10_010
    assert model.max_anchor_residual_ns == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/evaluation/test_alignment.py -v`  
Expected: FAIL with missing alignment module.

- [ ] **Step 3: Write minimal implementation**

Represent mapping with integer numerator/denominator and anchors, not float regression. One anchor permits offset-only degraded health; two or more fit endpoint drift and calculate every anchor residual. Reject non-increasing source anchors, backward mapped match time and residual above configured limit. Store model version and manual validation notes.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/evaluation/test_alignment.py -v && python -m pytest -q`  
Expected: PASS for offset-only, drift, bad ordering and health threshold.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/evaluation/alignment.py tests/unit/evaluation/test_alignment.py
git commit -m "feat: align captured views with integer time maps"
```

### Task 3: One-to-one Event Matching and Vision Metrics

**Files:**
- Create: `src/cr_elixir_tracker/evaluation/matching.py`
- Create: `src/cr_elixir_tracker/evaluation/metrics.py`
- Test: `tests/unit/evaluation/test_event_metrics.py`

**Interfaces:**
- Consumes: `match_events(detections, ground_truth, MatchingPolicy) -> EventMatches`.
- Produces: recall, precision, false-positive rate, miss rate, duplicate rate, recognition/per-card accuracy and confidence bins.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.evaluation.matching import MatchingPolicy, match_events
from cr_elixir_tracker.evaluation.metrics import calculate_vision_metrics

def test_second_detection_of_same_ground_truth_counts_as_duplicate(event_fixture):
    matches = match_events(event_fixture.two_detections, event_fixture.one_ground_truth,
                           MatchingPolicy("match-v1", tolerance_ns=500_000_000))
    metrics = calculate_vision_metrics(matches)
    assert metrics.true_positive_count == 1
    assert metrics.duplicate_count == 1
    assert metrics.duplicate_rate == 0.5
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/evaluation/test_event_metrics.py -v`  
Expected: FAIL with missing matching/metrics modules.

- [ ] **Step 3: Write minimal implementation**

Build candidate pairs within tolerance, sort by absolute time delta then stable detection/GT IDs, greedily assign one-to-one. Additional detections nearest an already matched GT within duplicate window are duplicates; remaining detections are false positives, remaining GT are misses. Recognition accuracy denominator is matched detections with GT card labels. Define zero-denominator results as `None` plus diagnostic, not misleading 0 or 1.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/evaluation/test_event_metrics.py -v && python -m pytest -q`  
Expected: PASS for matching ties, unknown card, duplicates, misses and confidence-bin boundaries.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/evaluation/matching.py src/cr_elixir_tracker/evaluation/metrics.py tests/unit/evaluation/test_event_metrics.py
git commit -m "feat: score one-to-one play detection results"
```

### Task 4: Time, Elixir, and Latency Metrics

**Files:**
- Modify: `src/cr_elixir_tracker/evaluation/metrics.py`
- Test: `tests/unit/evaluation/test_state_metrics.py`

**Interfaces:**
- Consumes: aligned Clock samples, estimated/GT elixir samples and onset/UI-applied timestamps.
- Produces: mean/P95/max absolute errors, phase-boundary/cap slices, average/P95 latency and FPS summaries.

- [ ] **Step 1: Write the failing test**

```python
from fractions import Fraction
from cr_elixir_tracker.evaluation.metrics import absolute_error_summary

def test_elixir_error_summary_uses_exact_values_and_nearest_rank_p95():
    summary = absolute_error_summary([
        (Fraction(2), Fraction(2)),
        (Fraction(3), Fraction(4)),
        (Fraction(5), Fraction(7)),
    ])
    assert summary.mean_absolute_error == Fraction(1, 1)
    assert summary.p95_absolute_error == Fraction(2, 1)
    assert summary.maximum_absolute_error == Fraction(2, 1)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/evaluation/test_state_metrics.py -v`  
Expected: FAIL because state metrics are absent.

- [ ] **Step 3: Write minimal implementation**

Use exact integer/Fraction errors and documented nearest-rank percentile. Compute Time Sync errors only against aligned GT match time; expose OCR residual separately. Sample Elixir on versioned evaluation grid and tag samples within configured phase-boundary and full-cap windows. Latency is candidate onset to UI-applied timestamp; also expose processing-only latency so the two are not conflated.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/evaluation/test_state_metrics.py -v && python -m pytest -q`  
Expected: PASS for percentile, slices, missing timestamps and exact Fraction cases.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/evaluation/metrics.py tests/unit/evaluation/test_state_metrics.py
git commit -m "feat: measure synchronization elixir and latency errors"
```

### Task 5: Evaluation Runner for Audit, Faithful, and Full-video Modes

**Files:**
- Create: `src/cr_elixir_tracker/evaluation/runner.py`
- Modify: `src/cr_elixir_tracker/replay/frame_replay.py`
- Test: `tests/integration/evaluation/test_runner_modes.py`

**Interfaces:**
- Consumes: `EvaluationRunner.run(spec: EvaluationRunSpec) -> EvaluationResult`.
- Produces: mode-specific replay artifacts while reusing production Core APIs.

- [ ] **Step 1: Write the failing test**

```python
def test_faithful_mode_uses_only_recorded_processed_frame_manifest(evaluation_harness):
    result = evaluation_harness.run_faithful()
    assert result.processed_frame_ids == evaluation_harness.manifest.frame_ids
    assert result.unprocessed_video_frames == ()
    assert result.input_hashes["vision_config"] == evaluation_harness.session_vision_hash
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/evaluation/test_runner_modes.py -v`  
Expected: FAIL with missing EvaluationRunner.

- [ ] **Step 3: Write minimal implementation**

Audit-only delegates to AuditReplay. Faithful loads exact frame IDs/timestamps/patches from processed manifest and requires historical config/template hashes. Full-video decodes the complete source, samples with the Evaluation Run's new profile/config and never writes into original Session audit. All modes emit a new immutable run manifest and result hash.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/evaluation/test_runner_modes.py -v && python -m pytest -q`  
Expected: PASS for mode inputs, hash mismatch rejection and original-audit immutability.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/evaluation/runner.py src/cr_elixir_tracker/replay/frame_replay.py tests/integration/evaluation/test_runner_modes.py
git commit -m "feat: execute versioned offline evaluation modes"
```

### Task 6: Raw, Auto-accepted, Human-corrected, and End-to-End Views

**Files:**
- Modify: `src/cr_elixir_tracker/evaluation/runner.py`
- Test: `tests/integration/evaluation/test_evaluation_views.py`

**Interfaces:**
- Consumes: Raw detections, decisions, Effective Timeline, Reference Timeline and GT samples.
- Produces: four named report views and three causal evaluation layers.

- [ ] **Step 1: Write the failing test**

```python
def test_human_corrected_view_does_not_replace_independent_elixir_ground_truth(evaluation_harness):
    result = evaluation_harness.run_audit()
    corrected = result.views["HUMAN_CORRECTED"]
    assert corrected.event_source == "REFERENCE_EVENT_TIMELINE"
    assert corrected.elixir_ground_truth_source == "OPPONENT_VIEW"
    assert result.layers["EVENT_CORRECTED"].vision_metrics is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/evaluation/test_evaluation_views.py -v`  
Expected: FAIL because view/layer separation is absent.

- [ ] **Step 3: Write minimal implementation**

Build Raw Vision from every RawDetection, Auto Accepted from Decision route, Human Corrected from final Projection, and End-to-End from automatic effective events only. Vision layer scores detection/recognition. Event-corrected feeds the reference event timeline through historical Clock/Elixir to isolate those components. End-to-End feeds automatic events and compares with opponent-view elixir. Human-correction metrics include pending confirmation rate, rejection count, correction count by card/time, manual-add count, withdrawal count, and pre/post event and elixir error deltas. Preserve distinct denominators and labels in each result.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/evaluation/test_evaluation_views.py -v && python -m pytest -q`  
Expected: PASS and no view silently substitutes corrected events into End-to-End.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/evaluation/runner.py tests/integration/evaluation/test_evaluation_views.py
git commit -m "feat: separate causal evaluation views"
```

### Task 7: Eligibility, Target Gates, and Reports

**Files:**
- Create: `src/cr_elixir_tracker/evaluation/gates.py`
- Create: `src/cr_elixir_tracker/evaluation/reports.py`
- Create: `configs/evaluation/stable-training-targets.example.yaml`
- Test: `tests/unit/evaluation/test_gates.py`
- Test: `tests/golden/test_evaluation_report.py`

**Interfaces:**
- Consumes: `evaluate_eligibility(session_manifest, recovery_report, alignment)`, `apply_gates(result, TargetMetrics)`, `render_report(result) -> ReportArtifacts`.
- Produces: explicit exclusion reasons, Feasibility/Stable status, JSON/CSV/HTML report.

- [ ] **Step 1: Write the failing test**

```python
def test_capture_gap_excludes_complete_e2e_but_keeps_debug_report(result_with_gap, targets):
    from cr_elixir_tracker.evaluation.gates import apply_gates
    outcome = apply_gates(result_with_gap, targets)
    assert not outcome.end_to_end_eligible
    assert "CAPTURE_GAP" in outcome.exclusion_reasons
    assert outcome.report_allowed
    assert outcome.stable_target_status == "NOT_EVALUATED"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/evaluation/test_gates.py -v`  
Expected: FAIL with missing gates/reports modules.

- [ ] **Step 3: Write minimal implementation**

Eligibility rejects capture gap, missing authoritative audit, unresolved checksum/hash, invalid alignment or fatal replay mismatch. Feasibility requires an end-to-end run and all required metrics present, not Stable thresholds. Stable targets load the eight agreed thresholds from versioned config and report PASS/FAIL/NOT_EVALUATED per metric. Render deterministic JSON, flat CSV tables and self-contained HTML with metric definitions, denominators, hashes, exclusions and target-as-target wording.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/evaluation/test_gates.py tests/golden/test_evaluation_report.py -v && python -m pytest -q`  
Expected: PASS and generated normalized HTML/JSON match checked-in golden snapshots.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/evaluation/gates.py src/cr_elixir_tracker/evaluation/reports.py configs/evaluation tests/unit/evaluation/test_gates.py tests/golden/test_evaluation_report.py
git commit -m "feat: report feasibility and stable targets"
```

### Task 8: Controlled Dual-view End-to-End Fixture and Final Gate

**Files:**
- Create: `tests/e2e/fixtures/controlled-match-manifest.json`
- Create: `tests/e2e/test_controlled_match.py`
- Create: `tools/evaluation/run_report.py`
- Create: `docs/testing/controlled-capture-protocol.md`

**Interfaces:**
- Consumes: synchronized tested-view video, opponent-view video, GT annotations, frozen configs/assets and audit database.
- Produces: reproducible report directory and Feasibility Gate result; Stable Target result only when sample eligibility permits.

- [ ] **Step 1: Write the failing test**

```python
def test_controlled_match_generates_all_required_report_sections(controlled_match_assets, tmp_path):
    from tools.evaluation.run_report import run_report
    result = run_report(controlled_match_assets.manifest_path, tmp_path)
    assert set(result.section_names) == {
        "EVENT_DETECTION", "CARD_RECOGNITION", "TIME_SYNC",
        "ELIXIR_ESTIMATION", "SYSTEM_PERFORMANCE", "ELIGIBILITY"}
    assert set(result.view_names) == {
        "RAW_VISION", "AUTO_ACCEPTED", "HUMAN_CORRECTED", "END_TO_END"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/e2e/test_controlled_match.py -v`  
Expected: FAIL because controlled fixture/CLI is absent.

- [ ] **Step 3: Write minimal implementation**

Document a precise capture protocol: fixed window/profile, pre-roll clap/visual sync marker, simultaneous recordings, start hotkey, no true Pause, match end, opponent elixir annotation cadence, event annotation and hash manifest. `run_report` validates all hashes, builds alignment, runs selected evaluation mode, writes JSON/CSV/HTML and returns section/view/gate metadata. Small synthetic checked-in assets exercise the path; real large videos remain externally referenced by hash.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/e2e/test_controlled_match.py -v && python -m pytest -q`  
Expected: PASS for the synthetic controlled match, all report sections present, Feasibility Gate evaluated and Stable Target clearly marked PASS/FAIL rather than promised.

- [ ] **Step 5: Commit**

```bash
git add tests/e2e tools/evaluation/run_report.py docs/testing/controlled-capture-protocol.md
git commit -m "test: validate controlled end-to-end evaluation"
```

### Task 9: Match-level Validation/Held-out Split and Aggregate Target Decision

**Files:**
- Create: `src/cr_elixir_tracker/evaluation/splits.py`
- Modify: `src/cr_elixir_tracker/evaluation/runner.py`
- Modify: `src/cr_elixir_tracker/evaluation/reports.py`
- Test: `tests/unit/evaluation/test_splits.py`
- Test: `tests/integration/evaluation/test_aggregate_report.py`

**Interfaces:**
- Consumes: `DatasetSplitManifest` assigning complete match/session IDs to `TUNING`, `VALIDATION`, or `HELD_OUT`; multiple `EvaluationResult` objects.
- Produces: leakage-free aggregate metrics, split-specific reports and Stable Target decision based only on configured evaluation split.

- [ ] **Step 1: Write the failing test**

```python
import pytest
from cr_elixir_tracker.evaluation.splits import DatasetSplitManifest

def test_same_match_cannot_appear_in_tuning_and_held_out():
    with pytest.raises(ValueError, match="split leakage"):
        DatasetSplitManifest.from_mapping({
            "tuning": ["match-01"],
            "validation": ["match-02"],
            "held_out": ["match-01"],
        })
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/evaluation/test_splits.py::test_same_match_cannot_appear_in_tuning_and_held_out -v`  
Expected: FAIL with missing `evaluation.splits`.

- [ ] **Step 3: Write minimal implementation**

Validate disjoint complete-match assignments and store manifest schema/hash. Aggregate event counts before deriving precision/recall, aggregate absolute time/elixir samples before percentile calculation, and weight latency samples by event rather than averaging per-match percentiles. Parameter tuning reports use TUNING only; routine regression gates use VALIDATION; a claimed Stable Training Target result names and uses the configured HELD_OUT split. Report per-card and per-match sample counts so sparse results remain visible.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/evaluation/test_splits.py tests/integration/evaluation/test_aggregate_report.py -v && python -m pytest -q`  
Expected: PASS for disjointness, count aggregation, percentile aggregation and held-out-only Stable decision.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/evaluation/splits.py src/cr_elixir_tracker/evaluation/runner.py src/cr_elixir_tracker/evaluation/reports.py tests/unit/evaluation/test_splits.py tests/integration/evaluation/test_aggregate_report.py
git commit -m "feat: evaluate targets on held-out matches"
```
