# PySide6 and Windows Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 headless runtime 增加不阻塞视觉线程的 PySide6 Side Panel、事件修正 UI 和固定 Windows 游戏窗口适配。

**Architecture:** Qt 主线程只通过 Bridge/ViewModel 读取最新不可变 Snapshot 并提交 Command。Windows 适配负责目标窗口、DPI、快捷键和 MSS 捕获坐标；Domain/Vision 不导入 PySide6。

**Tech Stack:** Python 3.12、PySide6、MSS、OpenCV/NumPy、pytest、pytest-qt、Windows APIs（ctypes 或窄适配库）

**Spec:** `docs/superpowers/specs/2026-09-17-clash-royale-elixir-tracker-design.md`

## Global Constraints

- MVP UI 是游戏旁独立 Always-on-Top 小窗口，不覆盖游戏区域。
- 不实现透明 Overlay、鼠标穿透、DirectX、Hook 或注入。
- Qt 主线程只负责 UI 和用户交互。
- UI 不计算、不直接修改圣水，也不持有可变 Domain 对象。
- 所有操作转为 Application Command 并带 command ID/revision。
- Snapshot 以 latest-value 方式限频更新，不排队渲染旧状态。
- 固定目标窗口、固定分辨率；不实现自动分辨率适配。

---

### Task 1: Qt Bridge and Snapshot Revision Coalescing

**Files:**
- Modify: `pyproject.toml`
- Create: `src/cr_elixir_tracker/ui/__init__.py`
- Create: `src/cr_elixir_tracker/ui/bridge.py`
- Test: `tests/unit/ui/test_bridge.py`

**Interfaces:**
- Consumes: `QtSnapshotBridge(snapshot_slot, poll_interval_ms)` and `command_submitted` signal.
- Produces: `snapshot_changed(ApplicationStateSnapshot)` only for newer revisions; Commands forwarded to runtime port.

- [ ] **Step 1: Write the failing test**

```python
def test_bridge_emits_only_latest_new_revision(qtbot, snapshot_slot, snapshot_factory):
    from cr_elixir_tracker.ui.bridge import QtSnapshotBridge
    bridge = QtSnapshotBridge(snapshot_slot, poll_interval_ms=10)
    with qtbot.waitSignal(bridge.snapshot_changed, timeout=200) as signal:
        snapshot_slot.publish(snapshot_factory(revision=2))
        snapshot_slot.publish(snapshot_factory(revision=3))
        bridge.poll_once()
    assert signal.args[0].revision == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/ui/test_bridge.py -v`  
Expected: FAIL with missing UI package.

- [ ] **Step 3: Write minimal implementation**

Add bounded dependencies `PySide6>=6.8,<6.10`, `pytest-qt>=4.4,<5` in appropriate project groups. Bridge owns a QTimer on Qt thread, reads slot, tracks last emitted revision and emits only newer snapshots. It accepts a narrow `submit(command)` callable; no Worker reference enters UI.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/ui/test_bridge.py -v && python -m pytest -q`  
Expected: PASS using Qt offscreen platform in test configuration.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml src/cr_elixir_tracker/ui tests/unit/ui/test_bridge.py
git commit -m "feat: bridge immutable runtime snapshots to Qt"
```

### Task 2: ViewModel Formatting and Command Creation

**Files:**
- Create: `src/cr_elixir_tracker/ui/viewmodels.py`
- Test: `tests/unit/ui/test_viewmodels.py`

**Interfaces:**
- Consumes: `SidePanelViewModel.apply_snapshot(snapshot)`, user intent methods.
- Produces: display-only properties and exact Application Commands.

- [ ] **Step 1: Write the failing test**

