"""Audit replay exercises the persisted SQLite boundary, not in-memory facts."""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import json
import sqlite3
from uuid import UUID

import pytest
import yaml

from cr_elixir_tracker.application.session_facts import SessionStartedFact
from cr_elixir_tracker.config.validation import validate_card_catalog, validate_game_rules
from cr_elixir_tracker.domain.clock_facts import (
    ClockModelState, TimeSyncDecisionFact, TimeSyncDisposition,
)
from cr_elixir_tracker.domain.ids import (
    ClockDecisionId, ClockObservationId, DecisionId, DetectionId, EventId, SessionId,
)
from cr_elixir_tracker.domain.timeline_facts import RawDetectionFact, DetectionDecisionFact
from cr_elixir_tracker.persistence.audit import (
    AuditRecord, FrozenConfigBundle, SessionManifest, canonical_json_bytes, content_hash,
)
from cr_elixir_tracker.persistence.codec import build_default_codec
from cr_elixir_tracker.persistence.sqlite_store import DurabilityProfile, SQLiteAuditStore
from cr_elixir_tracker.replay.audit_replay import AuditReplay, ReplayRunSpec, ReplayIntegrityError
import cr_elixir_tracker.replay.audit_replay as replay_module
from cr_elixir_tracker.application.session_facts import ReplayCheckpointFact


SESSION = SessionId.parse("00000000-0000-4000-8000-000000000001")
START = 1_000_000_000


def _body(name):
    root = Path(__file__).resolve().parents[3]
    with (root / "configs" / name).open(encoding="utf-8") as stream:
        body = yaml.safe_load(stream)
    body.pop("content_hash", None)
    body.setdefault("config_version", "fixture-v1")
    return body


def _manifest():
    profile = DurabilityProfile()
    resources = {"schema_version": 1, "config_version": "resources-v1", "assets": []}
    resource_hash = content_hash(resources)
    bodies = {
        "game_rules": _body("standard-1v1-friendly.example.yaml"),
        "card_catalog": _body("cards.example.yaml"),
        "time_sync": _body("time-sync.example.yaml"),
        "vision": {"schema_version": 1, "config_version": "vision-v1",
                   "resource_manifest_ref": "sha256:" + resource_hash},
        "confidence_policy": {"schema_version": 1, "config_version": "confidence-v1"},
        "target_metrics": {"schema_version": 1, "config_version": "targets-v1"},
        "durability_profile": {"schema_version": 1, "config_version": profile.name,
                               "name": profile.name, "journal_mode": profile.journal_mode,
                               "synchronous": profile.synchronous,
                               "max_batch_records": profile.max_batch_records,
                               "flush_interval_ms": profile.flush_interval_ms,
                               "shutdown_flush_deadline_ms": profile.shutdown_flush_deadline_ms,
                               "max_attempts": profile.max_attempts,
                               "busy_backoff_ms": profile.busy_backoff_ms,
                               "busy_timeout_ms": profile.busy_timeout_ms,
                               "database_schema_version": profile.database_schema_version},
    }
    hashes = {key: content_hash(body) for key, body in bodies.items()}
    return SessionManifest(SESSION, 1, FrozenConfigBundle(
        1, bodies, hashes, resources, resource_hash), profile)


def _row(fact, manifest, sequence, *, occurred=START):
    encoded = build_default_codec().encode(fact)
    return AuditRecord.create(
        encoded.record_type, SESSION, 1, sequence, occurred, encoded.data,
        manifest.config_hashes, recorded_at_monotonic_ns=occurred + 1,
        recorded_at_utc="2026-09-17T12:00:00Z",
    )


def _facts(manifest):
    initial = ClockModelState.initial(START)
    changed = initial.append_continuous_segment(2_000_000_000, 2, 1)
    start = SessionStartedFact(SESSION, 1, 1, START, START, initial, 0,
                               content_hash({"schema_version": 1,
                                             "content_hashes": manifest.config_hashes,
                                             "resource_manifest_hash": manifest.frozen_config_bundle.resource_manifest_hash}),
                               manifest.config_hashes)
    raw = RawDetectionFact(SESSION, 1, 2, DetectionId(UUID(int=2)),
                           3_000_000_000, 3_000_000_000, "card_01",
                           Fraction(1), Fraction(1), Fraction(1), "vision-v1", 0)
    decision = DetectionDecisionFact(SESSION, 1, 3, DecisionId(UUID(int=3)),
                                     raw.detection_id, EventId(UUID(int=4)),
                                     3_000_000_000, "AUTO_ACCEPTED", Fraction(1),
                                     Fraction(1), Fraction(1), "confidence-v1",
                                     Fraction(9, 10), Fraction(1, 2))
    sync = TimeSyncDecisionFact(ClockDecisionId(UUID(int=5)),
                                ClockObservationId(UUID(int=6)), TimeSyncDisposition.ACCEPT,
                                "fixture", 0, 0, 0, 0, 1, changed)
    return start, raw, decision, sync


