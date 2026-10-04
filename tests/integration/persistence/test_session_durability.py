"""Session freeze and end evidence against a real SQLite database."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import UUID

import pytest
import yaml

from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.application.session_facts import CommandIntentFact, CommandCompletedFact
from cr_elixir_tracker.persistence.audit import (
    AuditRecord, FrozenConfigBundle, SessionManifest, SessionEndManifest,
    canonical_json_bytes, content_hash,
)
from cr_elixir_tracker.persistence.sqlite_store import (
    DurabilityProfile, IncompleteCommandError, SQLiteAuditStore,
)
from cr_elixir_tracker.persistence.codec import build_default_codec


SESSION = SessionId.parse("00000000-0000-4000-8000-000000000001")


def _body(path):
    with path.open(encoding="utf-8") as stream:
        body = yaml.safe_load(stream)
    body.pop("content_hash", None)
    body.setdefault("config_version", "fixture-v1")
    return body


def _manifest(profile=DurabilityProfile()):
    root = Path(__file__).resolve().parents[3]
    resources = {"schema_version": 1, "config_version": "resources-v1", "assets": []}
    resource_hash = sha256(canonical_json_bytes(resources)).hexdigest()
    bodies = {
        "game_rules": _body(root / "configs/standard-1v1-friendly.example.yaml"),
        "card_catalog": _body(root / "configs/cards.example.yaml"),
        "time_sync": _body(root / "configs/time-sync.example.yaml"),
        "vision": {"schema_version": 1, "config_version": "vision-v1",
                   "resource_manifest_ref": "sha256:" + resource_hash},
        "confidence_policy": {"schema_version": 1, "config_version": "confidence-v1",
                              "auto_accept_numerator": 9, "denominator": 10},
        "target_metrics": {"schema_version": 1, "config_version": "targets-v1",
                           "metric_set": "fixture"},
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
    hashes = {key: sha256(canonical_json_bytes(body)).hexdigest() for key, body in bodies.items()}
    return SessionManifest(SESSION, 1, FrozenConfigBundle(
        1, bodies, hashes, resources,
        resource_hash,
    ), profile)


def _record(sequence, *, command=None):
    return AuditRecord.create("TestFact", SESSION, 1, sequence, sequence * 10,
                              {"value": sequence}, {}, source_command_id=command,
                              correlation_id=UUID(int=99) if command else None)


def test_session_freezes_actual_config_and_profile_across_reopen(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)
        assert store.load_session_manifest(SESSION, 1) == manifest
        assert store.load_frozen_config(SESSION, 1, "game_rules")["initial_elixir"] == 5
        assert store.load_frozen_config(SESSION, 1, "card_catalog")["cards"][0]["card_id"] == "card_01"
    with SQLiteAuditStore.open_readonly(path) as reader:
        assert reader.load_session_manifest(SESSION, 1) == manifest
        assert reader.load_frozen_config(SESSION, 1, "time_sync")["config_version"] == "sync-policy-v1"


def test_freeze_rejects_wrong_hash_and_rolls_back_every_snapshot(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    with SQLiteAuditStore.open(path) as store:
        with pytest.raises(ValueError, match="hash"):
            store.begin_session(replace(manifest, frozen_config_bundle=replace(
                manifest.frozen_config_bundle,
                content_hashes={**manifest.config_hashes, "time_sync": "0" * 64})))
        assert store.list_session_keys() == ()
        assert store._connection.execute("SELECT count(*) FROM config_snapshots").fetchone()[0] == 0


def test_snapshot_insert_failure_rolls_back_prior_snapshots_and_session(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        with sqlite3.connect(path) as connection:
            connection.execute("""CREATE TRIGGER fail_snapshot BEFORE INSERT ON config_snapshots
                WHEN NEW.canonical_json LIKE '%sync-policy-v1%'
                BEGIN SELECT RAISE(ABORT, 'freeze interrupted'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="freeze interrupted"):
            store.begin_session(_manifest())
        assert store._connection.execute("SELECT count(*) FROM config_snapshots").fetchone()[0] == 0
        assert store.list_session_keys() == ()