```python
def test_correct_intent_uses_current_snapshot_revision(snapshot, event_id):
    from cr_elixir_tracker.ui.viewmodels import SidePanelViewModel
    commands = []
    vm = SidePanelViewModel(commands.append, command_id_factory=lambda: "cmd-1")
    vm.apply_snapshot(snapshot)
    vm.correct_event(event_id, "knight", None)
    assert commands[0].expected_snapshot_revision == snapshot.revision
    assert commands[0].corrected_card_id == "knight"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/ui/test_viewmodels.py -v`  
Expected: FAIL with missing ViewModel.

- [ ] **Step 3: Write minimal implementation**

Map exact Fraction elixir to one decimal display without feeding it back into Domain. Expose reliability badge, sync badge, recent/pending rows, debug values and enabled actions based on lifecycle. Implement start/pause/resume/reset/end, confirm/reject/correct/manual/withdraw/restore/revert by creating commands with current revision and injected UUID factory.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/ui/test_viewmodels.py -v && python -m pytest -q`  
Expected: PASS for all intents, stale snapshot replacement refusal and INCONSISTENT/INCOMPLETE labels.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/ui/viewmodels.py tests/unit/ui/test_viewmodels.py
git commit -m "feat: map snapshots and intents in UI view model"
```

### Task 3: Compact Always-on-Top Side Panel

**Files:**
- Create: `src/cr_elixir_tracker/ui/main_window.py`
- Test: `tests/unit/ui/test_main_window.py`

**Interfaces:**
- Consumes: SidePanelViewModel signals/properties.
- Produces: draggable compact QMainWindow with elixir, phase, recent card, status, pending count and expand control.

- [ ] **Step 1: Write the failing test**

```python
from PySide6.QtCore import Qt

def test_main_window_is_topmost_and_shows_reliability(qtbot, populated_view_model):
    from cr_elixir_tracker.ui.main_window import MainWindow
    window = MainWindow(populated_view_model)
    qtbot.addWidget(window)
    assert window.windowFlags() & Qt.WindowStaysOnTopHint
    assert window.elixir_value.text() == "7.5"
    assert "未完成" in window.reliability_badge.text()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/ui/test_main_window.py -v`  
Expected: FAIL with missing main window.

- [ ] **Step 3: Write minimal implementation**

Build widgets directly in Python: prominent elixir, phase, last card, lifecycle, pending badge and compact controls. Set topmost flag, save/restore user position through an injected settings port, enforce a modest minimum width, and implement title-area dragging. Do not use translucency or capture exclusion APIs.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/ui/test_main_window.py -v && python -m pytest -q`  
Expected: PASS for topmost flag, text updates, drag geometry and no direct Domain mutation.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/ui/main_window.py tests/unit/ui/test_main_window.py
git commit -m "feat: display compact opponent elixir panel"
```

### Task 4: Event Review and Debug Panels

**Files:**
- Create: `src/cr_elixir_tracker/ui/event_panel.py`
- Create: `src/cr_elixir_tracker/ui/debug_panel.py`
- Modify: `src/cr_elixir_tracker/ui/main_window.py`
- Test: `tests/unit/ui/test_event_debug_panels.py`

**Interfaces:**
- Consumes: recent/pending event row models and debug model.
- Produces: confirm/reject/modify/manual/withdraw/restore intents; displays OCR/internal time, residual, phase/rate, FPS/latency and Worker health.

- [ ] **Step 1: Write the failing test**

```python
from PySide6.QtCore import Qt

def test_pending_confirm_click_emits_viewmodel_intent(qtbot, panel_fixture):
    panel, commands = panel_fixture
    qtbot.mouseClick(panel.confirm_button_for("event-1"), Qt.LeftButton)
    assert commands[0].event_id == "event-1"
    assert commands[0].__class__.__name__ == "ConfirmEvent"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/ui/test_event_debug_panels.py -v`  
Expected: FAIL because panels are absent.

- [ ] **Step 3: Write minimal implementation**

