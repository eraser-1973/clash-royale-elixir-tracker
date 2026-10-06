"""Recovery inspects real persisted rows without changing them."""

from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from uuid import UUID

import yaml
import pytest

from cr_elixir_tracker.application.session_facts import (
    WorkerFaultFact, CommandIntentFact, CommandCompletedFact, SessionStartedFact,
    SessionEndedFact,
)
from cr_elixir_tracker.domain.clock_facts import ClockModelState
from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.persistence.assets import AssetStore
from cr_elixir_tracker.persistence.audit import (
    AuditRecord, FrozenConfigBundle, SessionEndManifest, SessionManifest,
    canonical_json_bytes, content_hash,
)
from cr_elixir_tracker.persistence.codec import build_default_codec
from cr_elixir_tracker.persistence.recovery import scan_store
from cr_elixir_tracker.persistence.sqlite_store import DurabilityProfile, SQLiteAuditStore


SESSION = SessionId.parse("00000000-0000-4000-8000-000000000001")
OTHER_SESSION = SessionId.parse("00000000-0000-4000-8000-000000000002")


def _record(sequence: int, *, session=SESSION, manifest=None) -> AuditRecord:
    manifest = _manifest() if manifest is None else manifest
    if sequence == 1:
        fact = SessionStartedFact(
            session, 1, 1, 10, 10, ClockModelState.initial(10), 0,
            content_hash({"schema_version": 1, "content_hashes": manifest.config_hashes,
                          "resource_manifest_hash": manifest.frozen_config_bundle.resource_manifest_hash}),
            manifest.config_hashes,
        )
    else:
        fact = WorkerFaultFact(session, 1, sequence, sequence * 10,
                               UUID(int=100 + sequence), "capture", "test", True, None)
    encoded = build_default_codec().encode(fact)
    return AuditRecord.create(encoded.record_type, session, 1, sequence,
                              sequence * 10, encoded.data, manifest.config_hashes)


def _manifest(assets=()):
    root = Path(__file__).resolve().parents[3]

    def body(name):
        with (root / name).open(encoding="utf-8") as stream:
            result = yaml.safe_load(stream)
        result.pop("content_hash", None)
        result.setdefault("config_version", "fixture-v1")
        return result

    profile = DurabilityProfile()
    resources = {"schema_version": 1, "config_version": "resources-v1", "assets": list(assets)}
    resource_hash = content_hash(resources)
    bodies = {
        "game_rules": body("configs/standard-1v1-friendly.example.yaml"),
        "card_catalog": body("configs/cards.example.yaml"),
        "time_sync": body("configs/time-sync.example.yaml"),
        "vision": {"schema_version": 1, "config_version": "vision-v1",
                   "resource_manifest_ref": "sha256:" + resource_hash},
        "confidence_policy": {"schema_version": 1, "config_version": "confidence-v1"},
        "target_metrics": {"schema_version": 1, "config_version": "targets-v1"},
        "durability_profile": {"schema_version": 1, "config_version": profile.name,
                               **{name: getattr(profile, name) for name in (
                                   "name", "journal_mode", "synchronous", "max_batch_records",
                                   "flush_interval_ms", "shutdown_flush_deadline_ms",
                                   "max_attempts", "busy_backoff_ms", "busy_timeout_ms",
                                   "database_schema_version")}},
    }
    hashes = {name: content_hash(value) for name, value in bodies.items()}
    return SessionManifest(SESSION, 1, FrozenConfigBundle(
        1, bodies, hashes, resources, resource_hash), profile)


def _end_fact(sequence, *, session=SESSION, **overrides):
    values = {
        "session_id": session, "generation": 1, "runtime_sequence": sequence,
        "occurred_monotonic_ns": sequence * 10,
        "audit_cutoff_runtime_sequence": sequence, "is_complete": True,
        "capture_gap_count": 0, "final_enqueued_runtime_sequence": sequence,
        "final_committed_runtime_sequence": sequence, "critical_backlog_count": 0,
        "config_refs": _manifest().config_hashes,
    }
    values.update(overrides)
    fact = SessionEndedFact(**values)
    encoded = build_default_codec().encode(fact)
    return AuditRecord.create(encoded.record_type, session, 1, sequence,
                              sequence * 10, encoded.data, values["config_refs"])