@pytest.fixture
def populated_store(tmp_path):
    manifest = _manifest()
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)
        facts = _facts(manifest)
        store.append(tuple(_row(fact, manifest, sequence) for sequence, fact in enumerate(facts, 1)))
    return path, manifest


def _replay(path, cutoff=4, *, cards=None, rules=None):
    with SQLiteAuditStore.open_readonly(path) as store:
        return AuditReplay(store, cards, rules).rebuild(
            ReplayRunSpec(SESSION, 1, cutoff, 4_000_000_000))


def test_replay_restores_historical_clock_and_causal_timeline_revision(populated_store):
    path, _ = populated_store
    earlier = _replay(path, 3)
    latest = _replay(path)
    assert earlier.clock_revision == 0
    assert earlier.query_match_time_ns == 3_000_000_000
    assert earlier.timeline.view.revision == 1
    assert latest.clock_revision == 1
    assert latest.query_match_time_ns == 5_000_000_000
    assert latest.timeline.view.revision == 2
    assert latest.timeline.view.effective_events[0].effective_match_time_ns == 3_000_000_000
    assert latest.audit_cutoff_runtime_sequence == 4
    assert len(latest.decoded_records) == 4
    assert latest.elixir.raw_estimated_elixir == Fraction(5) - 3 + Fraction(5, 2_800_000_000) * 1_000_000_000


def test_post_cutoff_records_cannot_change_earlier_replay(populated_store):
    path, manifest = populated_store
    before = _replay(path, 3)
    with SQLiteAuditStore.open(path) as store:
        store.append((_row(ReplayCheckpointFact(SESSION, 1, 5, START, 4,
                                                "0" * 64, "0" * 64, 2), manifest, 5),))
    assert _replay(path, 3) == before
    with pytest.raises(ReplayIntegrityError, match="TIMELINE_HASH_MISMATCH"):
        _replay(path, 5)


def test_tampered_checksum_fails_closed(populated_store):
    path, _ = populated_store
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE audit_records SET checksum=? WHERE runtime_sequence=3",
                           ("0" * 64,))
    with pytest.raises(ReplayIntegrityError, match="CHECKSUM_MISMATCH"):
        _replay(path)


def test_unknown_schema_fails_closed(populated_store):
    path, manifest = populated_store
    future = AuditRecord.create("FutureFact", SESSION, 1, 5, START,
                                {"value": 1}, manifest.config_hashes,
                                payload_schema_version=99)
    with SQLiteAuditStore.open(path) as store:
        store.append((future,))
    with pytest.raises(ReplayIntegrityError, match="UNSUPPORTED_SCHEMA"):
        _replay(path, 5)


def test_frozen_config_is_authoritative(populated_store):
    path, manifest = populated_store
    rules = validate_game_rules(json.loads(canonical_json_bytes(
        manifest.frozen_config_bundle.canonical_bodies["game_rules"])))
    cards = validate_card_catalog(json.loads(canonical_json_bytes(
        manifest.frozen_config_bundle.canonical_bodies["card_catalog"])))
    assert _replay(path, rules=rules, cards=cards).clock_revision == 1
    with pytest.raises(ReplayIntegrityError, match="CONFIG_MISMATCH"):
        _replay(path, rules=replace(rules, initial_elixir=4))


def test_missing_committed_sequence_fails_closed(populated_store):
    path, _ = populated_store
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM audit_records WHERE runtime_sequence=2")
    with pytest.raises(ReplayIntegrityError, match="SEQUENCE_GAP"):
        _replay(path)


def test_checkpoint_compares_saved_hashes_for_preceding_prefix(populated_store):
    path, manifest = populated_store
    prefix = _replay(path)
    checkpoint = ReplayCheckpointFact(
        SESSION, 1, 5, START, 4, prefix.timeline_hash, prefix.clock_hash,
        prefix.timeline.view.revision)
    with SQLiteAuditStore.open(path) as store:
        store.append((_row(checkpoint, manifest, 5),))
    full = _replay(path, 5)
    assert full.timeline_hash == prefix.timeline_hash
    assert full.clock_hash == prefix.clock_hash
    assert full.timeline.view.revision == 2
    assert full.diagnostics == ()


