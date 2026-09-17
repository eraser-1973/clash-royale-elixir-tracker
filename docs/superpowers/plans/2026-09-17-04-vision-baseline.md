# Vision Baseline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为固定窗口、固定分辨率和指定 8 卡建立可解释、可重放的 OpenCV 出牌检测与模板识别基线。

**Architecture:** Vision Core 自有 Frame/Output 契约，固定 ROI 经过预处理后进入基于时间的 Candidate lifecycle，再执行多模板匹配并输出分离的 event/card/combined confidence。实时 Worker 和离线 Replay 只适配契约，不进入 Core。

**Tech Stack:** Python 3.12、OpenCV、NumPy、pytest

**Spec:** `docs/superpowers/specs/2026-09-17-clash-royale-elixir-tracker-design.md`

## Global Constraints

- 只支持一个固定窗口 profile 和固定分辨率。
- Vision Core 不导入 Application、Qt、SQLite、Queue 或 Worker。
- `vision/models.py` 拥有 `FramePacket`、候选模型和 `VisionOutput`。
- Frame 图像发布后只读；算法窗口基于捕获时间而非帧数。
- Event Detection confidence 与 Card Recognition confidence 分离。
- 默认路线是固定 ROI + 状态变化 + Template Matching。
- 不引入 ORB 默认路径、YOLO、CNN、PyTorch 或训练框架。

---

### Task 1: Vision Contracts and Read-only Frames

**Files:**
- Modify: `pyproject.toml`
- Create: `src/cr_elixir_tracker/vision/__init__.py`
- Create: `src/cr_elixir_tracker/vision/models.py`
- Test: `tests/unit/vision/test_models.py`

**Interfaces:**
- Consumes: `FramePacket.create(frame_id, session_id, generation, captured_at_monotonic_ns, source_sequence, image, profile_id)`.
- Produces: read-only `FramePacket`; immutable `CandidateEvidence`, `RecognitionResult`, `VisionOutput`.

- [ ] **Step 1: Write the failing test**

```python
import numpy as np
import pytest
from cr_elixir_tracker.vision.models import FramePacket

def test_frame_packet_makes_image_read_only():
    frame = FramePacket.create("f-1", None, None, 100, 1,
                               np.zeros((8, 8, 3), dtype=np.uint8), "fixed-v1")
    assert not frame.image.flags.writeable
    with pytest.raises(ValueError):
        frame.image[0, 0, 0] = 255
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/vision/test_models.py -v`  
Expected: FAIL with missing vision package.

- [ ] **Step 3: Write minimal implementation**

Add runtime dependencies `numpy>=2.1,<3` and `opencv-python>=4.10,<5`. `FramePacket.create` takes ownership by making a contiguous copy, then sets `writeable=False`. Keep optional session/generation for offline frames. `VisionOutput` includes frame/candidate IDs, onset/capture/emitted times, predicted card, event/card/combined confidence, lifecycle outcome, top scores and immutable diagnostics; it contains no Domain fact or application message.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/vision/test_models.py -v && python -m pytest -q`  
Expected: PASS, including confidence range and timestamp ordering validation.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml src/cr_elixir_tracker/vision tests/unit/vision/test_models.py
git commit -m "feat: define isolated vision frame contracts"
```

### Task 2: Fixed Resolution Profile and ROI Validation

**Files:**
- Create: `src/cr_elixir_tracker/vision/profiles.py`
- Create: `configs/vision/fixed-window.example.yaml`
- Test: `tests/unit/vision/test_profiles.py`

**Interfaces:**
- Consumes: `VisionProfile.from_mapping(mapping) -> VisionProfile`.
- Produces: named pixel `Rect`, masks, expected frame dimensions, timer/event ROI and template manifest ref; `crop(frame, roi_name) -> np.ndarray`.

- [ ] **Step 1: Write the failing test**

```python
import numpy as np
import pytest
from cr_elixir_tracker.vision.profiles import Rect, VisionProfile

def test_profile_rejects_roi_outside_fixed_frame():
    with pytest.raises(ValueError, match="outside frame"):
        VisionProfile("fixed-v1", 1280, 720,
                      {"arena_event": Rect(1200, 650, 200, 100)}, "templates-v1")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/vision/test_profiles.py -v`  
