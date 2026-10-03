"""Real SQLite transaction, identity, and reader boundary checks."""

from dataclasses import replace
import json
import sqlite3
import subprocess
import sys
from uuid import UUID

import pytest

from cr_elixir_tracker.domain.clock_facts import ClockModelState
from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.application.session_facts import SessionStartedFact
from cr_elixir_tracker.persistence.audit import AuditRecord
from cr_elixir_tracker.persistence.codec import build_default_codec
from cr_elixir_tracker.persistence.sqlite_store import DurabilityProfile, SQLiteAuditStore


SESSION = SessionId.parse("00000000-0000-4000-8000-000000000001")


def record(sequence, *, session=SESSION, record_id=None, payload=None):
    return AuditRecord.create(
        "TestFact", session, 1, sequence, sequence * 10,
        {"value": sequence} if payload is None else payload,
        {"rules": "sha256:abc"}, record_id=record_id,
        recorded_at_monotonic_ns=sequence * 10 + 1,
        recorded_at_utc="2026-09-17T12:00:00Z",
    )


def test_batch_rolls_back_when_later_row_conflicts(tmp_path):
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        first = record(1)
        store.append((first,))
        with pytest.raises(sqlite3.IntegrityError):
            store.append((record(2), record(1, payload={"value": "changed"})))
        assert [r.runtime_sequence for r in store.read_session(SESSION, 1, 99)] == [1]
        state = store.operational_state(SESSION, 1)
        assert state.last_committed_runtime_sequence == 1
        assert state.last_enqueued_runtime_sequence == 2
        assert state.critical_backlog_count == 2


def test_exact_retry_is_idempotent_but_changed_envelope_and_id_conflict(tmp_path):
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        original = record(1)
        store.append((original,))
        retry = replace(original, recorded_at_monotonic_ns=999,
                        recorded_at_utc="2026-09-18T00:00:00Z")
        receipt = store.append((retry,))
        assert receipt.new_records == 0
        assert receipt.duplicate_records == 1
        assert receipt.durable_through_runtime_sequence == 1
        for conflict in (record(1), replace(original, occurred_monotonic_ns=42),
                         record(2, record_id=original.record_id)):
            with pytest.raises(sqlite3.IntegrityError):
                store.append((conflict,))
        assert len(store.read_session(SESSION, 1, 99)) == 1


