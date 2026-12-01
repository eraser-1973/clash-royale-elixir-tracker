"""Offscreen desktop tests drive the audited command path."""

from contextlib import contextmanager
from pathlib import Path
from queue import SimpleQueue
from threading import Event
from time import monotonic, monotonic_ns, sleep

import pytest

from cr_elixir_tracker.application.live_vision import PlaySuggestion
from cr_elixir_tracker.capture.client import WindowTarget
from cr_elixir_tracker.vision.models import VisionOutput

qt = pytest.importorskip("PySide6.QtWidgets")

from cr_elixir_tracker.application.live_mvp import AuditRuntimeWorker, AuditedLiveSession, LiveUpdate
from cr_elixir_tracker.application.manual_match_controller import ManualMatchController
from cr_elixir_tracker.application.runtime_coordinator import RuntimeCoordinator
from cr_elixir_tracker.config import load_versioned_yaml
from cr_elixir_tracker.persistence.mvp1_worker import open_mvp_audit
from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.ui.manual_mvp_window import ManualMvpWindow


def _wait(app, condition):
    deadline = monotonic() + 4
    while not condition():
        if monotonic() > deadline:
            pytest.fail("Qt did not publish the expected audit state.")
        app.processEvents()
        sleep(.01)


def test_qt_manual_deduction_remains_unpublished_while_sqlite_ack_is_blocked(tmp_path):
    config = Path(__file__).resolve().parents[3] / "configs"
    cards = load_versioned_yaml(config / "cards.mvp.yaml").card_catalog
    rules = load_versioned_yaml(config / "rules.mvp.yaml").game_rules
    database = tmp_path / "tracker.sqlite3"
    waiting, allow = Event(), Event()

    @contextmanager
    def open_session():
        with open_mvp_audit(database, config) as audit:
            commit = audit.commit

            def delay(facts, **kwargs):
                if kwargs.get("command_id") is not None:
                    waiting.set()
                    if not allow.wait(4):
                        raise RuntimeError("test did not release the writer")
                return commit(facts, **kwargs)

            audit.commit = delay
            yield AuditedLiveSession(RuntimeCoordinator(audit), None)

    app = qt.QApplication.instance() or qt.QApplication([])
    worker = AuditRuntimeWorker(open_session)
    try:
        window = ManualMvpWindow(ManualMatchController(cards, rules), audit_worker=worker)
        _wait(app, window.start_button.isEnabled)
        window.start_button.click()
        _wait(app, window.card_buttons["bomber"].isEnabled)
        window.card_buttons["bomber"].click()
        _wait(app, waiting.is_set)
        assert window.plays_table.rowCount() == 0
        assert window.elixir_label.text() == "8.00 / 10"
        allow.set()
        _wait(app, lambda: window.plays_table.rowCount() == 1)
        assert window.plays_table.item(0, 0).text() == "Bomber"
        window.end_button.click()
        _wait(app, window.start_button.isEnabled)
        window.close()
    finally:
        allow.set()
        worker.close()
    with open_mvp_audit(database, config, readonly=True) as audit:
        [ended] = audit.recovery().sessions
        assert ended.clean_shutdown_verified
        assert ended.audit_complete


class ReviewCapture:
    target = WindowTarget(1, 2, "Synthetic review")

    def __init__(self):
        self.outputs = SimpleQueue()

    def windows(self):
        return (self.target,)

    def wait_stopped(self, _):
        return True

    def start(self, target, session, generation, start):
        self.session, self.generation, self.onset = session, generation, start

    def offer(self, candidate, original, suggested):
        now = monotonic_ns()
        raw = VisionOutput(candidate, candidate, self.session, self.generation, 0, "synthetic",
                           self.onset, self.onset, self.onset, self.onset, self.onset, now, 0,
                           "FINALIZED", original, .9, .9, .9, (), {})
        suggestions = (PlaySuggestion(candidate, (candidate,), suggested, .9, 0, "PROVISIONAL"),)
        self.outputs.put(LiveUpdate("LIVE", frame_count=1, evidence=(raw,), suggestions=suggestions))

    def poll(self):
        return self.outputs.get_nowait() if not self.outputs.empty() else LiveUpdate("LIVE", frame_count=1)

    def stop_and_drain(self):
        return LiveUpdate("STOPPED", frame_count=1)

    def stop(self):
        pass