Expected: FAIL with missing `profiles`.

- [ ] **Step 3: Write minimal implementation**

Define integer `Rect(x,y,width,height)` and validate positive dimensions and containment. `VisionProfile.validate_frame` requires exact width/height and 3 channels. `crop` returns a read-only view. The example config names `arena_event`, `timer`, optional masks and exact preprocessing/candidate/template parameter references; it does not add auto-scaling.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/vision/test_profiles.py -v && python -m pytest -q`  
Expected: PASS for exact shape, bad shape, ROI bounds and crop coordinates.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/vision/profiles.py configs/vision tests/unit/vision/test_profiles.py
git commit -m "feat: validate fixed vision regions"
```

### Task 3: Deterministic Preprocessing and Change Evidence

**Files:**
- Create: `src/cr_elixir_tracker/vision/preprocess.py`
- Test: `tests/unit/vision/test_preprocess.py`
- Create: `tests/golden/vision/preprocess-input.png`
- Create: `tests/golden/vision/preprocess-expected.png`

**Interfaces:**
- Consumes: `preprocess_roi(image, config) -> PreprocessedRoi`, `change_evidence(previous, current, mask) -> ChangeEvidence`.
- Produces: normalized grayscale/edge data and integer/decimal diagnostics with no hidden global state.

- [ ] **Step 1: Write the failing test**

```python
import cv2
from cr_elixir_tracker.vision.preprocess import preprocess_roi

def test_preprocess_matches_golden():
    source = cv2.imread("tests/golden/vision/preprocess-input.png")
    expected = cv2.imread("tests/golden/vision/preprocess-expected.png", cv2.IMREAD_GRAYSCALE)
    actual = preprocess_roi(source, {"gray": True, "blur_kernel": 3, "clahe_clip_x100": 200})
    assert (actual.gray == expected).all()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/vision/test_preprocess.py -v`  
Expected: FAIL because preprocessing is absent.

- [ ] **Step 3: Write minimal implementation**

Use explicit OpenCV color conversion, odd Gaussian kernel and CLAHE parameters. Return read-only arrays. Compute absolute difference, threshold mask, changed-pixel count/ratio, connected component boxes and mean magnitude. Do not use wall time or adaptive parameters learned from test data.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/vision/test_preprocess.py -v && python -m pytest -q`  
Expected: PASS byte-for-byte on the pinned OpenCV-compatible golden and on mask/component unit cases.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/vision/preprocess.py tests/unit/vision/test_preprocess.py tests/golden/vision/preprocess-*.png
git commit -m "feat: extract deterministic visual change evidence"
```

### Task 4: Candidate Lifecycle, Suppression, and Rearm

**Files:**
- Create: `src/cr_elixir_tracker/vision/candidates.py`
- Test: `tests/unit/vision/test_candidates.py`

**Interfaces:**
- Consumes: `CandidateTracker.update(captured_at_ns: int, evidence: ChangeEvidence) -> tuple[CandidateOutcome, ...]`.
- Produces: states `ARMED`, `ACCUMULATING`, `FINALIZED`, `CANCELLED`, `SUPPRESSED`; one finalize per physical play until time-based rearm.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.vision.candidates import CandidateTracker

