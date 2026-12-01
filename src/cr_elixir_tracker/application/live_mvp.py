"""In-memory capture handoff and suggestion handling for the manual MVP."""

from dataclasses import dataclass, field
from threading import Condition, Event, Thread
from time import monotonic, monotonic_ns

from cr_elixir_tracker.capture.client import CaptureError, ClientFrame, WindowGrabber
from .live_vision import LiveVision, PlaySuggestion


@dataclass(frozen=True, slots=True)
class LiveUpdate:
    status: str
    detail: str = ""
    frame_count: int = 0
    suggestions: tuple[PlaySuggestion, ...] = ()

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
    failure: CaptureError | None = None
    frame_count: int = 0
    last_processed_ns: int | None = None
    threads: tuple[Thread, ...] = ()


class LiveCapture:
    """A single selected client, two background loops, one replaceable frame."""

    def __init__(self, backend, pipeline_factory, *, interval_s=.05, stall_ns=2_000_000_000):
        self.backend = backend
        self.pipeline_factory = pipeline_factory
        self.interval_s = interval_s
        self.stall_ns = stall_ns
        if self.interval_s <= 0 or self.stall_ns <= 0:
            raise ValueError("Capture cadence and stall time must be positive.")
        self._run: _Run | None = None

    def windows(self):
        return self.backend.windows()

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

    def _stop_locked(self, run):
        run.cancel.set()
        run.latest = None
        run.completed.clear()
        run.gate.notify_all()

    def _fail(self, run, error):
        with run.gate:
            if not run.cancel.is_set():
                run.failure = error
                self._stop_locked(run)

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
            if not run.cancel.is_set():
                anchor = run.last_processed_ns if run.last_processed_ns is not None else run.started_ns
                if monotonic_ns()-anchor >= self.stall_ns:
                    run.failure = CaptureError("CAPTURE_STALLED", "No recent processed client frame.")
                    self._stop_locked(run)
            if run.failure is not None:
                return LiveUpdate(run.failure.code, str(run.failure), run.frame_count)
            if run.cancel.is_set():
                return LiveUpdate("STOPPED")
            status = "LIVE" if run.frame_count else "STARTING"
            completed = tuple(run.completed)
            run.completed.clear()
            return LiveUpdate(status, frame_count=run.frame_count, suggestions=completed)

    def _capture(self, run, grabber):
        try:
            while not run.cancel.is_set():
                before = monotonic()
                captured = grabber.sample()
                with run.gate:
                    if run.cancel.is_set():
                        return
                    run.latest = captured
                    run.gate.notify()
                run.cancel.wait(max(0, self.interval_s-(monotonic()-before)))
        except CaptureError as error:
            self._fail(run, error)
        except Exception as error:
            self._fail(run, CaptureError("CAPTURE_FAILED", str(error)))

    def _process(self, run, session_id, generation):
        try:
            vision = None
            while True:
                with run.gate:
                    run.gate.wait_for(lambda: run.cancel.is_set() or run.latest is not None)
                    if run.cancel.is_set():
                        return
                    frame, run.latest = run.latest, None
                if vision is None:
                    size = (frame.image.shape[1], frame.image.shape[0])
                    vision = LiveVision(self.pipeline_factory(size), session_id, generation, run.started_ns)
                suggestions = vision.process(frame)
                with run.gate:
                    if run.cancel.is_set():
                        return
                    if len(run.completed)+len(suggestions) > SuggestionInbox.limit:
                        raise CaptureError("REVIEW_BACKLOG", "The pending suggestion buffer is full.")
                    run.completed.extend(suggestions)
                    run.frame_count += 1
                    run.last_processed_ns = frame.captured_ns
        except CaptureError as error:
            self._fail(run, error)
        except Exception as error:
            self._fail(run, CaptureError("VISION_FAILED", str(error)))

