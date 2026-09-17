# Runtime Coordinator and Workers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建无 Qt 依赖的事件驱动运行时，用预热 Worker、有界通道和唯一 Coordinator 写入口完成一局可审计模拟。

**Architecture:** 控制面由 Command/WorkerMessage 进入单消费者 Coordinator；高频 Frame 在 Capture→Vision 数据面直接流动。领域函数同步执行，持久化异步提交，UI 只消费 latest immutable Snapshot。

**Tech Stack:** Python 3.12、pytest、标准库 threading/queue/concurrent.futures、MSS/OpenCV/OCR adapter protocols

**Spec:** `docs/superpowers/specs/2026-09-17-clash-royale-elixir-tracker-design.md`

## Global Constraints

- Runtime Coordinator 是实时状态变化的唯一写入口。
- Worker 只发结构化 Message，不修改 Application State、Timeline、Elixir 或 Phase。
- Frame 不经过 Coordinator；Capture→Vision 使用小容量、有界、丢旧保新通道。
- 关键 Worker 必须在 `APPLICATION_READY` 前预热完成。
- StartMatch 不执行耗时初始化，并立即保存单调起点。
- Session/generation 不匹配的迟到消息不得污染当前局。
- 真 Pause 产生 capture gap，Session 标记不完整；Clock 不冻结。
- Persistence 慢不能阻塞 Vision，也不能静默丢失权威审计事实。
- 本计划不导入 PySide6。

---

### Task 1: Application Commands and Worker Messages

**Files:**
- Create: `src/cr_elixir_tracker/application/commands.py`
- Create: `src/cr_elixir_tracker/application/worker_messages.py`
- Test: `tests/unit/application/test_messages.py`

**Interfaces:**
- Consumes: UI/host intents and Worker outputs.
- Produces: frozen command types `StartMatch`, `PauseProcessing`, `ResumeProcessing`, `ResetMatch`, `EndMatch`, `ConfirmEvent`, `RejectEvent`, `CorrectEvent`, `AddManualEvent`, `WithdrawEvent`, `RestoreEvent`, `RevertUserAction`; Worker messages `WorkerReady`, `FrameStats`, `VisionCompleted`, `OcrCompleted`, `PersistenceCommitted`, `WorkerHeartbeat`, `WorkerFailed`.

- [ ] **Step 1: Write the failing test**

```python
from dataclasses import FrozenInstanceError
import pytest
from cr_elixir_tracker.application.commands import CorrectEvent

def test_command_carries_idempotency_and_expected_revision(event_id):
    command = CorrectEvent("cmd-7", expected_snapshot_revision=12,
                           event_id=event_id, corrected_card_id="knight",
                           corrected_match_time_ns=None)
    assert command.command_id == "cmd-7"
    with pytest.raises(FrozenInstanceError):
        command.expected_snapshot_revision = 13
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/application/test_messages.py -v`  
Expected: FAIL with missing command/message modules.

- [ ] **Step 3: Write minimal implementation**

Create independent frozen dataclasses, no generic bus base class. Export explicit union aliases `ApplicationCommand = StartMatch | PauseProcessing | ResumeProcessing | ResetMatch | EndMatch | ConfirmEvent | RejectEvent | CorrectEvent | AddManualEvent | WithdrawEvent | RestoreEvent | RevertUserAction` and `WorkerMessage = WorkerReady | FrameStats | VisionCompleted | OcrCompleted | PersistenceCommitted | WorkerHeartbeat | WorkerFailed`. Every state-changing command includes `command_id` and expected revision where applicable. Every session-bound Worker message includes session ID, generation, produced monotonic timestamp and Worker name. `VisionCompleted` wraps `vision.models.VisionOutput`; Vision Core never imports this module.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/application/test_messages.py -v && python -m pytest -q`  
Expected: PASS for immutability, required IDs and Vision import-direction test.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/application/commands.py src/cr_elixir_tracker/application/worker_messages.py tests/unit/application/test_messages.py
git commit -m "feat: define runtime control messages"
```

### Task 2: Application State and Immutable Snapshots

**Files:**
- Create: `src/cr_elixir_tracker/application/state.py`
- Create: `src/cr_elixir_tracker/application/snapshots.py`
- Test: `tests/unit/application/test_snapshots.py`