def _end(writer, sequence, *, session=SESSION, gaps=()):
    manifest = writer.load_session_manifest(session, 1)
    writer.append((_end_fact(sequence, session=session,
                             is_complete=not gaps, capture_gap_count=len(gaps),
                             config_refs=manifest.config_hashes),))
    return writer.end_session(SessionEndManifest(session, 1, sequence, not gaps, gaps,
                                                 bool(gaps)))


def test_recovery_reports_gap_and_unfinished_session_without_inventing_durability(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as writer:
        writer.append((_record(1), _record(3)))
    with SQLiteAuditStore.open_readonly(path) as reader:
        report = scan_store(reader, AssetStore(tmp_path / "assets"))

    session = report.sessions[0]
    assert {issue.code for issue in session.issues} >= {
        "RUNTIME_SEQUENCE_GAP", "SESSION_NOT_ENDED",
    }
    assert session.last_contiguous_durable_sequence == 1
    assert not session.audit_complete


def test_recovery_classifies_independent_row_damage_and_preserves_prefix(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append(tuple(_record(n) for n in range(1, 6)))
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE audit_records SET payload_json='{broken' WHERE runtime_sequence=2")
        connection.execute("UPDATE audit_records SET checksum=? WHERE runtime_sequence=3",
                           ("0" * 64,))
        connection.execute("UPDATE audit_records SET payload_schema_version=99 WHERE runtime_sequence=4")
        row = connection.execute("SELECT payload_json FROM audit_records WHERE runtime_sequence=5").fetchone()
        payload = json.loads(row[0])
        payload["fault_id"] = {"schema_version": 99}
        connection.execute("UPDATE audit_records SET payload_json=?, checksum=? WHERE runtime_sequence=5",
                           (canonical_json_bytes(payload).decode("utf-8"),
                            replace(_record(5), payload=payload)._computed_checksum()))
    with SQLiteAuditStore.open_readonly(path) as reader:
        report = scan_store(reader, AssetStore(tmp_path / "assets"))
    issues = {(i.runtime_sequence, i.code) for i in report.sessions[0].issues}
    assert (2, "MALFORMED_AUDIT_JSON") in issues
    assert (3, "AUDIT_CHECKSUM_MISMATCH") in issues
    assert (4, "UNSUPPORTED_PAYLOAD_SCHEMA") in issues
    assert (5, "INVALID_PAYLOAD") in issues
    assert report.sessions[0].last_contiguous_durable_sequence == 1
    assert not report.sessions[0].replay_eligible


def test_recovery_detects_frozen_config_hash_and_end_linkage_damage(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(manifest)
        writer.append((_record(1),))
        _end(writer, 2)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE config_snapshots SET canonical_json='{}' WHERE content_hash=?",
                           (manifest.config_hashes["game_rules"],))
        end = json.loads(connection.execute("SELECT end_json FROM session_ends").fetchone()[0])
        end["durability_profile_name"] = "forged"
        connection.execute("UPDATE session_ends SET end_json=?",
                           (canonical_json_bytes(end).decode("utf-8"),))
    with SQLiteAuditStore.open_readonly(path) as reader:
        issues = set(scan_store(reader, AssetStore(tmp_path / "assets")).issue_codes)
    assert "FROZEN_CONFIG_INVALID" in issues
    assert "SESSION_END_INVALID" in issues


def test_recovery_separates_optional_missing_asset_from_audit_integrity(tmp_path):
    assets = AssetStore(tmp_path / "assets")
    reference = assets.put(b"optional image", "image/png")
    path = tmp_path / "audit.db"
    manifest = _manifest(({"relative_path": reference.relative_path,
                           "sha256": reference.sha256,
                           "byte_length": reference.byte_length,
                           "media_type": reference.media_type,
                           "role": "diagnostic"},))
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(manifest)
        writer.append((_record(1, manifest=manifest),))
        _end(writer, 2)
    (assets.root / reference.relative_path).unlink()
    with SQLiteAuditStore.open_readonly(path) as reader:
        report = scan_store(reader, assets)
        assert reader._connection.total_changes == 0
    session = report.sessions[0]
    assert "ASSET_MISSING" in {issue.code for issue in session.issues}
    assert session.audit_integrity_valid
    assert session.audit_complete


def test_recovery_requires_clean_evidence_and_post_end_append_invalidates_it(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1),))
        _end(writer, 2)
        clean = scan_store(writer, AssetStore(tmp_path / "assets")).sessions[0]
        assert clean.audit_complete and clean.clean_shutdown_verified
        writer.append((_record(3),))
        post_end = scan_store(writer, AssetStore(tmp_path / "assets")).sessions[0]
        assert post_end.audit_integrity_valid
        assert not post_end.audit_complete
        assert "CLEAN_SHUTDOWN_UNVERIFIED" in {i.code for i in post_end.issues}
    with SQLiteAuditStore.open_readonly(path) as reader:
        reopened = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    assert not reopened.clean_shutdown_verified