def test_sustained_change_finalizes_once_then_rearms(candidate_config, evidence_factory):
    tracker = CandidateTracker(candidate_config)
    outputs = []
    for t in (0, 40_000_000, 80_000_000, 120_000_000):
        outputs.extend(tracker.update(t, evidence_factory(active=True)))
    assert sum(o.kind == "FINALIZED" for o in outputs) == 1
    tracker.update(300_000_000, evidence_factory(active=False))
    tracker.update(380_000_000, evidence_factory(active=False))
    assert tracker.is_armed
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/vision/test_candidates.py -v`  
Expected: FAIL with missing `candidates`.

- [ ] **Step 3: Write minimal implementation**

Implement immutable state replacement driven by nanosecond thresholds: onset confirmation, minimum evidence duration, finalize window, cancel timeout, suppression and low-change rearm dwell. Candidate onset is the first qualifying capture time, not finalize time. Track spatial component centroid/overlap so independent regions may own separate candidate slots. Record sampling gaps above configured maximum in diagnostics.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/vision/test_candidates.py -v && python -m pytest -q`  
Expected: PASS for one play, noise cancel, rearm/same-card second play, dropped-frame timing and two spatially separate candidates.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/vision/candidates.py tests/unit/vision/test_candidates.py
git commit -m "feat: detect play candidates without frame duplicates"
```

### Task 5: Template Manifest and Eight-card Recognition

**Files:**
- Create: `src/cr_elixir_tracker/vision/recognition.py`
- Create: `assets/templates/README.md`
- Create: `assets/templates/manifest.example.yaml`
- Test: `tests/unit/vision/test_recognition.py`

**Interfaces:**
- Consumes: `TemplateRecognizer.load(manifest, asset_root)`, `recognize(candidate_patch) -> RecognitionResult`.
- Produces: predicted card or `None`, top-1/top-2 scores, margin, per-template scores and `card_confidence`.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.vision.recognition import TemplateRecognizer

def test_recognizer_returns_none_when_margin_is_ambiguous(template_fixture):
    recognizer = TemplateRecognizer(template_fixture.manifest,
                                    template_fixture.assets,
                                    minimum_score=0.70, minimum_margin=0.08)
    result = recognizer.recognize(template_fixture.ambiguous_patch)
    assert result.predicted_card_id is None
    assert result.top1_score >= result.top2_score
    assert result.margin < 0.08
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/vision/test_recognition.py -v`  
Expected: FAIL with missing `recognition`.

- [ ] **Step 3: Write minimal implementation**

Manifest requires exactly eight enabled card IDs, one or more templates per card, canonical pixel size and SHA-256 for every image. Normalize patch identically to templates; score with configured `cv2.matchTemplate` method, aggregate each card by maximum template score, and require both minimum score and margin. Map score/margin/patch quality to bounded `card_confidence` using a documented piecewise linear integer-permyriad formula converted only at DTO boundary.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/vision/test_recognition.py -v && python -m pytest -q`  
Expected: PASS for top-1, ambiguity, missing/corrupt template, exactly-eight validation and deterministic scores.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/vision/recognition.py assets/templates tests/unit/vision/test_recognition.py
git commit -m "feat: recognize configured cards with templates"
```

### Task 6: Pipeline Orchestration and Confidence Composition

**Files:**
- Create: `src/cr_elixir_tracker/vision/pipeline.py`
- Test: `tests/unit/vision/test_pipeline.py`

**Interfaces:**
- Consumes: `VisionPipeline.process(frame: FramePacket) -> tuple[VisionOutput, ...]`.
- Produces: finalized/cancelled/no-output outcome, separate event/card confidence and versioned combined score; diagnostic metadata.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.vision.pipeline import VisionPipeline

def test_pipeline_emits_one_output_with_separate_confidences(pipeline_fixture):
    pipeline = VisionPipeline(pipeline_fixture.profile, pipeline_fixture.recognizer,
                              pipeline_fixture.config)
    outputs = [pipeline.process(frame) for frame in pipeline_fixture.play_frames]
    finalized = [item for batch in outputs for item in batch if item.lifecycle_outcome == "FINALIZED"]
    assert len(finalized) == 1
    assert finalized[0].event_confidence != finalized[0].card_confidence
    assert 0.0 <= finalized[0].combined_confidence <= 1.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/vision/test_pipeline.py -v`  
Expected: FAIL with missing `pipeline`.

- [ ] **Step 3: Write minimal implementation**

Validate profile/frame, crop and preprocess, update CandidateTracker, choose the best-evidence patch across each finalized candidate, call recognizer, and emit immutable VisionOutput. Compose confidence with config fields `event_weight_permyriad` and `card_weight_permyriad` summing to 10,000; if card is unknown retain event score but prevent implied known card. Save onset, last evidence capture, emitted timestamp supplied by an injected monotonic callable, top scores, component geometry, dropped/sampling gap and stage timings.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/vision/test_pipeline.py -v && python -m pytest -q`  
Expected: PASS for known, unknown, cancelled and repeated-card-after-rearm sequences.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/vision/pipeline.py tests/unit/vision/test_pipeline.py
git commit -m "feat: compose deterministic vision pipeline"
```

### Task 7: Annotated Template Dataset and Negative Corpus Tooling

**Files:**
- Create: `tools/vision/extract_patches.py`
- Create: `tools/vision/validate_dataset.py`
- Create: `assets/golden/vision/dataset-manifest.example.yaml`
- Test: `tests/unit/tools/test_vision_dataset_tools.py`

**Interfaces:**
- Consumes: annotated JSON/YAML with video/frame time, ROI, label and split-by-match ID.
- Produces: hashed positive/negative patch manifest and validation report; no automatic model training.

- [ ] **Step 1: Write the failing test**

```python
from tools.vision.validate_dataset import validate_manifest