def test_cutoff_order_reopen_and_readonly_connection(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        store.append((record(3), record(1), record(2)))
        assert [r.runtime_sequence for r in store.read_session(SESSION, 1, 2)] == [1, 2]
        assert store.operational_state(SESSION, 1).last_committed_runtime_sequence == 3
    with SQLiteAuditStore.open_readonly(path) as reader:
        assert [r.runtime_sequence for r in reader.read_session(SESSION, 1, 99)] == [1, 2, 3]
        assert not reader.operational_state(SESSION, 1).submission_history_verified
        with pytest.raises(sqlite3.OperationalError):
            reader.append((record(4),))
    with SQLiteAuditStore.open(path) as reopened:
        reopened.append((record(4),))
        assert not reopened.operational_state(SESSION, 1).submission_history_verified


def test_gap_does_not_advance_contiguous_watermark(tmp_path):
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        receipt = store.append((record(1), record(3)))
        assert receipt.durable_through_runtime_sequence == 1
        assert store.operational_state(SESSION, 1).last_enqueued_runtime_sequence == 3
        assert store.operational_state(SESSION, 1).critical_backlog_count == 0
        assert store.append((record(2),)).durable_through_runtime_sequence == 3


def test_explicit_wal_profile_schema_and_writer_ownership(tmp_path):
    path = tmp_path / "audit.db"
    profile = DurabilityProfile(synchronous="FULL", max_batch_records=2)
    with SQLiteAuditStore.open(path, profile) as store:
        assert store.database_settings() == ("wal", 2, profile.database_schema_version)
        with pytest.raises(RuntimeError, match="writer"):
            SQLiteAuditStore.open(path)
        with pytest.raises(ValueError, match="batch"):
            store.append((record(1), record(2), record(3)))
        reader = SQLiteAuditStore.open_readonly(path)
        reader.close()
        child = subprocess.run(
            [sys.executable, "-c",
             "from pathlib import Path; from cr_elixir_tracker.persistence.sqlite_store "
             "import SQLiteAuditStore; SQLiteAuditStore.open(Path(__import__('sys').argv[1]))",
             str(path)], capture_output=True, text=True, timeout=10,
        )
        assert child.returncode != 0
        assert "writer already owned" in child.stderr
    with SQLiteAuditStore.open(path) as reopened:
        reopened.append((record(1),))


def test_real_busy_lock_retries_whole_transaction_with_injected_wait(tmp_path):
    path = tmp_path / "audit.db"
    waits = []
    blocker = None

    def release_after_first_busy(milliseconds):
        waits.append(milliseconds)
        blocker.rollback()

    profile = DurabilityProfile(max_attempts=2, busy_backoff_ms=7)
    with SQLiteAuditStore.open(path, profile, wait=release_after_first_busy) as store:
        blocker = sqlite3.connect(path, timeout=0, isolation_level=None)
        blocker.execute("BEGIN IMMEDIATE")
        try:
            assert store.append((record(1), record(2))).new_records == 2
        finally:
            blocker.close()
        assert waits == [7]
        assert [r.runtime_sequence for r in store.read_session(SESSION, 1, 99)] == [1, 2]


def test_exhausted_busy_and_checksum_failure_do_not_advance_watermark(tmp_path):
    path = tmp_path / "audit.db"
    waits = []
    with SQLiteAuditStore.open(path, DurabilityProfile(max_attempts=2, busy_backoff_ms=5),
                               wait=waits.append) as store:
        blocker = sqlite3.connect(path, timeout=0, isolation_level=None)
        blocker.execute("BEGIN IMMEDIATE")
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                store.append((record(1),))
        finally:
            blocker.rollback()
            blocker.close()
        assert waits == [5]
        state = store.operational_state(SESSION, 1)
        assert state.last_enqueued_runtime_sequence == 1
        assert state.last_committed_runtime_sequence == 0
        assert state.critical_backlog_count == 1
        with pytest.raises(sqlite3.IntegrityError, match="checksum"):
            store.append((replace(record(1), payload={"value": 99}),))
        assert waits == [5]
        assert store.read_session(SESSION, 1, 99) == ()


def test_nonbusy_sqlite_write_error_rolls_back_without_retry(tmp_path):
    path = tmp_path / "audit.db"
    waits = []
    with SQLiteAuditStore.open(path, wait=waits.append) as store:
        with sqlite3.connect(path) as connection:
            connection.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON audit_records
                WHEN NEW.runtime_sequence = 2 BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="write failed"):
            store.append((record(1), record(2)))
        assert waits == []
        assert store.read_session(SESSION, 1, 99) == ()
        assert store.operational_state(SESSION, 1).critical_backlog_count == 2


def test_raw_reader_preserves_malformed_json_for_future_scanner(tmp_path):
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path) as store:
        store.append((record(1),))
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE audit_records SET payload_json = ?", ("{broken",))
    with SQLiteAuditStore.open_readonly(path) as reader:
        raw = reader.read_raw_session(SESSION, 1, 1)
        assert raw[0]["payload_json"] == "{broken"
        with pytest.raises((ValueError, json.JSONDecodeError)):
            reader.read_session(SESSION, 1, 1)


def test_json_round_trip_to_codec_and_nested_clock_schema_validation(tmp_path):
    fact = SessionStartedFact(SESSION, 1, 1, 100, 100, ClockModelState.initial(100),
                              0, "bundle:1", {"rules": "sha256:abc"})
    codec = build_default_codec()
    encoded = codec.encode(fact)
    audit = AuditRecord.create(encoded.record_type, SESSION, 1, 1, 100,
                               encoded.data, {"rules": "sha256:abc"})
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        store.append((audit,))
        persisted = store.read_session(SESSION, 1, 1)[0]
        assert codec.decode(persisted.record_type, persisted.payload_schema_version,
                            persisted.payload) == fact
        malformed = dict(persisted.payload)
        malformed["initial_clock_state"] = {"schema_version": 99, "segments": []}
        with pytest.raises(ValueError):
            codec.decode(persisted.record_type, persisted.payload_schema_version, malformed)