Use a small QTableView model with columns time/card/cost/confidence/status/actions. A bounded recent-row count is presentation-only. Correction dialog restricts cards to enabled catalog and time to integer milliseconds converted to ns by ViewModel. Manual add requires card and event time. Debug panel is read-only and explicitly shows unsynced/degraded/capture-gap states.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/ui/test_event_debug_panels.py -v && python -m pytest -q`  
Expected: PASS for each action, pending count, debug refresh and no direct state edits.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/ui/event_panel.py src/cr_elixir_tracker/ui/debug_panel.py src/cr_elixir_tracker/ui/main_window.py tests/unit/ui/test_event_debug_panels.py
git commit -m "feat: review events and runtime diagnostics"
```

### Task 5: Windows Target Window, DPI, and Fixed Capture Geometry

**Files:**
- Create: `src/cr_elixir_tracker/windows/__init__.py`
- Create: `src/cr_elixir_tracker/windows/window_source.py`
- Create: `src/cr_elixir_tracker/windows/dpi.py`
- Test: `tests/unit/windows/test_window_geometry.py`

**Interfaces:**
- Consumes: `WindowLocator.find(WindowSelection) -> WindowHandle`, `resolve_capture_geometry(handle, profile, dpi_api) -> CaptureGeometry`.
- Produces: validated client-area screen coordinates and side-panel placement; explicit mismatch reason.

- [ ] **Step 1: Write the failing test**

```python
def test_fixed_profile_rejects_client_size_mismatch(fake_window_api, fixed_profile):
    from cr_elixir_tracker.windows.window_source import resolve_capture_geometry
    fake_window_api.client_size = (1279, 720)
    result = resolve_capture_geometry(fake_window_api.handle, fixed_profile, fake_window_api)
    assert not result.is_valid
    assert result.reason == "FIXED_RESOLUTION_MISMATCH"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/windows/test_window_geometry.py -v`  
Expected: FAIL with missing Windows package.

- [ ] **Step 3: Write minimal implementation**

Define a narrow WindowApi protocol over enumeration, title/process match, client rect, client-to-screen and DPI awareness. Resolve logical/physical coordinates exactly once and require configured fixed client size. Calculate default panel position adjacent to the game client within current monitor work area. Return reasons for absent, ambiguous, minimized and size mismatch.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/windows/test_window_geometry.py -v && python -m pytest -q`  
Expected: PASS using fake API for 100%/125%/150% DPI and multi-monitor negative coordinates.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/windows tests/unit/windows/test_window_geometry.py
git commit -m "feat: validate fixed Windows capture geometry"
```

### Task 6: Global Hotkey and MSS Capture Adapter

**Files:**
- Modify: `pyproject.toml`
- Create: `src/cr_elixir_tracker/windows/hotkeys.py`
- Create: `src/cr_elixir_tracker/windows/mss_capture.py`
- Test: `tests/unit/windows/test_hotkeys.py`
- Test: `tests/integration/windows/test_mss_capture_contract.py`

**Interfaces:**
- Consumes: `GlobalHotkey.register(combo, callback)`, `MssCaptureAdapter.capture() -> CapturedImage`.
- Produces: Start command trigger on Qt/runtime boundary and BGR contiguous image with capture monotonic time.

- [ ] **Step 1: Write the failing test**

```python
def test_hotkey_callback_submits_start_without_initializing_workers(fake_hotkey_api, command_sink):
    from cr_elixir_tracker.windows.hotkeys import GlobalHotkey
    hotkey = GlobalHotkey(fake_hotkey_api, command_sink)
    hotkey.register("Ctrl+Shift+E")
    fake_hotkey_api.trigger()
    assert command_sink.items[0].__class__.__name__ == "StartMatch"
    assert fake_hotkey_api.initialization_calls == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/windows/test_hotkeys.py -v`  
Expected: FAIL because hotkey adapter is absent.

- [ ] **Step 3: Write minimal implementation**