def test_recovery_flags_capture_gap_and_incomplete_command_without_audit_corruption(tmp_path):
    path = tmp_path / "audit.db"
    command = CommandIntentFact(SESSION, 1, 2, 20, "cmd-1", UUID(int=99), (UUID(int=111),))
    encoded = build_default_codec().encode(command)
    marker = AuditRecord.create(encoded.record_type, SESSION, 1, 2, 20,
                                encoded.data, _manifest().config_hashes, "cmd-1",
                                correlation_id=UUID(int=99))
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1), marker))
        _end(writer, 3, gaps=("capture-lost",))
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    codes = {issue.code for issue in session.issues}
    assert "CAPTURE_GAP" in codes
    assert "COMMAND_INCOMPLETE" in codes
    assert session.audit_integrity_valid
    assert not session.audit_complete


def test_recovery_rejects_forged_clean_watermark_with_valid_end_schema(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1),))
        _end(writer, 2)
    with sqlite3.connect(path) as connection:
        end = json.loads(connection.execute("SELECT end_json FROM session_ends").fetchone()[0])
        end["final_committed_runtime_sequence"] = 0
        connection.execute("UPDATE session_ends SET end_json=?",
                           (canonical_json_bytes(end).decode("utf-8"),))
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    assert "END_WATERMARK_MISMATCH" in {i.code for i in session.issues}
    assert not session.clean_shutdown_verified
    assert not session.audit_complete


def test_recovery_validates_diagnostic_ref_through_asset_manifest_table(tmp_path):
    path = tmp_path / "audit.db"
    assets = AssetStore(tmp_path / "assets")
    reference = assets.put(b"diagnostic bytes", "image/png")
    fact = WorkerFaultFact(SESSION, 1, 2, 20, UUID(int=101), "capture", "test", True,
                           "sha256:" + reference.sha256)
    encoded = build_default_codec().encode(fact)
    record = AuditRecord.create(encoded.record_type, SESSION, 1, 2, 20, encoded.data,
                                _manifest().config_hashes)
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1), record))
        _end(writer, 3)
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO asset_manifests VALUES (?,?,?,?,?)",
                           (reference.sha256, 1, reference.relative_path,
                            reference.byte_length, reference.media_type))
    (assets.root / reference.relative_path).unlink()
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, assets).sessions[0]
        assert reader._connection.total_changes == 0
    assert "ASSET_MISSING" in {issue.code for issue in session.issues}
    assert session.audit_integrity_valid
    assert session.audit_complete


