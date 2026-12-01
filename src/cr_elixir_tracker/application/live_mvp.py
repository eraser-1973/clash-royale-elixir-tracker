"""In-memory capture handoff and suggestion handling for the manual MVP."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, field
from threading import Condition, Event, Thread
from time import monotonic, monotonic_ns

from cr_elixir_tracker.capture.client import CaptureError, ClientFrame, WindowGrabber
from .live_vision import LiveVision, PlaySuggestion
from .manual_match_snapshot import ManualMatchSnapshot
from cr_elixir_tracker.vision.models import VisionOutput


@dataclass(frozen=True, slots=True)
class LiveUpdate:
    status: str
    detail: str = ""
    frame_count: int = 0
    suggestions: tuple[PlaySuggestion, ...] = ()
    evidence: tuple[VisionOutput, ...] = ()

    gap_transitions: tuple[tuple[str, int], ...] = ()

    @property
    def balance_available(self) -> bool:
        return self.status == "LIVE"


def display_estimate(snapshot, update: LiveUpdate | None):
    """None means a manual match. Live capture must be healthy to expose a balance."""
    return snapshot.estimated_elixir if update is None or update.balance_available else None


class SuggestionInbox:
    limit = 32

    def __init__(self):
        self._pending: dict[str, PlaySuggestion] = {}
        self._resolved: set[str] = set()

    @property
    def pending(self) -> tuple[PlaySuggestion, ...]:
        return tuple(self._pending.values())

    def accept(self, suggestions: tuple[PlaySuggestion, ...]):
        additions = {s.suggestion_id: s for s in suggestions
                     if s.suggestion_id not in self._resolved and s.suggestion_id not in self._pending}
        if len(self._pending) + len(additions) > self.limit:
            raise CaptureError("REVIEW_BACKLOG", "Too many pending suggestions. End to preserve the confirmed plays.")
        self._pending.update(additions)

    def reject(self, suggestion_id: str):
        if self._pending.pop(suggestion_id, None) is not None:
            self._resolved.add(suggestion_id)

    def get(self, suggestion_id: str) -> PlaySuggestion | None:
        return self._pending.get(suggestion_id)

    def confirm(self, suggestion_id: str, controller, card_id: str | None = None):
        suggestion = self.get(suggestion_id)
        if suggestion is None:
            return controller.snapshot
        card = suggestion.card_id if card_id is None else card_id
        if not card:
            raise ValueError("Select a card before confirming this suggestion.")
        snapshot = controller.confirm_detected_play(card, suggestion.match_time_ns,
                                                    command_id=suggestion_id)
        self.reject(suggestion_id)
        return snapshot


@dataclass(slots=True)
class _Run:
    started_ns: int
    cancel: Event = field(default_factory=Event)
    gate: Condition = field(default_factory=Condition)
    # Capture replaces this single slot whenever Vision is busy.
    latest: ClientFrame | None = None
    completed: list[PlaySuggestion] = field(default_factory=list)
    evidence: list[VisionOutput] = field(default_factory=list)
    failure: CaptureError | None = None
    occlusion: CaptureError | None = None
    gap_transitions: list[tuple[str, int]] = field(default_factory=list)
    epoch: int = 0
    processed_epoch: int = -1
    resumed_ns: int = 0
    draining: bool = False
    frame_count: int = 0
    last_processed_ns: int | None = None
    threads: tuple[Thread, ...] = ()


class LiveCapture:
    """A single selected client, two background loops, one replaceable frame."""

    def __init__(self, backend, pipeline_factory, *, interval_s=.05, stall_ns=2_000_000_000, audit=False):
        self.backend = backend
        self.pipeline_factory = pipeline_factory
        self.interval_s = interval_s
        self.stall_ns = stall_ns
        self.audit = audit
        if self.interval_s <= 0 or self.stall_ns <= 0:
            raise ValueError("Capture cadence and stall time must be positive.")
        self._run: _Run | None = None

    def windows(self):
        return self.backend.windows()

    def dock_panel(self, target, panel_hwnd):
        dock = getattr(self.backend, "dock_panel", None)
        if dock is not None:
            dock(target, panel_hwnd)

    def present_target(self, target):
        present = getattr(self.backend, "present_target", None)
        if present is not None:
            present(target)

    def start(self, target, session_id: str, generation: int, started_ns: int):
        if self._run is not None and any(t.is_alive() for t in self._run.threads):
            raise ValueError("Previous capture is still stopping. Try Start again.")
        run = _Run(started_ns)
        grabber = WindowGrabber(self.backend, target)
        run.threads = (
            Thread(target=self._capture, args=(run, grabber), daemon=True, name="mvp-capture"),
            Thread(target=self._process, args=(run, session_id, generation), daemon=True, name="mvp-vision"),
        )
        self._run = run
        for worker in run.threads:
            worker.start()

    def _stop_locked(self, run, *, preserve=False):
        run.cancel.set()
        run.latest = None
        if not preserve:
            run.completed.clear()
            run.evidence.clear()
        run.gate.notify_all()

    def _fail(self, run, error):
        with run.gate:
            if not run.cancel.is_set():
                run.failure = error
                self._stop_locked(run, preserve=self.audit)

    def stop(self):
        if self._run is not None:
            with self._run.gate:
                self._run.failure = None
                self._stop_locked(self._run)

    def wait_stopped(self, seconds):
        if self._run is None:
            return True
        deadline = monotonic()+seconds
        for thread in self._run.threads:
            thread.join(timeout=max(0, deadline-monotonic()))
        return not any(thread.is_alive() for thread in self._run.threads)

    def poll(self):
        run = self._run
        if run is None:
            return LiveUpdate("STOPPED")
        with run.gate:
            if not run.cancel.is_set() and run.occlusion is None:
                anchor = max(run.resumed_ns, run.last_processed_ns or run.started_ns)
                if monotonic_ns()-anchor >= self.stall_ns:
                    run.failure = CaptureError("CAPTURE_STALLED", "No recent processed client frame.")
                    self._stop_locked(run, preserve=self.audit)
            if not self.audit and run.cancel.is_set() and run.failure is None:
                return LiveUpdate("STOPPED")
            return self._take_locked(run)

    def stop_and_drain(self):
        run = self._run
        if run is None:
            return LiveUpdate("STOPPED")
        with run.gate:
            run.draining = True
            run.gate.notify_all()
        stopped = self.wait_stopped(1)
        with run.gate:
            if not stopped and run.failure is None:
                run.failure = CaptureError("CAPTURE_DRAIN_TIMEOUT", "Capture or Vision did not stop before the audit deadline.")
            self._stop_locked(run, preserve=True)
            return self._take_locked(run)

    @staticmethod
    def _take_locked(run):
        status = "LIVE" if run.processed_epoch == run.epoch else "STARTING"
        detail = ""
        if run.failure is not None:
            status, detail = run.failure.code, str(run.failure)
        elif run.occlusion is not None:
            status, detail = "WINDOW_OCCLUDED", str(run.occlusion)
        elif run.cancel.is_set():
            status = "STOPPED"
        update = LiveUpdate(status, detail, run.frame_count, tuple(run.completed),
                            tuple(run.evidence), tuple(run.gap_transitions))
        run.gap_transitions.clear()
        run.completed.clear()
        run.evidence.clear()
        return update

    def _capture(self, run, grabber):
        try:
            while not run.cancel.is_set():
                with run.gate:
                    if run.draining:
                        return
                before = monotonic()
                try:
                    captured = grabber.sample()
                except CaptureError as error:
                    if error.code != "WINDOW_OCCLUDED":
                        raise
                    with run.gate:
                        if run.cancel.is_set():
                            return
                        if run.occlusion is None:
                            run.gap_transitions.append(("START", monotonic_ns()))
                            run.epoch += 1
                            run.latest = None
                        run.occlusion = error
                        run.gate.wait_for(lambda: run.cancel.is_set() or run.draining, timeout=.25)
                    continue
                with run.gate:
                    if run.cancel.is_set() or run.draining:
                        return
                    if run.occlusion is not None:
                        run.resumed_ns = captured.captured_ns
                        run.gap_transitions.append(("END", captured.captured_ns))
                        run.occlusion = None
                    run.latest = captured
                    run.gate.notify()
                run.cancel.wait(max(0, self.interval_s-(monotonic()-before)))
        except CaptureError as error:
            self._fail(run, error)
        except Exception as error:
            self._fail(run, CaptureError("CAPTURE_FAILED", str(error)))

    def _process(self, run, session_id, generation):
        try:
            vision_epoch = -1
            while True:
                with run.gate:
                    run.gate.wait_for(lambda: run.cancel.is_set() or run.draining or run.latest is not None)
                    if run.cancel.is_set() or (run.draining and run.latest is None):
                        return
                    frame, run.latest = run.latest, None
                    epoch = run.epoch
                if vision_epoch != epoch:
                    size = (frame.image.shape[1], frame.image.shape[0])
                    vision = LiveVision(self.pipeline_factory(size), session_id, generation,
                                        run.started_ns, capture_epoch=epoch)
                    vision_epoch = epoch
                if self.audit:
                    evidence, suggestions = vision.process_audit(frame)
                else:
                    evidence, suggestions = (), vision.process(frame)
                with run.gate:
                    if run.cancel.is_set():
                        return
                    if len(run.completed)+len(suggestions) > SuggestionInbox.limit:
                        raise CaptureError("REVIEW_BACKLOG", "The pending suggestion buffer is full.")
                    if len(run.evidence) + len(evidence) > 128:
                        raise CaptureError("AUDIT_BACKLOG", "The Vision evidence buffer is full.")
                    run.completed.extend(suggestions)
                    run.evidence.extend(evidence)
                    run.processed_epoch = epoch
                    run.frame_count += 1
                    run.last_processed_ns = frame.captured_ns
        except CaptureError as error:
            self._fail(run, error)
        except Exception as error:
            self._fail(run, CaptureError("VISION_FAILED", str(error)))


class AuditedLiveSession:
    """Serialize capture handoff with commands on the audit owner's thread."""

    def __init__(self, runtime, live, *, live_issue=""):
        self.runtime = runtime
        self.live = live
        self._live_issue = live_issue
        self._watching = False

    def get_snapshot(self):
        return self.runtime.get_snapshot()

    def start_session(self, target, started_at_ns):
        if target is not None and self._live_issue:
            raise ValueError(self._live_issue)
        if target is not None and (self.live is None or not self.live.wait_stopped(0)):
            raise ValueError("Capture is unavailable or previous workers are still stopping.")
        snap = self.runtime.start_session(started_at_ns=started_at_ns, capture=target is not None)
        if target is not None:
            try:
                self.live.start(target, str(snap.session_id), snap.generation, started_at_ns)
            except (ValueError, OSError) as error:
                self.runtime.capture_failed("CAPTURE_START_FAILED", str(error))
            else:
                self._watching = True
        return self.get_snapshot()

    def _ingest(self, update):
        for transition, timestamp in update.gap_transitions:
            self.runtime.capture_gap_transition(transition, timestamp)
        if update.evidence or update.suggestions:
            self.runtime.handle_vision_output(update.evidence, update.suggestions)
        if update.status == "LIVE":
            self.runtime.capture_live()
        elif update.status == "WINDOW_OCCLUDED":
            self.runtime.capture_obstructed(update.detail)
        elif update.status not in ("STARTING", "STOPPED"):
            self._watching = False
            self.runtime.capture_failed(update.status, update.detail)

    def tick(self):
        snap = self.get_snapshot()
        if self._watching:
            try:
                if snap.audit_status == "COMMITTED":
                    self._ingest(self.live.poll())
                if self.get_snapshot().audit_status != "COMMITTED":
                    self.live.stop()
                    self._watching = False
            except ValueError as error:
                self.live.stop()
                self._watching = False
                self.runtime.capture_failed("VISION_HANDOFF_INVALID", str(error))
            except RuntimeError:
                self.live.stop()
                self._watching = False
                raise
        snap = self.runtime.refresh()
        if self._watching and snap.match_status == "TIEBREAKER":
            self._drain()
        return self.get_snapshot()

    def _drain(self):
        update = self.live.stop_and_drain()
        self._watching = False
        try:
            self._ingest(update)
        except ValueError as error:
            self.runtime.capture_failed("VISION_HANDOFF_INVALID", str(error))
        if update.frame_count == 0 and update.status == "STOPPED":
            self.runtime.capture_failed("NO_OBSERVED_FRAMES", "Session ended before any frame was processed.")
        self.runtime.capture_stopped()

    def end_session(self, session_id, generation):
        snap = self.get_snapshot()
        if (session_id, generation) != (snap.session_id, snap.generation):
            raise ValueError("Wrong session or generation.")
        if self._watching:
            self._drain()
        return self.runtime.end_session(session_id, generation)

    def shutdown(self):
        snap = self.get_snapshot()
        try:
            if snap.match_status in ("RUNNING", "TIEBREAKER") and snap.audit_status == "COMMITTED":
                self.end_session(snap.session_id, snap.generation)
        finally:
            if self.live is not None:
                self.live.stop()
                self.live.wait_stopped(1)


