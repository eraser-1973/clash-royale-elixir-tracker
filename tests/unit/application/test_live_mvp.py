from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from time import monotonic, monotonic_ns, sleep

import numpy as np
import pytest

from cr_elixir_tracker.application.live_mvp import LiveCapture, LiveUpdate, SuggestionInbox, display_estimate
from cr_elixir_tracker.application.live_vision import LiveVision, PROFILES
from cr_elixir_tracker.application.manual_match_controller import ManualMatchController
from cr_elixir_tracker.capture.client import CaptureError, ClientFrame, ClientRect, WindowGrabber, WindowTarget
from cr_elixir_tracker.config import load_versioned_yaml
from cr_elixir_tracker.vision.models import VisionOutput
from cr_elixir_tracker.vision.pipeline import VisionPipeline

ROOT = Path(__file__).resolve().parents[3]
MS = 1_000_000
TARGET = WindowTarget(17, 21, "Client")
SIZE = (675, 1200)


@pytest.fixture
def setup_match():
    cards = load_versioned_yaml(ROOT / "configs/cards.mvp.yaml").card_catalog
    rules = load_versioned_yaml(ROOT / "configs/rules.mvp.yaml").game_rules
    now = [1_000 * MS]
    controller = ManualMatchController(cards, rules, monotonic_ns=lambda: now[0])
    controller.start_match()
    return controller, now


class Backend:
    def __init__(self):
        self.target = TARGET
        self.rect = ClientRect(-675, 30, *SIZE)
        self.problem = None
        self.calls = []

    def windows(self):
        return (self.target,)

    def client_rect(self, target):
        if target != self.target:
            raise CaptureError("WINDOW_CLOSED", "Target window closed or replaced")
        if self.problem == "MINIMIZED":
            raise CaptureError("MINIMIZED", "Minimized")
        return self.rect

    def grab(self, rect):
        self.calls.append(rect)
        if self.problem == "CAPTURE_FAILED":
            raise OSError("Grab failed")
        return np.zeros((rect.height, rect.width, 3), dtype=np.uint8)


def test_selects_exact_client_and_preserves_physical_coordinates():
    backend = Backend()
    (selected,) = backend.windows()
    assert (selected.hwnd, selected.pid) == (17, 21)
    grabber = WindowGrabber(backend, selected, clock=iter([10, 12]).__next__)
    first, second = grabber.sample(), grabber.sample()
    assert backend.calls == [ClientRect(-675, 30, 675, 1200)] * 2
    assert (first.sequence, second.sequence, first.captured_ns, second.captured_ns) == (0, 1, 10, 12)


@pytest.mark.parametrize("failure", ["WINDOW_CLOSED", "MINIMIZED", "UNSUPPORTED_RESOLUTION", "CAPTURE_FAILED"])
def test_capture_does_not_publish_a_frame_on_invalid_window(failure):
    backend = Backend()
    if failure == "WINDOW_CLOSED":
        backend.target = WindowTarget(TARGET.hwnd, TARGET.pid + 1, "Different process")
    elif failure == "UNSUPPORTED_RESOLUTION":
        backend.rect = ClientRect(0, 0, 674, 1200)
    else:
        backend.problem = failure
    with pytest.raises(CaptureError, match=failure):
        WindowGrabber(backend, TARGET).sample()
    assert len(backend.calls) == (failure == "CAPTURE_FAILED")


def test_rejects_nonincreasing_capture_clock():
    grabber = WindowGrabber(Backend(), TARGET, clock=lambda: 1)
    assert grabber.sample().sequence == 0
    with pytest.raises(CaptureError, match="CAPTURE_FAILED"):
        grabber.sample()


def test_resize_between_two_supported_profiles_still_invalidates_capture():
    backend = Backend()
    capture = WindowGrabber(backend, TARGET, clock=iter([1, 2]).__next__)
    capture.sample()
    backend.rect = ClientRect(0, 0, 1920, 1200)
    with pytest.raises(CaptureError, match="RESIZED"):
        capture.sample()
    assert len(backend.calls) == 1