def test_checkpoint_clock_hash_mismatch_is_fatal(populated_store):
    path, manifest = populated_store
    prefix = _replay(path)
    checkpoint = ReplayCheckpointFact(
        SESSION, 1, 5, START, 4, prefix.timeline_hash, "0" * 64,
        prefix.timeline.view.revision)
    with SQLiteAuditStore.open(path) as store:
        store.append((_row(checkpoint, manifest, 5),))
    with pytest.raises(ReplayIntegrityError, match="CLOCK_HASH_MISMATCH") as raised:
        _replay(path, 5)
    assert raised.value.diagnostics[0].fatal


def test_modified_frozen_body_fails_before_replay(populated_store):
    path, _ = populated_store
    with sqlite3.connect(path) as connection:
        row = connection.execute("SELECT content_hash,canonical_json FROM config_snapshots ")
        digest, raw = next((digest, raw) for digest, raw in row
                           if '"rule_config_ref"' in raw)
        connection.execute("UPDATE config_snapshots SET canonical_json=? WHERE content_hash=?",
                           (raw.replace('"initial_elixir":5', '"initial_elixir":4'), digest))
    with pytest.raises(ReplayIntegrityError, match="CONFIG_MISMATCH"):
        _replay(path)


def test_clock_state_change_requires_next_revision(tmp_path):
    manifest = _manifest()
    path = tmp_path / "audit.db"
    facts = _facts(manifest)
    unchanged_revision = replace(facts[3], resulting_clock_revision=0)
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)
        store.append(tuple(_row(fact, manifest, sequence)
                           for sequence, fact in enumerate((*facts[:3], unchanged_revision), 1)))
    with pytest.raises(ReplayIntegrityError, match="CLOCK_REVISION_MISMATCH"):
        _replay(path)


def test_large_timeline_prefix_uses_bounded_projection_calls(populated_store, monkeypatch):
    path, manifest = populated_store
    raw_template = _facts(manifest)[1]
    with SQLiteAuditStore.open(path) as store:
        store.append(tuple(
            _row(replace(raw_template, runtime_sequence=sequence,
                         detection_id=DetectionId(UUID(int=sequence))), manifest, sequence)
            for sequence in range(5, 105)
        ))
    actual_project = replay_module.project_timeline
    calls = []

    def counted_project(*args, **kwargs):
        calls.append(kwargs["cutoff_runtime_sequence"] if "cutoff_runtime_sequence" in kwargs
                     else args[1])
        return actual_project(*args, **kwargs)

    monkeypatch.setattr(replay_module, "project_timeline", counted_project)
    result = _replay(path, 104)
    assert len(result.decoded_records) == 104
    assert result.timeline.view.revision == 2
    assert calls == [3, 104]


def test_two_clock_changes_preserve_intervening_event_revision(populated_store):
    path, manifest = populated_store
    _, raw_template, decision_template, first_sync = _facts(manifest)
    later_raw = replace(raw_template, runtime_sequence=5,
                        detection_id=DetectionId(UUID(int=50)),
                        estimated_play_monotonic_ns=5_000_000_000,
                        emitted_monotonic_ns=5_000_000_000, clock_revision=1)
    later_decision = replace(decision_template, runtime_sequence=6,
                             decision_id=DecisionId(UUID(int=60)),
                             detection_id=later_raw.detection_id,
                             event_id=EventId(UUID(int=61)),
                             decided_at_monotonic_ns=5_000_000_000)
    second_clock = first_sync.resulting_clock_state.append_continuous_segment(
        4_000_000_000, 3, 1)
    second_sync = replace(first_sync, decision_id=ClockDecisionId(UUID(int=70)),
                          observation_id=ClockObservationId(UUID(int=71)),
                          previous_clock_revision=1, resulting_clock_revision=2,
                          resulting_clock_state=second_clock)
    with SQLiteAuditStore.open(path) as store:
        store.append(tuple(_row(fact, manifest, sequence)
                           for sequence, fact in enumerate(
                               (later_raw, later_decision, second_sync), 5)))
    with SQLiteAuditStore.open_readonly(path) as store:
        result = AuditReplay(store).rebuild(ReplayRunSpec(SESSION, 1, 7, 6_000_000_000))
    assert result.clock_revision == 2
    assert result.timeline.view.revision == 4
    assert [event.effective_match_time_ns for event in result.timeline.view.effective_events] == [
        3_000_000_000, 8_000_000_000,
    ]
