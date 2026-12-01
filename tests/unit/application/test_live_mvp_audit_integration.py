"""Original evidence and loss boundaries through the Phase 2 adapter."""

from dataclasses import replace
from types import SimpleNamespace
from threading import Event, Thread
from time import monotonic_ns

import numpy as np

from cr_elixir_tracker.application.live_mvp import LiveCapture
from cr_elixir_tracker.application.live_vision import LiveVision, PROFILES
from cr_elixir_tracker.capture.client import ClientFrame, ClientRect, WindowTarget
from cr_elixir_tracker.vision.models import VisionOutput


def test_adapter_hands_off_raw_before_settle_and_preserves_cross_side_label():
    profile = PROFILES[(675, 1200)]
    raw = VisionOutput(
        "frame-0", "candidate-a", "session", 3, 0, profile.profile_id,
        10, 10, 10, 10, 10, 10, 0, "FINALIZED", "goblins", .9, .8, .85, (),
        {"bounds_frame": {"x": 45, "y": 400, "width": 20, "height": 20}},
    )
    excluded = replace(raw, candidate_id="candidate-b",
                       diagnostics={"bounds_frame": {"x": 106, "y": 152, "width": 20, "height": 20}})
    stream = iter(((raw, excluded), ()))
    pipeline = SimpleNamespace(profile=profile, process=lambda _: next(stream))
    live = LiveVision(pipeline, "session", 3, 10)
    image = np.zeros((1200, 675, 3), np.uint8)
    evidence, suggestions = live.process_audit(ClientFrame(image, 0, 10))
    assert evidence == (raw, excluded)
    assert suggestions == ()
    evidence, (suggestion,) = live.process_audit(ClientFrame(image, 1, 800_000_010))
    assert not evidence
    assert suggestion.candidate_ids == ("candidate-a",)
    assert suggestion.card_id is None
    assert raw.predicted_card_id == "goblins"


def test_end_waits_for_inflight_vision_and_returns_its_audit_evidence():
    profile = PROFILES[(675, 1200)]
    waiting, release = Event(), Event()

    def process(frame):
        waiting.set()
        assert release.wait(1.5)
        stamp = frame.captured_at_monotonic_ns
        return (VisionOutput(
            frame.frame_id, "one", frame.session_id, frame.generation, frame.source_sequence,
            profile.profile_id, stamp, stamp, stamp, stamp, stamp, stamp, 0,
            "FINALIZED", "bomber", .9, .9, .9, (), {},
        ),)

    pipeline = SimpleNamespace(profile=profile, process=process)
    backend = SimpleNamespace(client_rect=lambda _: ClientRect(0, 0, 675, 1200),
                              grab=lambda _: np.zeros((1200, 675, 3), np.uint8))
    live = LiveCapture(backend, lambda _: pipeline, audit=True)
    updates = []
    live.start(WindowTarget(1, 2, "synthetic"), "session", 1, monotonic_ns())
    try:
        assert waiting.wait(1)
        draining = Thread(target=lambda: updates.append(live.stop_and_drain()))
        draining.start()
        # The returned update must keep evidence published after drain began.
        draining.join(.05)
        release.set()
        draining.join(2)
        [result] = updates
        assert result.status == "STOPPED"
        assert any(r.candidate_id == "one" for r in result.evidence)
    finally:
        release.set()
        live.stop()
        assert live.wait_stopped(2)
