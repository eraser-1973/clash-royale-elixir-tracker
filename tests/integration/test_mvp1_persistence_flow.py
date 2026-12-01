"""Real persistence for the desktop configuration and recovery failure paths."""

from pathlib import Path
import sqlite3
from fractions import Fraction

import numpy as np
import pytest

import cr_elixir_tracker.application.runtime_coordinator as coordinator
from cr_elixir_tracker.application.cr_tracker_vision import CRTrackerPipeline, Unit
from cr_elixir_tracker.application.live_vision import PROFILES, LiveVision, audit_vision_config
from cr_elixir_tracker.capture.client import ClientFrame
from cr_elixir_tracker.application.runtime_coordinator import CommandContext, RuntimeCoordinator
from cr_elixir_tracker.persistence.mvp1_worker import default_database_path, open_mvp_audit

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs"


def test_windows_data_location_and_actual_vision_assets_freeze(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = default_database_path()
    assert path == tmp_path / "ClashRoyaleElixirTracker" / "data" / "tracker.sqlite3"
    with open_mvp_audit(path, CONFIG, template_dir=ROOT / "assets/templates/mvp_provisional",
                        vision_config=audit_vision_config()) as audit:
        runtime = RuntimeCoordinator(audit, clock=lambda: 100)
        started = runtime.start_session()
        ended = runtime.end_session(started.session_id, started.generation)
        assert audit.db.database_settings() == ("wal", 2, 2)
    with open_mvp_audit(path, CONFIG, readonly=True) as reader:
        resources = reader.db.load_frozen_config(ended.session_id, 1, "resource_manifest")
        vision = reader.db.load_frozen_config(ended.session_id, 1, "vision")
        assert vision["candidates"]["max_component_fraction"] == "0.25"
        assert len(resources["assets"]) == 24
        assert reader.recovery().issue_codes == frozenset()


def test_audit_freezes_selected_cr_tracker_deck_and_keeps_legacy_sessions(tmp_path):
    path = tmp_path / "tracker.sqlite3"
    with open_mvp_audit(path, CONFIG) as audit:
        runtime = RuntimeCoordinator(audit, clock=lambda: 100)
        original = runtime.start_session()
        token = CommandContext(original.session_id, 1, original.audit_revision, "old")
        runtime.add_manual_event(token, "cannon")
        runtime.end_session(original.session_id, 1)
    with open_mvp_audit(path, CONFIG, card_catalog_path=CONFIG / "cards.eight-card.yaml") as audit:
        now = [100]
        runtime = RuntimeCoordinator(audit, clock=lambda: now[0])
        session = runtime.start_session()
        enabled = {card.card_id for card in audit.cards.enabled_cards}
        assert enabled == {"giant", "minions", "baby_dragon", "knight", "musketeer",
                           "inferno_tower", "bomber", "mini_pekka"}
        assert session.estimated_elixir == 8
        left_clock = Unit("clock", 1, .9, (200, 240, 230, 270))
        right_clock = Unit("clock", 1, .9, (400, 240, 430, 270))
        knight = Unit("knight", 1, .92, (210, 230, 250, 270))
        tower = Unit("inferno-tower", 1, .9, (408, 178, 466, 252))
        hits = iter([(), (left_clock,), (left_clock, knight), (left_clock, knight),
                     (right_clock,), (right_clock, tower), (right_clock,), (right_clock, tower)])
        pipeline = CRTrackerPipeline(PROFILES[675, 1200], lambda _: next(hits, ()), enabled_cards=enabled)
        live = LiveVision(pipeline, str(session.session_id), 1, now[0])
        image = np.zeros((1200, 675, 3), np.uint8)
        for index in range(16):
            now[0] = 100 + index * 120_000_000
            evidence, suggestions = live.process_audit(ClientFrame(image, index, now[0]))
            runtime.handle_vision_output(evidence, suggestions)
        snapshot = runtime.refresh()
        assert [(p.card_id, p.cost, p.status) for p in snapshot.recent_confirmed_plays] == [
            ("inferno_tower", 5, "AUTO_ACCEPTED"), ("knight", 3, "AUTO_ACCEPTED"),
        ]
        expected = Fraction(now[0]-100, 2_800_000_000)
        assert snapshot.estimated_elixir == expected
        end = runtime.end_session(session.session_id, 1)
        frozen = audit.db.load_frozen_config(session.session_id, 1, "card_catalog")
        assert frozen["config_version"] == frozen["config_id"] == "manual-mvp-cr-tracker-cards-v1"
        assert audit.replay(original.session_id, 1, 4, 100).elixir.physical_display_elixir == 5
        replay = audit.replay(session.session_id, 1, end.audit_revision, now[0])
        assert replay.elixir.physical_display_elixir == expected


@pytest.fixture
def running(tmp_path):
    database = tmp_path / "tracker.sqlite3"
    with open_mvp_audit(database, CONFIG) as audit:
        runtime = RuntimeCoordinator(audit, clock=lambda: 100)
        started = runtime.start_session()
        token = CommandContext(started.session_id, 1, started.audit_revision, "play")
        yield database, runtime, audit, token


def test_projection_exception_after_commit_rebuilds_from_sqlite(running, monkeypatch):
    _, runtime, audit, token = running

    def fail_projection(*_, **__):
        raise RuntimeError("injected application projection failure")

    monkeypatch.setattr(coordinator, "project_timeline", fail_projection)
    snap = runtime.add_manual_event(token, "bomber")
    assert snap.audit_revision == 4 and snap.estimated_elixir == 6
    assert len(audit.records(token.session_id, 1)) == 4
    assert runtime.add_manual_event(token, "bomber") == snap


def test_ack_lost_after_commit_is_recoverable_without_publishing_success(running, monkeypatch):
    database, runtime, audit, token = running
    commit = audit.commit

    def lose_ack(facts, **kwargs):
        commit(facts, **kwargs)
        raise OSError("lost acknowledgement")

    monkeypatch.setattr(audit, "commit", lose_ack)
    with pytest.raises(RuntimeError, match="lost acknowledgement"):
        runtime.add_manual_event(token, "bomber")
    assert runtime.get_snapshot().audit_revision == 1
    assert runtime.get_snapshot().recent_confirmed_plays == ()
    with pytest.raises(ValueError, match="Recover"):
        runtime.add_manual_event(token, "bomber")
    with open_mvp_audit(database, CONFIG, readonly=True) as reader:
        [recovered] = reader.recovery().sessions
        assert recovered.command_outcome("play").status == "complete"
        assert not recovered.audit_complete
        result = reader.replay(token.session_id, 1, 4, 100)
        assert result.elixir.physical_display_elixir == 6
        assert len(result.timeline.view.effective_events) == 1


@pytest.mark.parametrize(("statement", "code"), [
    ("UPDATE audit_records SET checksum = '0000000000000000000000000000000000000000000000000000000000000000' WHERE runtime_sequence = 2", "AUDIT_CHECKSUM_MISMATCH"),
    ("DELETE FROM audit_records WHERE runtime_sequence = 2", "RUNTIME_SEQUENCE_GAP"),
    ("UPDATE config_snapshots SET canonical_json = '{}' WHERE content_hash = "
     "(SELECT json_extract(manifest_json, '$.config_hashes.card_catalog') FROM sessions)", "FROZEN_CONFIG_INVALID"),
])
def test_recovery_rejects_explicit_corruptions(running, statement, code):
    database, runtime, audit, token = running
    snap = runtime.add_manual_event(token, "bomber")
    runtime.end_session(snap.session_id, snap.generation)
    with sqlite3.connect(database) as external:
        external.execute(statement)
    with open_mvp_audit(database, CONFIG, readonly=True) as reader:
        result = reader.recovery()
        assert code in result.issue_codes
        assert not result.sessions[0].audit_integrity_valid


def test_capture_gap_marks_session_incomplete_with_clean_durability(running):
    _, runtime, audit, token = running
    runtime.capture_failed("CAPTURE_STALLED", "watchdog")
    ended = runtime.end_session(token.session_id, token.generation)
    [entry] = audit.recovery().sessions
    assert ended.capture_status == "FAILED"
    assert not entry.audit_complete
    assert entry.clean_shutdown_verified
    assert [item.record_type for item in audit.records(token.session_id, 1)] == [
        "SessionStartedFact", "WorkerFaultFact", "CaptureGapStartedFact", "SessionEndedFact",
    ]


def test_missing_live_templates_allow_an_audited_manual_session(tmp_path):
    path = tmp_path / "tracker.sqlite3"
    with open_mvp_audit(path, CONFIG, template_dir=tmp_path / "missing",
                        allow_manual_fallback=True) as audit:
        assert audit.live_provisioning_error
        runtime = RuntimeCoordinator(audit, clock=lambda: 100)
        start = runtime.start_session()
        add = CommandContext(start.session_id, start.generation, start.audit_revision, "manual")
        assert runtime.add_manual_event(add, "bomber").estimated_elixir == 6