def test_recovery_rejects_nested_clock_schema_with_recomputed_checksum(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    fact = SessionStartedFact(SESSION, 1, 1, 10, 10, ClockModelState.initial(10),
                              0, "sha256:" + manifest.frozen_config_bundle.resource_manifest_hash,
                              {})
    encoded = build_default_codec().encode(fact)
    record = AuditRecord.create(encoded.record_type, SESSION, 1, 1, 10, encoded.data, {})
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(manifest)
        writer.append((record,))
    with sqlite3.connect(path) as connection:
        payload = json.loads(connection.execute("SELECT payload_json FROM audit_records").fetchone()[0])
        payload["initial_clock_state"]["schema_version"] = 99
        connection.execute("UPDATE audit_records SET payload_json=?, checksum=?",
                           (canonical_json_bytes(payload).decode("utf-8"),
                            replace(record, payload=payload)._computed_checksum()))
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    assert "INVALID_PAYLOAD" in {issue.code for issue in session.issues}
    assert session.last_contiguous_durable_sequence == 0


def test_recovery_rejects_derived_command_cache_that_disagrees_with_audit(tmp_path):
    path = tmp_path / "audit.db"
    correlation = UUID(int=99)
    intent = CommandIntentFact(SESSION, 1, 2, 20, "noop", correlation, ())
    completion = CommandCompletedFact(SESSION, 1, 3, 30, "noop", correlation,
                                      (), {"status": "no_change"})

    def command_record(fact):
        encoded = build_default_codec().encode(fact)
        return AuditRecord.create(encoded.record_type, SESSION, 1, fact.runtime_sequence,
                                  fact.occurred_monotonic_ns, encoded.data, _manifest().config_hashes,
                                  fact.command_id,
                                  correlation_id=correlation)

    records = (command_record(intent), command_record(completion))
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1), *records))
        writer.record_command_result(SESSION, 1, "noop", records[1].record_id)
    with sqlite3.connect(path) as connection:
        cached = json.loads(connection.execute("SELECT result_json FROM processed_commands").fetchone()[0])
        cached["result"] = {"status": "forged"}
        connection.execute("UPDATE processed_commands SET result_json=?",
                           (canonical_json_bytes(cached).decode("utf-8"),))
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    assert "COMMAND_INTEGRITY_INVALID" in {issue.code for issue in session.issues}
    assert not session.audit_integrity_valid


def test_recovery_checks_session_end_audit_cutoff_against_manifest(tmp_path):
    path = tmp_path / "audit.db"
    fact = SessionEndedFact(SESSION, 1, 1, 10, 2, True, 0, 1, 0, 0, {})
    encoded = build_default_codec().encode(fact)
    record = AuditRecord.create(encoded.record_type, SESSION, 1, 1, 10, encoded.data, {})
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((record,))
        writer.end_session(SessionEndManifest(SESSION, 1, 1, True, (), False))
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    assert "SESSION_END_AUDIT_MISMATCH" in {issue.code for issue in session.issues}
    assert not session.audit_complete


def test_recovery_keeps_verified_older_cutoff_eligible_after_later_gap(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1),))
        _end(writer, 2)
        writer.append((_record(4),))
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    assert "RUNTIME_SEQUENCE_GAP" in {issue.code for issue in session.issues}
    assert session.last_contiguous_durable_sequence == 2
    assert not session.audit_integrity_valid
    assert session.replay_eligible


def test_recovery_rejects_command_marker_without_matching_envelope_source(tmp_path):
    path = tmp_path / "audit.db"
    fact = CommandIntentFact(SESSION, 1, 1, 10, "cmd-1", UUID(int=99), ())
    encoded = build_default_codec().encode(fact)
    marker = AuditRecord.create(encoded.record_type, SESSION, 1, 1, 10,
                                encoded.data, {}, correlation_id=UUID(int=99))
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((marker,))
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    assert "PAYLOAD_ENVELOPE_MISMATCH" in {issue.code for issue in session.issues}
    assert session.last_contiguous_durable_sequence == 0


def test_recovery_requires_session_ended_fact_for_complete_and_eligible_report(tmp_path):
    with SQLiteAuditStore.open(tmp_path / "audit.db") as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1),))
        writer.end_session(SessionEndManifest(SESSION, 1, 1, True, (), False))
        session = scan_store(writer, AssetStore(tmp_path / "assets")).sessions[0]
    assert "SESSION_END_AUDIT_MISMATCH" in {issue.code for issue in session.issues}
    assert not session.audit_complete
    assert not session.replay_eligible