Add runtime dependency `mss>=10,<11`. Register/unregister once at application lifecycle boundaries and marshal callback to command sink. MSS adapter is initialized during warm-up, captures only validated game client geometry, timestamps immediately around grab with injected monotonic clock, converts BGRA to contiguous BGR and reports minimized/invalid geometry as typed errors. Do not capture the full desktop.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/windows/test_hotkeys.py tests/integration/windows/test_mss_capture_contract.py -v && python -m pytest -q`  
Expected: PASS with fake MSS grab and no real desktop requirement in CI.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml src/cr_elixir_tracker/windows/hotkeys.py src/cr_elixir_tracker/windows/mss_capture.py tests/unit/windows/test_hotkeys.py tests/integration/windows/test_mss_capture_contract.py
git commit -m "feat: capture fixed game window from global hotkey"
```

### Task 7: Fixed Timer OCR Adapter

**Files:**
- Create: `src/cr_elixir_tracker/ocr/__init__.py`
- Create: `src/cr_elixir_tracker/ocr/timer_reader.py`
- Create: `assets/ocr/timer-digits/manifest.example.yaml`
- Test: `tests/unit/ocr/test_timer_reader.py`
- Test: `tests/golden/test_timer_ocr.py`

**Interfaces:**
- Consumes: `TimerOcrReader.read(frame: FramePacket, timer_roi: Rect) -> OcrReading`.
- Produces: displayed timer text/seconds, confidence, phase hint, ROI quality and captured timestamp; it does not project match time or recognize cards.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.ocr.timer_reader import TimerOcrReader