def test_dataset_split_rejects_same_match_in_train_and_test(dataset_manifest):
    dataset_manifest["samples"][1]["split"] = "test"
    dataset_manifest["samples"][1]["match_id"] = dataset_manifest["samples"][0]["match_id"]
    report = validate_manifest(dataset_manifest)
    assert "MATCH_SPLIT_LEAKAGE" in report.error_codes
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/tools/test_vision_dataset_tools.py -v`  
Expected: FAIL because tooling modules are absent.

- [ ] **Step 3: Write minimal implementation**

Extractor accepts explicit annotation file and video path, seeks by timestamp, applies exact fixed ROI/profile and writes PNG plus SHA-256 manifest. Validator requires eight card labels, positive/negative kind, match-level exclusive train/tune/test split, source timestamp, profile hash and image hash. Negative labels include no-play, effects, moving units, tower attacks, UI animation and visually similar activity.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/tools/test_vision_dataset_tools.py -v && python -m pytest -q`  
Expected: PASS for valid corpus, leakage, hash mismatch and missing card coverage.

- [ ] **Step 5: Commit**

```bash
git add tools/vision assets/golden/vision tests/unit/tools/test_vision_dataset_tools.py
git commit -m "feat: curate reproducible vision patch datasets"
```

### Task 8: Golden Short-video Replay and Performance Baseline

**Files:**
- Create: `src/cr_elixir_tracker/replay/frame_replay.py`
- Create: `tests/golden/vision/short-sequence-manifest.json`
- Create: `tests/golden/vision/short-sequence.npz`
- Create: `tests/golden/test_vision_replay.py`
- Create: `tests/performance/test_vision_baseline.py`

**Interfaces:**
- Consumes: `FrameReplay.run(frames: Iterable[FramePacket], pipeline: VisionPipeline) -> FrameReplayResult`.
- Produces: ordered VisionOutput list, processed FPS, per-frame latency, dropped-source-sequence diagnostics and annotated baseline Event Recall/Duplicate/Card Recognition measurements.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.replay.frame_replay import FrameReplay

def test_short_sequence_detects_two_plays_without_duplicate(golden_sequence, vision_pipeline):
    result = FrameReplay().run(golden_sequence.frames, vision_pipeline)
    finalized = [o for o in result.outputs if o.lifecycle_outcome == "FINALIZED"]
    assert [o.predicted_card_id for o in finalized] == ["card_01", "card_02"]
    assert result.duplicate_count == 0
    assert result.baseline_metrics.event_recall == 1.0
    assert result.baseline_metrics.card_recognition_accuracy == 1.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/golden/test_vision_replay.py -v`  
Expected: FAIL with missing `frame_replay`.

- [ ] **Step 3: Write minimal implementation**

Replay frames strictly by recorded capture time through the same VisionPipeline, with injected emitted-time clock for deterministic tests. Golden manifest stores profile/config/template hashes, annotated ground-truth plays and expected onset/card/lifecycle outputs. Add a small local one-to-one matcher scoped to the baseline utility with an explicit time tolerance so it reports Event Recall, Duplicate Rate and matched Card Recognition Accuracy; Plan 07 replaces this utility with the full versioned evaluation matcher. Performance test warms the pipeline, processes the fixed NPZ repeatedly, records median/P95 time and asserts only a documented feasibility ceiling generous enough for CI; it prints measurements without claiming Stable Target success.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/golden/test_vision_replay.py tests/performance/test_vision_baseline.py -v && python -m pytest -q`  
Expected: PASS with exact two outputs, zero duplicate and emitted performance measurements.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/replay/frame_replay.py tests/golden/vision tests/golden/test_vision_replay.py tests/performance/test_vision_baseline.py
git commit -m "test: establish replayable vision baseline"
```