**Interfaces:**
- Consumes: internal Coordinator-owned `ApplicationState`.
- Produces: `build_snapshot(state, monotonic_now_ns) -> ApplicationStateSnapshot`; `LatestSnapshotSlot.publish/get`.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.application.snapshots import LatestSnapshotSlot

def test_latest_slot_discards_older_revision(snapshot_factory):
    slot = LatestSnapshotSlot()
    slot.publish(snapshot_factory(revision=5))
    slot.publish(snapshot_factory(revision=4))
    assert slot.get().revision == 5
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/application/test_snapshots.py -v`  
Expected: FAIL with missing snapshots module.

- [ ] **Step 3: Write minimal implementation**

Define lifecycle enum and Coordinator-owned mutable state with monotonic `state_revision`, containing only references/projections needed to derive output. Snapshot exposes that value as `revision`, is frozen, and includes lifecycle, session/generation, times, phase/rate, Elixir/status, recent/pending events, sync/Worker/persistence health, FPS/latency and eligibility. Latest slot uses a short lock and replaces only with greater revision; subscribers never mutate it.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/application/test_snapshots.py -v && python -m pytest -q`  
Expected: PASS for immutability, revision filtering and complete debug fields.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/application/state.py src/cr_elixir_tracker/application/snapshots.py tests/unit/application/test_snapshots.py
git commit -m "feat: publish immutable application snapshots"
```

### Task 3: Latest-biased Frame Channel and Bounded Mailboxes

**Files:**
- Create: `src/cr_elixir_tracker/workers/__init__.py`
- Create: `src/cr_elixir_tracker/workers/channels.py`
- Test: `tests/unit/workers/test_channels.py`

**Interfaces:**
- Consumes: `LatestBiasedQueue.put(frame)`, `BoundedMailbox.put(message, priority)`.
- Produces: newest frames, dropped counters, queue pressure; control/audit messages cannot be silently evicted.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.workers.channels import LatestBiasedQueue

def test_frame_queue_drops_oldest_and_keeps_newest():
    channel = LatestBiasedQueue(capacity=2)
    channel.put("f1"); channel.put("f2"); channel.put("f3")
    assert channel.get_nowait() == "f2"
    assert channel.get_nowait() == "f3"
    assert channel.dropped_count == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/workers/test_channels.py -v`  
Expected: FAIL with missing workers package.

- [ ] **Step 3: Write minimal implementation**

Use `deque` plus `Condition`. LatestBiasedQueue atomically evicts oldest only for frame data. BoundedMailbox refuses or times out on capacity and returns explicit `EnqueueResult`; define priority lanes only for shutdown/fault versus normal messages, without unbounded fallback. Expose depth/capacity/high-watermark/dropped metrics.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/workers/test_channels.py -v && python -m pytest -q`  
Expected: PASS under deterministic multi-producer tests and no lost shutdown message.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/workers tests/unit/workers/test_channels.py
git commit -m "feat: bound runtime data and control channels"
```

### Task 4: Worker Lifecycle, Heartbeat, and Readiness Barrier

**Files:**
- Create: `src/cr_elixir_tracker/workers/base.py`
- Create: `src/cr_elixir_tracker/application/readiness.py`
- Test: `tests/unit/workers/test_worker_lifecycle.py`

**Interfaces:**
- Consumes: `Worker.start_and_warm()`, `arm(binding)`, `stop(deadline_ns)`.
- Produces: Worker states `CREATED/WARMING/IDLE_ARMED/RUNNING/DEGRADED/STOPPED/FAILED`, heartbeats and `ReadinessBarrier.can_start_match`.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.application.readiness import ReadinessBarrier