def test_live_pending_items_render_and_confirm_or_reject_by_event_id(tmp_path, monkeypatch):
    config = Path(__file__).resolve().parents[3] / "configs"
    cards = load_versioned_yaml(config / "cards.mvp.yaml").card_catalog
    rules = load_versioned_yaml(config / "rules.mvp.yaml").game_rules
    database = tmp_path / "tracker.sqlite3"
    live = ReviewCapture()

    @contextmanager
    def open_session():
        with open_mvp_audit(database, config) as audit:
            yield AuditedLiveSession(RuntimeCoordinator(audit), live)

    app = qt.QApplication.instance() or qt.QApplication([])
    worker = AuditRuntimeWorker(open_session)
    try:
        window = ManualMvpWindow(ManualMatchController(cards, rules), live=live, audit_worker=worker)
        window.target_windows.setCurrentIndex(window.target_windows.findData(live.target))
        _wait(app, window.start_button.isEnabled)
        window.start_button.click()
        _wait(app, lambda: window._audit_snapshot.capture_status == "LIVE")
        live.offer("first", "goblins", None)
        _wait(app, window.manual_choice_button.isEnabled)
        assert "Unknown" in window.pending_choices.currentText()
        assert "candidate" in window.pending_choices.currentText().lower()
        assert "Unknown · 90%" not in window.pending_choices.currentText()
        assert not window.confirm_button.isEnabled()

        def pick_with_new_evidence(dialog):
            live.offer("second", "cannon", "cannon")
            _wait(app, lambda: window.plays_table.rowCount() == 1)
            assert window.plays_table.item(0, 0).text() == "Cannon"
            live.offer("third", None, None)
            _wait(app, lambda: window.pending_choices.count() == 2)
            dropdown = dialog.findChild(qt.QComboBox)
            dropdown.setCurrentIndex(dropdown.findData("bomber"))
            return qt.QDialog.DialogCode.Accepted

        monkeypatch.setattr(qt.QDialog, "exec", pick_with_new_evidence)
        window.manual_choice_button.click()
        _wait(app, lambda: window.plays_table.rowCount() == 2)
        assert {window.plays_table.item(i, 0).text() for i in range(2)} == {"Bomber", "Cannon"}
        _wait(app, window.reject_button.isEnabled)
        window.reject_button.click()
        _wait(app, lambda: window.pending_choices.currentData() is None)
        assert window.plays_table.rowCount() == 2
        window.close()
    finally:
        worker.close()
    with open_mvp_audit(database, config, readonly=True) as reader:
        [report] = reader.recovery().sessions
        assert report.clean_shutdown_verified and report.audit_complete


def test_close_drains_manual_command_queued_behind_running_tick(tmp_path):
    config = Path(__file__).resolve().parents[3] / "configs"
    cards = load_versioned_yaml(config / "cards.mvp.yaml").card_catalog
    rules = load_versioned_yaml(config / "rules.mvp.yaml").game_rules
    database = tmp_path / "tracker.sqlite3"
    waiting, allow = Event(), Event()

    class HeldTick(AuditedLiveSession):
        def tick(self):
            waiting.set()
            if not allow.wait(4):
                raise RuntimeError("test did not release the tick")
            return super().tick()

    @contextmanager
    def open_session():
        with open_mvp_audit(database, config) as audit:
            yield HeldTick(RuntimeCoordinator(audit), None)

    app = qt.QApplication.instance() or qt.QApplication([])
    worker = AuditRuntimeWorker(open_session)
    try:
        window = ManualMvpWindow(ManualMatchController(cards, rules), audit_worker=worker)
        window.show()
        _wait(app, window.start_button.isEnabled)
        window.start_button.click()
        _wait(app, window.card_buttons["bomber"].isEnabled)
        _wait(app, waiting.is_set)
        window.card_buttons["bomber"].click()
        window.close()
        allow.set()
        _wait(app, lambda: not window.isVisible())
    finally:
        allow.set()
        worker.close()
    with open_mvp_audit(database, config, readonly=True) as reader:
        [report] = reader.recovery().sessions
        assert report.clean_shutdown_verified
        events = reader.records(SessionId.parse(report.session_id), report.generation)
        assert any(row.record_type == "ManualEventAddedFact" for row in events)


def test_occlusion_shows_estimate_and_recognition_resumes_without_restart(tmp_path):
    config = Path(__file__).resolve().parents[3] / "configs"
    database = tmp_path / "retry.sqlite3"
    app = qt.QApplication.instance() or qt.QApplication([])
    live = ReviewCapture()
    with open_mvp_audit(database, config) as audit:
        runtime = RuntimeCoordinator(audit)
        session = AuditedLiveSession(runtime, live)
        start = monotonic_ns()
        snap = session.start_session(live.target, start)
        window = ManualMvpWindow(ManualMatchController(audit.cards, audit.rules), live=live)
        try:
            window._render(snap)
            assert window.elixir_label.text() == "8.00 / 10"
            live.outputs.put(LiveUpdate("WINDOW_OCCLUDED", "Game covered",
                                        gap_transitions=(("START", start),)))
            snap = session.tick()
            window._render(snap)
            assert snap.capture_status == "WINDOW_OCCLUDED"
            assert "—" not in window.elixir_label.text()
            assert "gap" in window.history_label.text().lower()
            live.outputs.put(LiveUpdate("LIVE", frame_count=1, gap_transitions=(("END", monotonic_ns()),)))
            assert session.tick().capture_status == "LIVE"
            live.offer("after-gap", "cannon", "cannon")
            snap = session.tick()
            assert [p.card_id for p in snap.recent_confirmed_plays] == ["cannon"]
            window._render(snap)
            assert "gap" in window.history_label.text().lower()
            session.end_session(snap.session_id, snap.generation)
        finally:
            window.close()
    with open_mvp_audit(database, config, readonly=True) as reader:
        report, = reader.recovery().sessions
        assert report.audit_integrity_valid
        assert "CAPTURE_GAP" in {issue.code for issue in report.issues}