def test_recovery_rejects_duplicate_session_ended_facts(tmp_path):
    with SQLiteAuditStore.open(tmp_path / "audit.db") as writer:
        writer.begin_session(_manifest())
        writer.append((_end_fact(1, audit_cutoff_runtime_sequence=2), _end_fact(2)))
        writer.end_session(SessionEndManifest(SESSION, 1, 2, True, (), False))
        session = scan_store(writer, AssetStore(tmp_path / "assets")).sessions[0]
    assert "SESSION_END_AUDIT_MISMATCH" in {issue.code for issue in session.issues}
    assert not session.audit_complete


@pytest.mark.parametrize("override", [
    {"audit_cutoff_runtime_sequence": 3},
    {"is_complete": False},
    {"capture_gap_count": 1},
    {"final_enqueued_runtime_sequence": 3},
    {"final_committed_runtime_sequence": 1},
    {"critical_backlog_count": 1},
    {"config_refs": {"forged": "sha256:" + "0" * 64}},
])
def test_recovery_compares_each_session_ended_fact_field_with_manifest(tmp_path, override):
    with SQLiteAuditStore.open(tmp_path / "audit.db") as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1), _end_fact(2, **override)))
        writer.end_session(SessionEndManifest(SESSION, 1, 2, True, (), False))
        session = scan_store(writer, AssetStore(tmp_path / "assets")).sessions[0]
    assert "SESSION_END_AUDIT_MISMATCH" in {issue.code for issue in session.issues}
    assert not session.replay_eligible


@pytest.mark.parametrize("table,column,body,expected", [
    ("sessions", "manifest_json", "[]", "FROZEN_CONFIG_INVALID"),
    ("session_ends", "end_json", "null", "SESSION_END_INVALID"),
])
def test_recovery_classifies_nonobject_metadata_and_continues_other_session(
        tmp_path, table, column, body, expected):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1),))
        _end(writer, 2)
        writer.begin_session(replace(_manifest(), session_id=OTHER_SESSION))
        writer.append((_record(1, session=OTHER_SESSION),))
        _end(writer, 2, session=OTHER_SESSION)
    with sqlite3.connect(path) as connection:
        connection.execute(f"UPDATE {table} SET {column}=? WHERE session_id=?",
                           (body, str(SESSION)))
    with SQLiteAuditStore.open_readonly(path) as reader:
        report = scan_store(reader, AssetStore(tmp_path / "assets"))
    by_id = {session.session_id: session for session in report.sessions}
    assert expected in {issue.code for issue in by_id[str(SESSION)].issues}
    assert by_id[str(OTHER_SESSION)].audit_complete


def test_recovery_rejects_unclean_end_committed_beyond_actual_durable_prefix(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1), _end_fact(2, is_complete=False,
                                            final_enqueued_runtime_sequence=4,
                                            final_committed_runtime_sequence=4)))
        writer.end_session(SessionEndManifest(SESSION, 1, 2, False, (), True))
    with sqlite3.connect(path) as connection:
        document = json.loads(connection.execute("SELECT end_json FROM session_ends").fetchone()[0])
        document["final_enqueued_runtime_sequence"] = 4
        document["final_committed_runtime_sequence"] = 4
        document["clean_shutdown_verified"] = False
        connection.execute("UPDATE session_ends SET end_json=?",
                           (canonical_json_bytes(document).decode("utf-8"),))
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    assert "END_WATERMARK_MISMATCH" in {issue.code for issue in session.issues}
    assert not session.replay_eligible


def test_recovery_classifies_wrong_shaped_nested_config_hashes(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as writer:
        writer.begin_session(_manifest())
        writer.append((_record(1),))
        _end(writer, 2)
    with sqlite3.connect(path) as connection:
        document = json.loads(connection.execute("SELECT manifest_json FROM sessions").fetchone()[0])
        document["config_hashes"] = []
        connection.execute("UPDATE sessions SET manifest_json=?",
                           (canonical_json_bytes(document).decode("utf-8"),))
    with SQLiteAuditStore.open_readonly(path) as reader:
        session = scan_store(reader, AssetStore(tmp_path / "assets")).sessions[0]
    assert "FROZEN_CONFIG_INVALID" in {issue.code for issue in session.issues}