def test_boolean_schema_version_cannot_masquerade_as_one():
    with pytest.raises(ValueError, match="schema"):
        DurabilityProfile(schema_version=True)
    manifest = _manifest()
    with pytest.raises(ValueError, match="schema"):
        replace(manifest.frozen_config_bundle, schema_version=True)


def test_target_metrics_body_is_required_in_frozen_bundle():
    manifest = _manifest()
    assert "target_metrics" in manifest.frozen_config_bundle.canonical_bodies
    bodies = {key: value for key, value in manifest.frozen_config_bundle.canonical_bodies.items()
              if key != "target_metrics"}
    hashes = {key: value for key, value in manifest.config_hashes.items()
              if key != "target_metrics"}
    with pytest.raises(ValueError, match="frozen config kinds"):
        FrozenConfigBundle(1, bodies, hashes, manifest.frozen_config_bundle.resource_manifest,
                           manifest.frozen_config_bundle.resource_manifest_hash)


def test_frozen_resource_manifest_rejects_absolute_asset_location():
    manifest = _manifest()
    resources = {"schema_version": 1, "config_version": "resources-v1",
                 "assets": [{"asset_uri": "C:\\build-machine\\template.png"}]}
    resource_hash = sha256(canonical_json_bytes(resources)).hexdigest()
    bodies = {key: dict(value) for key, value in manifest.frozen_config_bundle.canonical_bodies.items()}
    bodies["vision"]["resource_manifest_ref"] = "sha256:" + resource_hash
    hashes = {key: sha256(canonical_json_bytes(body)).hexdigest() for key, body in bodies.items()}
    with pytest.raises(ValueError, match="absolute"):
        FrozenConfigBundle(1, bodies, hashes, resources, resource_hash)


def test_duplicate_session_is_immutable_and_config_tamper_is_detected(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)
        store.begin_session(manifest)
        bodies = {key: dict(value) for key, value in manifest.frozen_config_bundle.canonical_bodies.items()}
        bodies["confidence_policy"]["auto_accept_numerator"] = 8
        hashes = {key: sha256(canonical_json_bytes(body)).hexdigest() for key, body in bodies.items()}
        altered = replace(manifest, frozen_config_bundle=FrozenConfigBundle(
            1, bodies, hashes, manifest.frozen_config_bundle.resource_manifest,
            manifest.frozen_config_bundle.resource_manifest_hash))
        with pytest.raises(sqlite3.IntegrityError):
            store.begin_session(altered)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE config_snapshots SET canonical_json='{}' WHERE content_hash=?",
                           (manifest.frozen_config_bundle.content_hashes["game_rules"],))
    with SQLiteAuditStore.open_readonly(path) as reader:
        with pytest.raises((ValueError, sqlite3.IntegrityError), match="hash"):
            reader.load_session_manifest(SESSION, 1)