def vision_output(start, *, cid="a", card="giant", x=220, y=310, t=100, life="FINALIZED"):
    return VisionOutput(
        "s:5", cid, "s", 1, 5, PROFILES[SIZE].profile_id,
        start + t*MS, start + t*MS, start + t*MS, start + (t+100)*MS,
        start + (t+110)*MS, start + (t+120)*MS, 100*MS,
        life, card, .8, .6 if card else 0, .72 if card else .8, (),
        {"bounds_frame": {"x": x, "y": y, "width": 25, "height": 22}},
    )


class PipelineInduce:
    def __init__(self, outputs):
        self.outputs = outputs
        self.profile = PROFILES[SIZE]
        self.frames = []

    def process(self, frame):
        self.frames.append(frame)
        return self.outputs.pop(0) if self.outputs else ()


def packet(when=2_000*MS):
    return WindowGrabber(Backend(), TARGET, clock=lambda: when).sample()


def test_adapter_filters_side_and_cancelled_reports_original_deploy_time():
    start = 1_000 * MS
    pipeline = PipelineInduce([(
        vision_output(start), vision_output(start,cid="bottom",y=810),
        vision_output(start,cid="tower",x=155,y=205),
        vision_output(start,cid="cancel",life="CANCELLED"),
    )])
    live = LiveVision(pipeline, "s", 1, start)
    (suggestion,) = live.process(packet())
    stored = pipeline.frames[0]
    assert stored.session_id == "s" and stored.generation == 1
    assert stored.captured_at_monotonic_ns == 2_000*MS and not stored.image.flags.writeable
    assert stored.image.shape == (1200,675,3)
    assert suggestion.card_id == "giant" and suggestion.confidence == .72
    assert suggestion.side == "TOP_RED" and suggestion.match_time_ns == 100 * MS


def test_compatible_pipeline_receives_frame_and_real_provisional_recognizer():
    from cr_elixir_tracker.application.live_vision import make_pipeline
    pipeline = make_pipeline(SIZE, ROOT/"assets/templates/mvp_provisional")
    live = LiveVision(pipeline, "s", 1, 0)
    assert isinstance(pipeline, VisionPipeline)
    assert live.process(packet()) == ()


def test_weak_motion_is_auditable_without_absorbing_a_reviewable_unknown():
    start = 1000 * MS
    base = vision_output(start, cid="tiny", card=None)
    weak = replace(base, diagnostics={**base.diagnostics, "recognition": {"reason": "insufficient_patch_quality"}})
    unresolved = replace(base, candidate_id="scored", diagnostics={
        **base.diagnostics, "recognition": {"reason": "below_score_or_margin"}})
    live = LiveVision(PipelineInduce([(weak, unresolved)]), "s", 1, start)
    raw, reviews = live.process_audit(packet())
    assert {o.candidate_id for o in raw} == {"tiny", "scored"}
    assert [s.candidate_ids for s in reviews] == [("scored",)]


def test_same_size_nonletterboxed_client_is_rejected_before_pipeline():
    pipeline = PipelineInduce([])
    pipeline.profile = PROFILES[(1920, 1200)]
    frame = ClientFrame(np.full((1200, 1920, 3), 120, np.uint8), 0, 1)
    with pytest.raises(CaptureError, match="UNSUPPORTED_VIEWPORT"):
        LiveVision(pipeline, "s", 1, 0).process(frame)
    assert not pipeline.frames


@pytest.mark.parametrize("foreign_sidebar_pixels", [False, True])
def test_letterboxed_layout_checks_outside_own_panel(foreign_sidebar_pixels):
    pipeline = PipelineInduce([])
    pipeline.profile = PROFILES[(1920, 1200)]
    image = np.zeros((1200, 1920, 3), dtype=np.uint8)
    image[:, 623:1298] = 120
    image[40:740, 16:556] = 200
    if foreign_sidebar_pixels:
        image[760:960, 16:556] = 180
    frame = ClientFrame(image, 0, 1, sidebar_exclusions=((16, 40, 556, 740),))

    live = LiveVision(pipeline, "s", 1, 0)
    if foreign_sidebar_pixels:
        with pytest.raises(CaptureError, match="UNSUPPORTED_VIEWPORT"):
            live.process(frame)
        assert not pipeline.frames
    else:
        assert live.process(frame) == ()
        assert len(pipeline.frames) == 1
        assert (pipeline.frames[0].image[100, 100] == 200).all()


