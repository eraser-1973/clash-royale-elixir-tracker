"""Recovery from a terminated writer uses durable Audit, including command markers."""

import json
import os
from collections.abc import Mapping
from dataclasses import fields, is_dataclass, replace
from enum import Enum
from fractions import Fraction
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import UUID

from cr_elixir_tracker.application.session_facts import (
    CommandCompletedFact, CommandIntentFact, ReplayCheckpointFact,
)
from cr_elixir_tracker.persistence.assets import AssetStore
from cr_elixir_tracker.persistence.audit import AuditRecord, canonical_json_bytes
from cr_elixir_tracker.persistence.codec import build_default_codec
from cr_elixir_tracker.persistence.recovery import scan_store
from cr_elixir_tracker.persistence.sqlite_store import SQLiteAuditStore, _row_values, _IMMUTABLE_COLUMNS
from cr_elixir_tracker.replay.audit_replay import AuditReplay, ReplayRunSpec
from cr_elixir_tracker.domain.ids import SessionId
from tests.integration.replay.test_audit_replay import SESSION, START, _facts, _manifest, _row


CORRELATION = UUID(int=900)


def _elixir_document(result):
    """Canonical JSON-compatible representation of every result field and nested value."""
    def normalize(value):
        if isinstance(value, Fraction):
            return {"numerator": value.numerator, "denominator": value.denominator}
        if isinstance(value, UUID):
            return str(value)
        if isinstance(value, Enum):
            return value.value
        if is_dataclass(value):
            return {field.name: normalize(getattr(value, field.name)) for field in fields(value)}
        if isinstance(value, Mapping):
            return {key: normalize(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [normalize(item) for item in value]
        if value is None or type(value) in (bool, int, str):
            return value
        raise TypeError(f"unhandled Elixir result value: {type(value).__name__}")

    return json.loads(canonical_json_bytes(normalize(result)))


def _command_record(fact, *, session=SESSION, config_refs=None):
    encoded = build_default_codec().encode(fact)
    return AuditRecord.create(encoded.record_type, session, 1, fact.runtime_sequence,
                              fact.occurred_monotonic_ns, encoded.data,
                              _manifest().config_hashes if config_refs is None else config_refs,
                              fact.command_id,
                              correlation_id=fact.correlation_id)


def _terminated_writer(path_text: str, *, uncommitted: bool = False) -> None:
    """Executed in another Python process; intentionally bypasses Python and SQLite close."""
    path = Path(path_text)
    if uncommitted:
        store = SQLiteAuditStore.open(path)
        record = _row(_facts(_manifest())[1], _manifest(), 2)
        values = _row_values(record)
        store._connection.execute("BEGIN IMMEDIATE")
        store._connection.execute(
            "INSERT INTO audit_records (" + ",".join(_IMMUTABLE_COLUMNS) +
            ",recorded_at_monotonic_ns,recorded_at_utc) VALUES (" +
            ",".join("?" for _ in range(len(values) + 2)) + ")",
            values + (record.recorded_at_monotonic_ns, record.recorded_at_utc),
        )
        os._exit(0)
    manifest = _manifest()
    store = SQLiteAuditStore.open(path)
    store.begin_session(manifest)
    facts = _facts(manifest)
    store.append(tuple(_row(fact, manifest, n) for n, fact in enumerate(facts, 1)))
    intent = _command_record(CommandIntentFact(SESSION, 1, 5, START, "cmd-noop", CORRELATION, ()))
    complete = _command_record(CommandCompletedFact(
        SESSION, 1, 6, START, "cmd-noop", CORRELATION, (), {"status": "no_change"}))
    store.append((intent, complete))
    store.record_command_result(SESSION, 1, "cmd-noop", complete.record_id)
    result = AuditReplay(store).rebuild(ReplayRunSpec(SESSION, 1, 6, 4_000_000_000))
    print(json.dumps({"timeline_hash": result.timeline_hash,
                      "elixir": _elixir_document(result.elixir)}), flush=True)
    os._exit(0)


def _run_terminated_writer(path: Path, *, uncommitted: bool = False):
    child = subprocess.run(
        [sys.executable, "-c",
         "from tests.integration.persistence.test_crash_reopen import _terminated_writer; "
         "import sys; _terminated_writer(sys.argv[1], uncommitted=sys.argv[2]=='1')",
         str(path), "1" if uncommitted else "0"],
        capture_output=True, text=True, timeout=20,
    )
    assert child.returncode == 0, child.stderr
    return child.stdout


def test_crash_reopen_reconstructs_same_domain_result(tmp_path):
    path = tmp_path / "audit.db"
    before = json.loads(_run_terminated_writer(path))
    with SQLiteAuditStore.open_readonly(path) as reopened:
        report = scan_store(reopened, AssetStore(tmp_path / "assets"))
        session = report.sessions[0]
        after = AuditReplay(reopened).rebuild(ReplayRunSpec(
            SESSION, 1, session.last_contiguous_durable_sequence, 4_000_000_000))
        assert after.timeline_hash == before["timeline_hash"]
        assert _elixir_document(after.elixir) == before["elixir"]
        assert set(before["elixir"]) == {
            "raw_estimated_elixir", "physical_display_elixir", "current_phase",
            "current_rate", "consistency_status", "is_complete", "diagnostics", "trace",
        }
        assert reopened.get_command_result(SESSION, 1, "cmd-noop") == {"status": "no_change"}
        assert session.command_outcome("cmd-noop").status == "complete"
        try:
            session.command_outcome("cmd-noop").result["status"] = "forged"
        except TypeError:
            pass
        else:
            raise AssertionError("recovered command result must be immutable")
        assert session.command_outcome("never-submitted").status == "not_executed"
        assert "SESSION_NOT_ENDED" in report.issue_codes
        assert session.replay_eligible and not session.audit_complete
        assert reopened._connection.total_changes == 0


def test_reopen_ignores_uncommitted_transaction_after_process_termination(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)
        store.append((_row(_facts(manifest)[0], manifest, 1),))
    _run_terminated_writer(path, uncommitted=True)
    with SQLiteAuditStore.open_readonly(path) as reopened:
        report = scan_store(reopened, AssetStore(tmp_path / "assets"))
        assert report.sessions[0].last_contiguous_durable_sequence == 1
        assert [row.runtime_sequence for row in reopened.read_session(SESSION, 1)] == [1]


def test_audit_recovers_completed_command_without_derived_cache(tmp_path):
    path = tmp_path / "audit.db"
    _run_terminated_writer(path)
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM processed_commands")
    with SQLiteAuditStore.open_readonly(path) as reopened:
        session = scan_store(reopened, AssetStore(tmp_path / "assets")).sessions[0]
        assert session.command_outcome("cmd-noop").status == "complete"
        assert session.command_outcome("cmd-noop").result == {"status": "no_change"}
        assert reopened.get_command_result(SESSION, 1, "cmd-noop") == {"status": "no_change"}


def test_unfinished_session_replays_verified_prefix_before_later_gap(tmp_path):
    path = tmp_path / "audit.db"
    before = json.loads(_run_terminated_writer(path))
    late = replace(_facts(_manifest())[1], runtime_sequence=8,
                   source_command_id="late-command")
    encoded = build_default_codec().encode(late)
    with SQLiteAuditStore.open(path) as store:
        store.append((AuditRecord.create(encoded.record_type, SESSION, 1, 8, START,
                                         encoded.data, _manifest().config_hashes,
                                         "late-command", correlation_id=UUID(int=908)),))
    with SQLiteAuditStore.open_readonly(path) as reopened:
        session = scan_store(reopened, AssetStore(tmp_path / "assets")).sessions[0]
        assert session.last_contiguous_durable_sequence == 6
        assert "RUNTIME_SEQUENCE_GAP" in {issue.code for issue in session.issues}
        assert session.replay_eligible
        assert session.command_outcome("late-command").status == "not_executed"
        replay = AuditReplay(reopened).rebuild(ReplayRunSpec(
            SESSION, 1, session.last_contiguous_durable_sequence, 4_000_000_000))
        assert replay.timeline_hash == before["timeline_hash"]
        assert _elixir_document(replay.elixir) == before["elixir"]


def test_completion_after_gap_cannot_complete_verified_command_prefix(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    raw = replace(_facts(manifest)[1], runtime_sequence=3,
                  source_command_id="cmd-late-completion")
    encoded = build_default_codec().encode(raw)
    generated = AuditRecord.create(encoded.record_type, SESSION, 1, 3, START,
                                   encoded.data, manifest.config_hashes,
                                   "cmd-late-completion", correlation_id=CORRELATION)
    intent = _command_record(CommandIntentFact(
        SESSION, 1, 2, START, "cmd-late-completion", CORRELATION,
        (generated.record_id,)))
    completed = _command_record(CommandCompletedFact(
        SESSION, 1, 5, START, "cmd-late-completion", CORRELATION,
        (generated.record_id,), {"status": "accepted"}))
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)
        store.append((_row(_facts(manifest)[0], manifest, 1), intent, generated, completed))
        store.record_command_result(SESSION, 1, "cmd-late-completion", completed.record_id)
    with SQLiteAuditStore.open_readonly(path) as reopened:
        session = scan_store(reopened, AssetStore(tmp_path / "assets")).sessions[0]
        outcome = session.command_outcome("cmd-late-completion")
        assert session.last_contiguous_durable_sequence == 3
        assert outcome.status == "partial"
        assert outcome.expected_generated_record_ids == (generated.record_id,)
        assert outcome.durable_generated_record_ids == (generated.record_id,)
        assert outcome.result is None
        assert "COMMAND_INCOMPLETE" in {issue.code for issue in session.issues}


def test_command_result_is_scoped_to_session_and_generation(tmp_path):
    path = tmp_path / "audit.db"
    _run_terminated_writer(path)
    other = SessionId.parse("00000000-0000-4000-8000-000000000002")
    with SQLiteAuditStore.open(path) as store:
        from dataclasses import replace as dc_replace
        store.begin_session(dc_replace(_manifest(), session_id=other))
    with SQLiteAuditStore.open_readonly(path) as reopened:
        report = scan_store(reopened, AssetStore(tmp_path / "assets"))
        by_id = {session.session_id: session for session in report.sessions}
        assert by_id[str(SESSION)].command_outcome("cmd-noop").status == "complete"
        assert by_id[str(other)].command_outcome("cmd-noop").status == "not_executed"
        assert reopened.get_command_result(other, 1, "cmd-noop") is None
        assert reopened.get_command_result(SESSION, 2, "cmd-noop") is None


def test_partial_composite_command_exposes_durable_generated_ids(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    raw = replace(_facts(manifest)[1], runtime_sequence=3,
                  source_command_id="cmd-partial")
    encoded = build_default_codec().encode(raw)
    generated = AuditRecord.create(encoded.record_type, SESSION, 1, 3, START,
                                   encoded.data, manifest.config_hashes, "cmd-partial",
                                   correlation_id=CORRELATION)
    missing = UUID(int=901)
    intent = _command_record(CommandIntentFact(
        SESSION, 1, 2, START, "cmd-partial", CORRELATION,
        (generated.record_id, missing)))
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)
        store.append((_row(_facts(manifest)[0], manifest, 1), intent, generated))
    with SQLiteAuditStore.open_readonly(path) as reopened:
        session = scan_store(reopened, AssetStore(tmp_path / "assets")).sessions[0]
        outcome = session.command_outcome("cmd-partial")
        assert outcome.status == "partial"
        assert outcome.expected_generated_record_ids == (generated.record_id, missing)
        assert outcome.durable_generated_record_ids == (generated.record_id,)
        assert outcome.result is None
        assert "COMMAND_INCOMPLETE" in {issue.code for issue in session.issues}


def test_command_cache_tamper_is_reported_without_returning_forgery(tmp_path):
    path = tmp_path / "audit.db"
    _run_terminated_writer(path)
    with sqlite3.connect(path) as connection:
        row = connection.execute("SELECT result_json FROM processed_commands").fetchone()
        forged = json.loads(row[0])
        forged["result"] = {"status": "forged"}
        connection.execute("UPDATE processed_commands SET result_json=?",
                           (canonical_json_bytes(forged).decode("utf-8"),))
    with SQLiteAuditStore.open_readonly(path) as reopened:
        session = scan_store(reopened, AssetStore(tmp_path / "assets")).sessions[0]
        assert "COMMAND_INTEGRITY_INVALID" in {issue.code for issue in session.issues}
        assert session.command_outcome("cmd-noop").status == "integrity_invalid"


def test_recovery_reports_checkpoint_mismatch(tmp_path):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)
        store.append(tuple(_row(fact, manifest, n) for n, fact in enumerate(_facts(manifest), 1)))
        checkpoint = ReplayCheckpointFact(SESSION, 1, 5, START, 4, "0" * 64, "0" * 64, 2)
        store.append((_row(checkpoint, manifest, 5),))
    with SQLiteAuditStore.open_readonly(path) as reopened:
        session = scan_store(reopened, AssetStore(tmp_path / "assets")).sessions[0]
        assert "TIMELINE_HASH_MISMATCH" in {issue.code for issue in session.issues}
        assert session.last_contiguous_durable_sequence == 5
        assert not session.replay_eligible