def test_inner_manifest_schema_is_checked_even_when_table_version_is_valid(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
    with sqlite3.connect(path) as connection:
        document = json.loads(
            connection.execute("SELECT manifest_json FROM sessions").fetchone()[0])
        document["schema_version"] = 99
        connection.execute("UPDATE sessions SET manifest_json=?",
                           (canonical_json_bytes(document).decode("utf-8"),))
    with SQLiteAuditStore.open_readonly(path) as reader:
        with pytest.raises(ValueError, match="manifest schema"):
            reader.load_session_manifest(SESSION, 1)


def test_end_cutoff_and_shutdown_evidence_are_separate_and_post_end_append_is_allowed(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
        store.append((_record(1),))
        ended = store.end_session(SessionEndManifest(SESSION, 1, 1, True, (), False))
        assert ended.clean_shutdown_verified
        assert ended.final_enqueued_runtime_sequence == 1
        assert ended.final_committed_runtime_sequence == 1
        store.append((_record(2),))
        assert store.load_session_end(SESSION, 1).audit_cutoff_runtime_sequence == 1
        assert [r.runtime_sequence for r in store.read_session(SESSION, 1, 1)] == [1]
        assert not store.session_shutdown_verified(SESSION, 1)
    with SQLiteAuditStore.open_readonly(path) as reader:
        assert reader.load_session_end(SESSION, 1).audit_cutoff_runtime_sequence == 1
        assert not reader.session_shutdown_verified(SESSION, 1)


def test_end_freezes_profile_name_and_bundle_refs_and_rejects_tamper(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)
        store.append((_record(1),))
        ended = store.end_session(SessionEndManifest(SESSION, 1, 1, True, (), False))
        expected_bundle_ref = content_hash({
            "schema_version": 1, "content_hashes": manifest.config_hashes,
            "resource_manifest_hash": manifest.frozen_config_bundle.resource_manifest_hash,
        })
        assert ended.durability_profile_name == manifest.durability_profile.name
        assert ended.config_hashes == manifest.config_hashes
        assert ended.frozen_config_bundle_ref == expected_bundle_ref
        assert store.load_session_end(SESSION, 1) == ended
    with sqlite3.connect(path) as connection:
        row = connection.execute("SELECT end_json FROM session_ends").fetchone()[0]
        document = json.loads(row)
        document["durability_profile_name"] = "forged-profile"
        connection.execute("UPDATE session_ends SET end_json=?",
                           (canonical_json_bytes(document).decode("utf-8"),))
    with SQLiteAuditStore.open_readonly(path) as reader:
        with pytest.raises(sqlite3.IntegrityError, match="End.*profile|End.*config"):
            reader.load_session_end(SESSION, 1)


def test_inner_end_schema_is_checked_even_when_table_version_is_valid(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
        store.append((_record(1),))
        store.end_session(SessionEndManifest(SESSION, 1, 1, True, (), False))
    with sqlite3.connect(path) as connection:
        document = json.loads(
            connection.execute("SELECT end_json FROM session_ends").fetchone()[0])
        document["schema_version"] = 99
        connection.execute("UPDATE session_ends SET end_json=?",
                           (canonical_json_bytes(document).decode("utf-8"),))
    with SQLiteAuditStore.open_readonly(path) as reader:
        with pytest.raises(ValueError, match="session end schema"):
            reader.load_session_end(SESSION, 1)


@pytest.mark.parametrize("table,column,value,loader", [
    ("sessions", "manifest_json", "[]", "manifest"),
    ("session_ends", "end_json", "null", "end"),
])
def test_nonobject_session_metadata_is_rejected_as_invalid_schema(
        tmp_path, table, column, value, loader):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
        store.append((_record(1),))
        store.end_session(SessionEndManifest(SESSION, 1, 1, True, (), False))
    with sqlite3.connect(path) as connection:
        connection.execute(f"UPDATE {table} SET {column}=?", (value,))
    with SQLiteAuditStore.open_readonly(path) as reader:
        with pytest.raises(ValueError, match="schema"):
            if loader == "manifest":
                reader.load_session_manifest(SESSION, 1)
            else:
                reader.load_session_end(SESSION, 1)


def test_post_end_failed_submission_invalidates_shutdown_evidence_after_reopen(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
        store.append((_record(1),))
        assert store.end_session(SessionEndManifest(SESSION, 1, 1, True, (), False)).clean_shutdown_verified
        with pytest.raises(sqlite3.IntegrityError):
            store.append((_record(2), _record(1)))
        assert not store.session_shutdown_verified(SESSION, 1)
    with SQLiteAuditStore.open_readonly(path) as reader:
        assert not reader.session_shutdown_verified(SESSION, 1)


def test_exact_end_retry_after_reopen_returns_original_immutable_evidence(tmp_path):
    path = tmp_path / "audit.db"
    request = SessionEndManifest(SESSION, 1, 1, True, (), False)
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
        store.append((_record(1),))
        original = store.end_session(request)
    with SQLiteAuditStore.open(path) as store:
        assert store.end_session(request) == original


def test_capture_gap_and_failed_submission_prevent_clean_end(tmp_path):
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        store.begin_session(_manifest())
        store.append((_record(1),))
        with pytest.raises(sqlite3.IntegrityError):
            store.append((_record(2), _record(1)))
        ended = store.end_session(SessionEndManifest(SESSION, 1, 1, True,
                                                     ("startup",), False))
        assert ended.incomplete_live_observation
        assert not ended.clean_shutdown_verified
        assert ended.critical_backlog_count == 2
        assert ended.final_enqueued_runtime_sequence == 2
        assert ended.final_committed_runtime_sequence == 1


def _command_audit(fact, record_id):
    encoded = build_default_codec().encode(fact)
    return AuditRecord.create(encoded.record_type, SESSION, fact.generation,
                              fact.runtime_sequence, fact.occurred_monotonic_ns,
                              encoded.data, {}, fact.command_id,
                              correlation_id=fact.correlation_id, record_id=record_id)


def test_command_completion_cache_is_scoped_repeatable_and_backed_by_audit(tmp_path):
    path = tmp_path / "audit.db"
    generated_id = UUID(int=101)
    correlation = UUID(int=99)
    intent = CommandIntentFact(SESSION, 1, 1, 10, "cmd-1", correlation, (generated_id,))
    completed = CommandCompletedFact(SESSION, 1, 3, 30, "cmd-1", correlation,
                                     (generated_id,), {"status": "accepted", "revision": 4})
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
        store.append((_command_audit(intent, UUID(int=100)),
                      AuditRecord.create("TestFact", SESSION, 1, 2, 20, {"value": 2}, {},
                                         "cmd-1", correlation_id=correlation,
                                         record_id=generated_id),
                      _command_audit(completed, UUID(int=102))))
        assert store.record_command_result(SESSION, 1, "cmd-1", UUID(int=102)) == {"status": "accepted", "revision": 4}
        assert store.record_command_result(SESSION, 1, "cmd-1", UUID(int=102)) == {"status": "accepted", "revision": 4}
        assert store.get_command_result(SESSION, 1, "cmd-1") == {"status": "accepted", "revision": 4}
        assert store.get_command_result(SESSION, 2, "cmd-1") is None
        with pytest.raises(sqlite3.IntegrityError):
            store.record_command_result(SESSION, 1, "cmd-1", UUID(int=100))
    with SQLiteAuditStore.open_readonly(path) as reader:
        assert reader.get_command_result(SESSION, 1, "cmd-1") == {"status": "accepted", "revision": 4}


def test_command_lookup_uses_audit_when_completion_cache_was_not_written(tmp_path):
    path = tmp_path / "audit.db"
    correlation = UUID(int=99)
    generated_id = UUID(int=101)
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
        intent = CommandIntentFact(SESSION, 1, 1, 10, "cmd-1", correlation, (generated_id,))
        completed = CommandCompletedFact(SESSION, 1, 3, 30, "cmd-1", correlation,
                                         (generated_id,), {"status": "accepted"})
        store.append((_command_audit(intent, UUID(int=100)),
                      AuditRecord.create("TestFact", SESSION, 1, 2, 20, {"value": 2}, {},
                                         "cmd-1", correlation_id=correlation,
                                         record_id=generated_id),
                      _command_audit(completed, UUID(int=102))))
        assert store._connection.execute("SELECT count(*) FROM processed_commands").fetchone()[0] == 0
    with SQLiteAuditStore.open_readonly(path) as reader:
        assert reader.get_command_result(SESSION, 1, "cmd-1") == {"status": "accepted"}
        assert reader.get_command_result(SESSION, 1, "never-seen") is None
        assert reader._connection.execute("SELECT count(*) FROM processed_commands").fetchone()[0] == 0


def test_command_lookup_distinguishes_incomplete_intent_from_absent(tmp_path):
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        store.begin_session(_manifest())
        intent = CommandIntentFact(SESSION, 1, 1, 10, "partial", UUID(int=99),
                                   (UUID(int=101),))
        store.append((_command_audit(intent, UUID(int=100)),
                      AuditRecord.create("TestFact", SESSION, 1, 2, 20, {"value": 2}, {},
                                         "partial", correlation_id=UUID(int=99),
                                         record_id=UUID(int=101))))
        assert store.get_command_result(SESSION, 1, "never-seen") is None
        with pytest.raises(IncompleteCommandError, match="incomplete"):
            store.get_command_result(SESSION, 1, "partial")


def test_incomplete_command_lookup_checks_audit_checksum_before_classifying(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
        intent = CommandIntentFact(SESSION, 1, 1, 10, "partial", UUID(int=99),
                                   (UUID(int=101),))
        store.append((_command_audit(intent, UUID(int=100)),))
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE audit_records SET payload_json='{}' WHERE source_command_id='partial'")
    with SQLiteAuditStore.open_readonly(path) as reader:
        with pytest.raises(sqlite3.IntegrityError, match="checksum"):
            reader.get_command_result(SESSION, 1, "partial")


def test_processed_command_unknown_schema_is_rejected(tmp_path):
    path = tmp_path / "audit.db"
    correlation = UUID(int=99)
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(_manifest())
        intent = CommandIntentFact(SESSION, 1, 1, 10, "noop", correlation, ())
        completion = CommandCompletedFact(SESSION, 1, 2, 20, "noop", correlation,
                                          (), {"status": "no_change"})
        store.append((_command_audit(intent, UUID(int=100)),
                      _command_audit(completion, UUID(int=101))))
        store.record_command_result(SESSION, 1, "noop", UUID(int=101))
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE processed_commands SET schema_version=99")
    with SQLiteAuditStore.open_readonly(path) as reader:
        with pytest.raises(ValueError, match="processed-command schema"):
            reader.get_command_result(SESSION, 1, "noop")
    with SQLiteAuditStore.open(path) as store:
        with pytest.raises(ValueError, match="processed-command schema"):
            store.record_command_result(SESSION, 1, "noop", UUID(int=101))


def test_incomplete_command_cannot_be_cached_as_completed(tmp_path):
    correlation = UUID(int=99)
    generated_id = UUID(int=101)
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        store.begin_session(_manifest())
        intent = CommandIntentFact(SESSION, 1, 1, 10, "cmd-1", correlation, (generated_id,))
        completion = CommandCompletedFact(SESSION, 1, 2, 20, "cmd-1", correlation,
                                          (generated_id,), {"status": "accepted"})
        store.append((_command_audit(intent, UUID(int=100)),
                      _command_audit(completion, UUID(int=102))))
        with pytest.raises(sqlite3.IntegrityError, match="generated"):
            store.record_command_result(SESSION, 1, "cmd-1", UUID(int=102))
        with pytest.raises(sqlite3.IntegrityError, match="generated"):
            store.get_command_result(SESSION, 1, "cmd-1")


def test_command_generated_record_order_must_match_intent(tmp_path):
    correlation = UUID(int=99)
    first_id, second_id = UUID(int=101), UUID(int=102)
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        store.begin_session(_manifest())
        intent = CommandIntentFact(SESSION, 1, 1, 10, "cmd-1", correlation,
                                   (first_id, second_id))
        completion = CommandCompletedFact(SESSION, 1, 4, 40, "cmd-1", correlation,
                                          (first_id, second_id), {"status": "accepted"})
        store.append((_command_audit(intent, UUID(int=100)),
                      AuditRecord.create("TestFact", SESSION, 1, 2, 20, {"value": 2}, {},
                                         "cmd-1", correlation_id=correlation,
                                         record_id=second_id),
                      AuditRecord.create("TestFact", SESSION, 1, 3, 30, {"value": 3}, {},
                                         "cmd-1", correlation_id=correlation,
                                         record_id=first_id),
                      _command_audit(completion, UUID(int=103))))
        with pytest.raises(sqlite3.IntegrityError, match="order"):
            store.record_command_result(SESSION, 1, "cmd-1", UUID(int=103))


def test_command_with_no_generated_domain_records_can_complete(tmp_path):
    correlation = UUID(int=99)
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        store.begin_session(_manifest())
        intent = CommandIntentFact(SESSION, 1, 1, 10, "noop", correlation, ())
        completion = CommandCompletedFact(SESSION, 1, 2, 20, "noop", correlation,
                                          (), {"status": "no_change"})
        store.append((_command_audit(intent, UUID(int=100)),
                      _command_audit(completion, UUID(int=101))))
        assert store.record_command_result(SESSION, 1, "noop", UUID(int=101)) == {
            "status": "no_change"}