@pytest.mark.parametrize("card", ["minions", "goblins"])
def test_grouped_units_and_repeat_track_yield_single_unresolved_suggestion(card):
    start = 1_000 * MS
    a = vision_output(start,cid="a",card=card)
    b = vision_output(start,cid="b",card=card,x=253,t=150)
    live = LiveVision(PipelineInduce([(a,b,a),(b,)]), "s", 1, start)
    (suggestion,) = live.process(packet())
    assert suggestion.card_id is None and suggestion.status == "AMBIGUOUS"
    assert suggestion.candidate_ids == ("a","b")
    assert suggestion.match_time_ns == 100 * MS
    assert live.process(packet(2_060*MS)) == ()


def test_rearm_in_same_area_while_first_group_settles_is_not_a_second_charge():
    start = 1_000 * MS
    first = vision_output(start, cid="a", card="minions")
    rearm = vision_output(start, cid="z", card="minions", x=250, t=600)
    live = LiveVision(PipelineInduce([(first,), (rearm,), ()]), "s", 1, start)
    assert live.process(packet(1_300*MS)) == ()
    assert len(live.process(packet(1_800*MS))) == 0
    (suggestion,) = live.process(packet(2_500*MS))
    assert suggestion.candidate_ids == ("a","z") and suggestion.status == "AMBIGUOUS"


def test_unknown_goes_to_manual_selection_without_charging(setup_match):
    controller,now = setup_match
    start = now[0]
    live = LiveVision(PipelineInduce([(vision_output(start,card=None),)]), "s", 1, start)
    (suggestion,) = live.process(packet())
    assert suggestion.status == "UNKNOWN" and suggestion.card_id is None
    inbox = SuggestionInbox()
    inbox.accept((suggestion,))
    now[0] += 1_000 * MS
    with pytest.raises(ValueError,match="Select a card"):
        inbox.confirm(suggestion.suggestion_id, controller)
    assert not controller.facts
    inbox.reject(suggestion.suggestion_id)
    inbox.accept((suggestion,))
    assert inbox.pending == () and not controller.facts


@pytest.mark.parametrize("card,cost",[
    ("giant",5),("minions",3),("baby_dragon",4),("goblins",2),
    ("musketeer",4),("cannon",3),("bomber",2),("mini_pekka",4),
])
def test_manual_choice_deducts_exact_cost_once_at_event_time(setup_match,card,cost):
    controller,now = setup_match
    start = now[0]
    live = LiveVision(PipelineInduce([(vision_output(start,card=None),)]), "s", 1, start)
    (suggestion,) = live.process(packet())
    inbox = SuggestionInbox()
    inbox.accept((suggestion,))
    now[0] += 1_000 * MS
    first = inbox.confirm(suggestion.suggestion_id, controller, card)
    assert inbox.confirm(suggestion.suggestion_id, controller, card) == first
    controller.confirm_detected_play(card, 100*MS, command_id=suggestion.suggestion_id)
    assert len(controller.facts) == 1
    assert controller.facts[0].effective_match_time_ns == 100*MS
    assert first.estimated_elixir == 8-cost+Fraction(5,14)


def await_update(service, status):
    limit = monotonic()+3
    while monotonic() < limit:
        update = service.poll()
        if update.status == status:
            return update
        sleep(.01)
    pytest.fail(f"Timed out waiting for {status}: {update}")


def test_end_stops_capture_and_does_not_publish_queued_frames():
    backend = Backend()
    service = LiveCapture(backend, lambda *_: PipelineInduce([]), interval_s=.02)
    service.start(TARGET, "s", 1, monotonic_ns())
    try:
        await_update(service, "LIVE")
    finally:
        service.stop()
    assert service.wait_stopped(.7)
    count = len(backend.calls)
    sleep(.04)
    assert len(backend.calls) == count
    assert service.poll() == LiveUpdate("STOPPED")