def test_start_is_blocked_until_all_critical_workers_are_ready():
    barrier = ReadinessBarrier({"capture", "vision", "ocr", "persistence"})
    for name in ("capture", "vision", "ocr"):
        barrier.mark_ready(name)
    assert not barrier.can_start_match
    barrier.mark_ready("persistence")
    assert barrier.can_start_match
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/workers/test_worker_lifecycle.py -v`  
Expected: FAIL with missing readiness/lifecycle modules.

- [ ] **Step 3: Write minimal implementation**

Provide a narrow Worker protocol and reusable lifecycle state holder, not a framework hierarchy. Readiness stores each critical Worker generation, last heartbeat and fault. A failed critical Worker clears readiness. `SessionBinding(session_id,generation,started_at_monotonic_ns)` is acknowledged by each required Worker; Coordinator records a startup gap if capture does not acknowledge within configured nanoseconds.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/workers/test_worker_lifecycle.py -v && python -m pytest -q`  
Expected: PASS for warm failure, stale heartbeat, binding acknowledgment and readiness recovery.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/workers/base.py src/cr_elixir_tracker/application/readiness.py tests/unit/workers/test_worker_lifecycle.py
git commit -m "feat: gate matches on warmed workers"
```

### Task 5: Capture, Vision, and OCR Workers with Fake Adapters

**Files:**
- Create: `src/cr_elixir_tracker/workers/capture.py`
- Create: `src/cr_elixir_tracker/workers/vision.py`
- Create: `src/cr_elixir_tracker/workers/ocr.py`
- Create: `tests/fakes/runtime_adapters.py`
- Test: `tests/integration/workers/test_observation_workers.py`

**Interfaces:**
- Consumes: `CaptureAdapter.capture() -> CapturedImage`, `VisionPipeline.process(FramePacket) -> tuple[VisionOutput, ...]`, `OcrAdapter.read(FramePacket) -> OcrReading`.
- Produces: Frame channel data, `VisionCompleted`, `OcrCompleted`, stats/heartbeat/fault messages.

- [ ] **Step 1: Write the failing test**

```python
def test_vision_worker_wraps_core_output_without_mutating_it(worker_harness):
    worker_harness.capture.emit_frame(captured_at_ns=1_000)
    message = worker_harness.wait_for_message("VisionCompleted")
    assert message.output.candidate_onset_monotonic_ns == 1_000
    assert message.generation == worker_harness.binding.generation
    assert not hasattr(message.output, "image")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/workers/test_observation_workers.py -v`  
Expected: FAIL because observation Workers do not exist.

- [ ] **Step 3: Write minimal implementation**

Capture assigns frame/source sequence and places read-only packets into Vision queue and OCR latest slot. Vision consumes, calls the Core and wraps each output in Application message. OCR samples at configured monotonic interval independently. Each catches adapter exceptions, emits WorkerFailed and stops claiming success. Fake adapters use Events and injected fake clocks, never sleep in tests.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/workers/test_observation_workers.py -v && python -m pytest -q`  
Expected: PASS for independent OCR/Vision progress, dropped frames, adapter exception and old-generation binding.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/workers/capture.py src/cr_elixir_tracker/workers/vision.py src/cr_elixir_tracker/workers/ocr.py tests/fakes tests/integration/workers/test_observation_workers.py
git commit -m "feat: run capture vision and OCR workers"
```

### Task 6: Persistence Worker, Watermarks, and Backpressure

**Files:**
- Create: `src/cr_elixir_tracker/workers/persistence.py`
- Test: `tests/integration/workers/test_persistence_worker.py`

**Interfaces:**
- Consumes: `PersistenceRequest(records, required_durability, optional_assets)`.
- Produces: `PersistenceCommitted`, `PersistencePressureChanged`, `WorkerFailed`; enqueued and durable watermarks.

- [ ] **Step 1: Write the failing test**

```python
def test_optional_assets_drop_before_authoritative_records(slow_store_harness):
    slow_store_harness.fill_to_pressure_level("HIGH")
    result = slow_store_harness.enqueue(authoritative_record=True, optional_asset=b"patch")
    assert result.record_enqueued
    assert not result.asset_enqueued
    assert result.pressure_level == "HIGH"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/workers/test_persistence_worker.py -v`  
Expected: FAIL with missing persistence Worker.

- [ ] **Step 3: Write minimal implementation**

Batch by profile maximum count or injected clock deadline. Update durable watermark only from committed AppendReceipt. Define pressure levels from bounded depth: NORMAL, ELEVATED, HIGH, CRITICAL. At HIGH reject optional assets; at CRITICAL refuse new qualifying Session input and emit fault rather than dropping facts. Shutdown flush respects configured deadline and reports undurable sequences.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/workers/test_persistence_worker.py -v && python -m pytest -q`  
Expected: PASS for batch commit, store failure, pressure transitions and shutdown deadline.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/workers/persistence.py tests/integration/workers/test_persistence_worker.py
git commit -m "feat: persist runtime audit without blocking vision"
```

### Task 7: Runtime Coordinator Message Ordering and Projection

**Files:**
- Create: `src/cr_elixir_tracker/application/coordinator.py`
- Test: `tests/unit/application/test_coordinator.py`

**Interfaces:**
- Consumes: `RuntimeCoordinator.handle(item: ApplicationCommand | WorkerMessage) -> CoordinatorEffects`.
- Produces: assigned runtime sequence, audit requests, updated Clock/Timeline/Elixir/Application state and latest Snapshot.

- [ ] **Step 1: Write the failing test**

```python
def test_late_detection_uses_event_time_but_gets_next_runtime_sequence(coordinator_running):
    coordinator_running.handle(coordinator_running.ocr_message(captured_at_ns=5_000))
    effects = coordinator_running.handle(coordinator_running.vision_message(onset_ns=3_000))
    assert effects.audit_records[-1].runtime_sequence == 3
    assert effects.snapshot.recent_events[0].effective_match_time_ns == 3_000
    assert effects.snapshot.revision > 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/application/test_coordinator.py -v`  
Expected: FAIL with missing Coordinator.

- [ ] **Step 3: Write minimal implementation**

Handle one mailbox item at a time. Verify lifecycle/session/generation, assign runtime sequence, convert VisionOutput to RawDetectionFact bound to the Clock revision at onset, run Confidence Decision, append proposed audit records, fold Timeline, calculate Elixir at projected now, update health and publish a new Snapshot. OCR handling calls TimeSynchronizer and audits observation/decision/resulting state. Reject stale generation with diagnostic effect and no state mutation.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/application/test_coordinator.py -v && python -m pytest -q`  
Expected: PASS for ordered messages, late event, stale generation, OCR parallel arrival and immutable snapshots.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/application/coordinator.py tests/unit/application/test_coordinator.py
git commit -m "feat: serialize runtime state changes"
```

### Task 8: Commands, Session Lifecycle, Gaps, Reset, and Idempotency

**Files:**
- Modify: `src/cr_elixir_tracker/application/coordinator.py`
- Test: `tests/unit/application/test_coordinator_commands.py`

**Interfaces:**
- Consumes: all Application Commands and processed-command lookup/store ports.
- Produces: lifecycle facts, user action facts, new generation, command result and eligibility flags.

- [ ] **Step 1: Write the failing test**

```python
def test_real_pause_creates_gap_and_marks_session_incomplete(coordinator_running):
    paused = coordinator_running.handle(coordinator_running.pause_command("cmd-pause"))
    resumed = coordinator_running.handle(coordinator_running.resume_command("cmd-resume"))
    assert paused.snapshot.lifecycle == "MATCH_PAUSED_WITH_GAP"
    assert resumed.snapshot.incomplete_live_observation
    assert not resumed.snapshot.end_to_end_eligible
    assert [r.record_type for r in paused.audit_records] == ["CaptureGapStartedFact"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/application/test_coordinator_commands.py -v`  
Expected: FAIL because command lifecycle is incomplete.

- [ ] **Step 3: Write minimal implementation**

Start requires readiness and records monotonic start before binding; missing binding deadline opens startup gap. Pause/Resume record gap without freezing Clock. Review/correction/manual commands append corresponding facts and fully recompute. Expected-revision mismatch returns conflict. Duplicate command ID returns stored original result. Reset ends current generation and increments it; EndMatch freezes cutoff request and disallows observations after end.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/application/test_coordinator_commands.py -v && python -m pytest -q`  
Expected: PASS for every command, duplicate clicks, revision conflict, reset late message and end semantics.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/application/coordinator.py tests/unit/application/test_coordinator_commands.py
git commit -m "feat: govern auditable match lifecycle"
```

### Task 9: Headless Runtime Composition, Fault Degradation, and Shutdown

**Files:**
- Create: `src/cr_elixir_tracker/bootstrap.py`
- Create: `src/cr_elixir_tracker/application/runtime.py`
- Test: `tests/integration/runtime/test_headless_match.py`
- Test: `tests/integration/runtime/test_shutdown_and_faults.py`

**Interfaces:**
- Consumes: `build_headless_runtime(config, adapters, clock) -> ApplicationRuntime`; `start()`, `submit(command)`, `shutdown(deadline_ns)`.
- Produces: end-to-end fake match snapshots, persisted audit and deterministic shutdown/fault report.

- [ ] **Step 1: Write the failing test**

```python
def test_headless_match_warms_before_start_and_persists_one_play(headless_runtime):
    headless_runtime.start()
    assert headless_runtime.snapshot().lifecycle == "APPLICATION_READY"
    headless_runtime.submit(headless_runtime.start_match_command())
    headless_runtime.adapters.emit_known_play("knight")
    headless_runtime.wait_until(lambda s: len(s.recent_events) == 1)
    report = headless_runtime.shutdown(headless_runtime.clock.now_ns() + 2_000_000_000)
    assert report.all_critical_workers_stopped
    assert report.durable_through_runtime_sequence >= 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/runtime/test_headless_match.py -v`  
Expected: FAIL because runtime composition is absent.

- [ ] **Step 3: Write minimal implementation**

Compose exact threads: Coordinator, Capture, Vision, OCR, Persistence; Recorder remains optional. Warm before ready, bind on StartMatch and drive Coordinator mailbox. Fault policy: OCR failure degrades sync but continues; Capture/Vision opens gap and marks E2E ineligible; Persistence failure stops qualifying capture and marks audit incomplete. Shutdown disables commands, stops producers, ends active Session, drains authoritative persistence, stops workers and reports survivors; daemon status is fallback only.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/runtime/test_headless_match.py tests/integration/runtime/test_shutdown_and_faults.py -v && python -m pytest -q`  
Expected: PASS without timing sleeps, using Events/fake clock for ready, play, fault and shutdown conditions.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/bootstrap.py src/cr_elixir_tracker/application/runtime.py tests/integration/runtime
git commit -m "feat: compose headless auditable runtime"
```

### Task 10: Recorder Worker and Concurrency Race Regression

**Files:**
- Create: `src/cr_elixir_tracker/workers/recorder.py`
- Modify: `src/cr_elixir_tracker/application/runtime.py`
- Create: `tests/integration/workers/test_recorder_worker.py`
- Create: `tests/integration/runtime/test_runtime_races.py`

**Interfaces:**
- Consumes: `RecorderRequest(frame_id, captured_at_monotonic_ns, readonly_image, session_id, generation)`, `RecorderWorker.start/stop`.
- Produces: versioned frame manifest with source sequence/timestamp/hash, optional video asset references and recorder health messages; no Domain mutations.

- [ ] **Step 1: Write the failing test**

```python
def test_reset_race_never_records_old_generation_as_new(runtime_race_harness):
    runtime_race_harness.block_recorder_after_accepting_generation(1)
    runtime_race_harness.reset_to_generation(2)
    runtime_race_harness.release_recorder()
    runtime_race_harness.record_generation_2_frame()
    manifests = runtime_race_harness.stop_and_load_manifests()
    assert manifests[1].frame_ids == ("g1-f1",)
    assert manifests[2].frame_ids == ("g2-f1",)
    assert not set(manifests[1].frame_ids) & set(manifests[2].frame_ids)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/runtime/test_runtime_races.py::test_reset_race_never_records_old_generation_as_new -v`  
Expected: FAIL because Recorder Worker and generation-separated manifests are absent.

- [ ] **Step 3: Write minimal implementation**

Recorder consumes a bounded optional-data queue separate from Vision, groups frames by immutable session/generation binding, writes through an injected encoder/asset port and finalizes a checksummed processed-frame manifest. Recorder pressure may drop video frames only with explicit sequence-gap entries and cannot affect authoritative facts. Add barrier-driven race tests for Reset during Vision completion, OCR arrival during EndMatch, duplicate user commands from two producers and shutdown while Persistence commit is blocked; assert Coordinator serialization and final watermarks rather than relying on sleeps.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/workers/test_recorder_worker.py tests/integration/runtime/test_runtime_races.py -v && python -m pytest -q`  
Expected: PASS with deterministic barriers, generation isolation and explicit recorder gaps.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/workers/recorder.py src/cr_elixir_tracker/application/runtime.py tests/integration/workers/test_recorder_worker.py tests/integration/runtime/test_runtime_races.py
git commit -m "feat: record replay manifests under runtime races"
```