class AuditRuntimeWorker:
    """One executor thread owns the runtime and its thread-affine SQLite connection."""

    def __init__(self, open_session):
        self._open_session = open_session
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mvp-audit")
        self._resources = ExitStack()
        self._session = None

    def submit(self, operation, *args, **kwargs):
        return self._executor.submit(self._run, operation, args, kwargs)

    def _run(self, operation, args, kwargs):
        try:
            if self._session is None:
                self._session = self._resources.enter_context(self._open_session())
            owner = (self._session.runtime if operation in
                     ("confirm_event", "reject_event", "correct_event", "add_manual_event")
                     else self._session)
            snapshot = getattr(owner, operation)(*args, **kwargs)
            return snapshot, ""
        except Exception as error:
            if self._session is None:
                snapshot = ManualMatchSnapshot(audit_status="PERSISTENCE_FAILED", audit_detail=str(error))
            else:
                snapshot = self._session.get_snapshot()
                if snapshot.audit_status != "COMMITTED" and self._session.live is not None:
                    self._session.live.stop()
            return snapshot, str(error)

    def close(self):
        def close_owned():
            try:
                if self._session is not None:
                    self._session.shutdown()
            finally:
                self._resources.close()
        try:
            self._executor.submit(close_owned).result()
        finally:
            self._executor.shutdown()