def test_capture_failure_withdraws_live_balance_immediately(setup_match):
    controller, _ = setup_match
    backend = Backend()
    service = LiveCapture(backend, lambda *_: PipelineInduce([]), interval_s=.02)
    service.start(TARGET, "s", 1, monotonic_ns())
    try:
        assert display_estimate(controller.snapshot, await_update(service, "LIVE")) == 8
        backend.problem = "MINIMIZED"
        failure = await_update(service, "MINIMIZED")
        assert not failure.balance_available and failure.suggestions == ()
        assert display_estimate(controller.snapshot, failure) is None
    finally:
        service.stop()
        assert service.wait_stopped(.7)


def test_qt_selected_window_start_confirm_and_end(setup_match, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from cr_elixir_tracker.application.live_vision import PlaySuggestion
    from cr_elixir_tracker.ui.manual_mvp_window import ManualMvpWindow

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    controller, now = setup_match
    controller.end_match()

    class FakeLive:
        stopped = True
        current = LiveUpdate("STARTING")

        def windows(self):
            return (TARGET,)

        def wait_stopped(self, _):
            return self.stopped

        def start(self, selected, session, generation, started_ns):
            assert selected == TARGET and generation == 2
            assert session == str(controller.snapshot.session_id) and started_ns == now[0]
            self.stopped = False

        def stop(self):
            self.stopped = True

        def poll(self):
            return self.current

    capture = FakeLive()
    window = ManualMvpWindow(controller, live=capture)
    try:
        window.target_windows.setCurrentIndex(1)
        window.start_button.click()
        assert not capture.stopped
        assert window.elixir_label.text() == "— / 10"
        now[0] += 1_000*MS
        suggestion = PlaySuggestion("test", ("a",), "giant", .8, 100*MS, "PROVISIONAL")
        capture.current = LiveUpdate("LIVE", frame_count=4, suggestions=(suggestion,))
        window.refresh_timer.timeout.emit()
        assert window.plays_table.item(0, 0).text() == "Giant"
        window.refresh_timer.timeout.emit()
        assert len(controller.facts) == 1 and window.elixir_label.text() == "3.36 / 10"
        capture.current = LiveUpdate("WINDOW_CLOSED", "Selected window closed.")
        window.refresh_timer.timeout.emit()
        assert window.elixir_label.text() == "— / 10" and not window.confirm_button.isEnabled()
        window.end_button.click()
        assert capture.stopped and controller.snapshot.match_status == "ENDED"
        app.processEvents()
    finally:
        window.close()



def test_occluded_capture_retries_at_original_size_and_records_each_gap():
    from threading import Event
    covered = Event()
    covered.set()

    class Intermittent(Backend):
        def client_rect(self, target):
            if covered.is_set():
                raise CaptureError("WINDOW_OCCLUDED", "Arena covered")
            return super().client_rect(target)

    backend = Intermittent()
    service = LiveCapture(backend, lambda *_: PipelineInduce([]), interval_s=.01,
                          stall_ns=350_000_000, audit=True)
    service.start(TARGET, "s", 1, monotonic_ns())
    try:
        for _ in range(2):
            gap = await_update(service, "WINDOW_OCCLUDED")
            assert [kind for kind, _ in gap.gap_transitions] == ["START"]
            before = len(backend.calls)
            sleep(.40)
            assert service.poll().status == "WINDOW_OCCLUDED"
            assert len(backend.calls) == before
            covered.clear()
            changes = []
            deadline = monotonic() + 3
            while monotonic() < deadline:
                update = service.poll()
                changes.extend(update.gap_transitions)
                if update.status == "LIVE":
                    break
                sleep(.01)
            assert update.status == "LIVE"
            assert [kind for kind, _ in changes] == ["END"]
            assert len(backend.calls) > before
            covered.set()
    finally:
        service.stop()
        assert service.wait_stopped(1)