def test_timer_reader_returns_unknown_for_low_margin(timer_ocr_fixture):
    reader = TimerOcrReader(timer_ocr_fixture.templates,
                            minimum_digit_score=0.72,
                            minimum_digit_margin=0.06)
    result = reader.read(timer_ocr_fixture.ambiguous_frame,
                         timer_ocr_fixture.timer_roi)
    assert result.displayed_seconds is None
    assert result.reason == "AMBIGUOUS_DIGIT"
    assert result.captured_at_monotonic_ns == timer_ocr_fixture.ambiguous_frame.captured_at_monotonic_ns
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/ocr/test_timer_reader.py::test_timer_reader_returns_unknown_for_low_margin -v`  
Expected: FAIL with missing `cr_elixir_tracker.ocr.timer_reader`.

- [ ] **Step 3: Write minimal implementation**

Crop only the configured timer ROI, normalize contrast, segment expected digit/separator positions and match against a checksummed 0–9/separator template manifest. Parse only valid configured countdown formats, aggregate confidence from digit score/margin and ROI quality, and return an unknown reading with explicit reason on ambiguity. Preserve Frame capture timestamp; do not consult ClockModel or produce an effective match time. Warm-up loads and verifies all templates before Application Ready.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/ocr/test_timer_reader.py tests/golden/test_timer_ocr.py -v && python -m pytest -q`  
Expected: PASS for valid timer, malformed layout, ambiguous digit, phase hint and temporary missing timer frames.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/ocr assets/ocr/timer-digits tests/unit/ocr/test_timer_reader.py tests/golden/test_timer_ocr.py
git commit -m "feat: read fixed game timer for clock observations"
```

### Task 8: Desktop Composition, Close Flow, and UI Smoke Test

**Files:**
- Create: `src/cr_elixir_tracker/ui/application.py`
- Create: `src/cr_elixir_tracker/desktop_main.py`
- Modify: `src/cr_elixir_tracker/bootstrap.py`
- Create: `tests/integration/ui/test_desktop_composition.py`
- Create: `tests/smoke/test_windows_side_panel.py`

**Interfaces:**
- Consumes: `desktop_main.build_desktop_application(config) -> DesktopApplication`, `run() -> int`.
- Produces: composed real runtime/bridge/window, validated Ready state, graceful close result.

- [ ] **Step 1: Write the failing test**

```python
def test_close_requests_graceful_runtime_shutdown(qtbot, desktop_fixture):
    app, window, runtime = desktop_fixture
    qtbot.addWidget(window)
    window.close()
    assert runtime.shutdown_requested
    assert app.close_report.persistence_drained
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/ui/test_desktop_composition.py -v`  
Expected: FAIL with missing desktop composition.

- [ ] **Step 3: Write minimal implementation**

Keep `ui/application.py` limited to the Qt application/window/bridge host and injected runtime port. In the top-level `desktop_main.py` composition root, load/validate frozen configs, resolve window, build MSS/OCR/Vision/Persistence adapters, warm runtime, then inject its ports into the UI, enable hotkey and show the panel beside target. Close disables commands/hotkey, requests runtime shutdown with deadline, displays explicit error if authoritative persistence did not drain, then quits Qt. Smoke test is Windows-marked and checks attach/Ready/start/snapshot/end without transparent overlay.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/ui/test_desktop_composition.py -v && python -m pytest -q -m "not windows_live"`  
Expected: PASS. On the configured Windows test host run `python -m pytest tests/smoke/test_windows_side_panel.py -v -m windows_live`; expected: PASS with the designated fixed window available.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/ui/application.py src/cr_elixir_tracker/desktop_main.py src/cr_elixir_tracker/bootstrap.py tests/integration/ui tests/smoke/test_windows_side_panel.py
git commit -m "feat: compose Windows side-panel application"
```

### Task 9: Asset Loader, Command Results, and Target Reattach

**Files:**
- Create: `src/cr_elixir_tracker/ui/asset_loader.py`
- Modify: `src/cr_elixir_tracker/ui/bridge.py`
- Modify: `src/cr_elixir_tracker/ui/viewmodels.py`
- Modify: `src/cr_elixir_tracker/windows/window_source.py`
- Test: `tests/integration/ui/test_assets_commands_reattach.py`

**Interfaces:**
- Consumes: `AssetLoader.request(AssetReference)`, `CommandResult(command_id, status, snapshot_revision, reason)`, `WindowAttachmentMonitor.poll()`.
- Produces: cached Qt-safe thumbnails, user-visible command accepted/conflict/failure feedback and explicit detached/reattached lifecycle messages.

- [ ] **Step 1: Write the failing test**

```python
def test_target_loss_blocks_start_and_matching_window_can_reattach(ui_attachment_harness):
    ui_attachment_harness.detach_target()
    assert ui_attachment_harness.view_model.target_status == "DETACHED"
    assert not ui_attachment_harness.view_model.start_enabled
    ui_attachment_harness.present_same_profile_window()
    ui_attachment_harness.poll_attachment()
    assert ui_attachment_harness.view_model.target_status == "ATTACHED"
    assert ui_attachment_harness.view_model.start_enabled
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/ui/test_assets_commands_reattach.py::test_target_loss_blocks_start_and_matching_window_can_reattach -v`  
Expected: FAIL because attachment monitoring and result feedback are absent.

- [ ] **Step 3: Write minimal implementation**

AssetLoader reads only verified AssetReference bytes on a single background loader thread, bounds its LRU by configured byte count and emits decoded image data to Qt main thread for QPixmap creation. Bridge routes immutable CommandResult objects; ViewModel correlates by command ID and displays accepted/already-processed/conflict/failure without changing state itself. Attachment monitor polls the selected process/title/handle, emits detached on disappearance or geometry mismatch, and reattaches only a uniquely matching fixed-profile window; a detach during a Match opens a runtime capture gap rather than silently continuing.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/ui/test_assets_commands_reattach.py -v && python -m pytest -q`  
Expected: PASS for cache bound, corrupt asset, command conflict, target loss, ambiguous replacement and unique reattach.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/ui/asset_loader.py src/cr_elixir_tracker/ui/bridge.py src/cr_elixir_tracker/ui/viewmodels.py src/cr_elixir_tracker/windows/window_source.py tests/integration/ui/test_assets_commands_reattach.py
git commit -m "feat: surface command results and recover window attachment"
```
