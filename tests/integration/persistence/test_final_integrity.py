"""Cross-boundary regressions from the final Plan 3 integrity review."""

from dataclasses import replace
import json
import sqlite3
from uuid import UUID

import pytest

from cr_elixir_tracker.application.session_facts import (
    CaptureGapEndedFact, CaptureGapStartedFact, CommandCompletedFact,
    CommandIntentFact, ReplayCheckpointFact, SessionEndedFact, WorkerFaultFact,
)
from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.persistence.assets import AssetStore
from cr_elixir_tracker.persistence.audit import AuditRecord, SessionEndManifest, canonical_json_bytes
from cr_elixir_tracker.persistence.codec import build_default_codec
from cr_elixir_tracker.persistence.recovery import scan_store
from cr_elixir_tracker.persistence.sqlite_store import SQLiteAuditStore
from cr_elixir_tracker.replay.audit_replay import AuditReplay, ReplayIntegrityError, ReplayRunSpec
from tests.integration.persistence.test_fault_injection import FaultingConnection
from tests.integration.replay.test_audit_replay import SESSION, START, _facts, _manifest


OTHER_SESSION = SessionId(UUID(int=2))
INVALIDATE_SQL = "INSERT OR IGNORE INTO session_end_invalidations VALUES (?,?,?)"


def _record(fact, manifest, sequence=None, *, config_refs=None, occurred=START):
    encoded = build_default_codec().encode(fact)
    return AuditRecord.create(
        encoded.record_type, manifest.session_id, manifest.generation,
        fact.runtime_sequence if sequence is None else sequence,
        getattr(fact, "occurred_monotonic_ns", occurred), encoded.data,
        manifest.config_hashes if config_refs is None else config_refs,
        getattr(fact, "command_id", getattr(fact, "source_command_id", None)),
        correlation_id=getattr(fact, "correlation_id", None),
    )


def _start(manifest):
    return replace(_facts(manifest)[0], session_id=manifest.session_id,
                   generation=manifest.generation)


def _begin(store, manifest):
    store.begin_session(manifest)
    store.append((_record(_start(manifest), manifest),))


def _finish(store, manifest, sequence, *, gaps=(), occurred=START, complete=True):
    fact = SessionEndedFact(
        manifest.session_id, manifest.generation, sequence, occurred, sequence,
        complete and not gaps, len(gaps), sequence, sequence, 0, manifest.config_hashes,
    )
    store.append((_record(fact, manifest),))
    return store.end_session(SessionEndManifest(
        manifest.session_id, manifest.generation, sequence, complete and not gaps,
        gaps, bool(gaps),
    ))


def _report(store, tmp_path):
    return scan_store(store, AssetStore(tmp_path / "assets"))


@pytest.mark.parametrize("new_session,new_generation", [(OTHER_SESSION, 1), (SESSION, 2)])
def test_reopened_writer_verifies_only_sessions_begun_in_this_process(
        tmp_path, new_session, new_generation):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    with SQLiteAuditStore.open(path) as store:
        _begin(store, manifest)
    fresh = replace(manifest, session_id=new_session, generation=new_generation)
    with SQLiteAuditStore.open(path) as store:
        store.begin_session(manifest)  # Exact retry must not verify the recovered session.
        assert not store.operational_state(SESSION, 1).submission_history_verified
        _begin(store, fresh)
        assert store.operational_state(new_session, new_generation).submission_history_verified
        end = _finish(store, fresh, 2)
        assert end.is_complete and end.clean_shutdown_verified
        assert not store.operational_state(SESSION, 1).submission_history_verified
    with SQLiteAuditStore.open_readonly(path) as store:
        sessions = {(s.session_id, s.generation): s for s in _report(store, tmp_path).sessions}
        recovered = sessions[(str(new_session), new_generation)]
        assert recovered.audit_complete and recovered.replay_eligible
        assert recovered.issues == ()


@pytest.mark.parametrize("damage,code", [
    ("missing_start", "MISSING_SESSION_START"),
    ("record_refs", "CONFIG_MISMATCH"),
    ("start_bundle", "CONFIG_MISMATCH"),
    ("duplicate_start", "DUPLICATE_SESSION_START"),
    ("clock_previous", "CLOCK_REVISION_MISMATCH"),
    ("clock_result", "CLOCK_REVISION_MISMATCH"),
])
def test_recovery_validates_required_replay_chain_without_checkpoint(tmp_path, damage, code):
    manifest = _manifest()
    first = _start(manifest)
    second = WorkerFaultFact(SESSION, 1, 2, START, UUID(int=9), "ocr", "test", True, None)
    if damage == "missing_start":
        first = replace(second, runtime_sequence=1)
    elif damage == "start_bundle":
        first = replace(first, frozen_config_bundle_ref="0" * 64)
    elif damage == "duplicate_start":
        second = replace(first, runtime_sequence=2)
    elif damage == "clock_previous":
        second = replace(_facts(manifest)[3], previous_clock_revision=7,
                         resulting_clock_revision=8)
    elif damage == "clock_result":
        second = replace(_facts(manifest)[3], resulting_clock_revision=0)
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        store.begin_session(manifest)
        store.append((_record(first, manifest), _record(
            second, manifest, 2, config_refs={} if damage == "record_refs" else None)))
        _finish(store, manifest, 3)
        with pytest.raises(ReplayIntegrityError, match=code):
            AuditReplay(store).rebuild(ReplayRunSpec(SESSION, 1, 3, START))
        recovered = _report(store, tmp_path).sessions[0]
        assert code in {issue.code for issue in recovered.issues}
        assert not recovered.audit_integrity_valid
        assert not recovered.audit_complete
        assert not recovered.replay_eligible


@pytest.mark.parametrize("checkpoint", [False, True])
def test_recovery_integrity_does_not_evaluate_out_of_range_query(tmp_path, checkpoint):
    manifest = _manifest()
    late = START + 1_000_000_000_000
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        _begin(store, manifest)
        result = AuditReplay(store).rebuild(ReplayRunSpec(SESSION, 1, 1, START))
        end_sequence = 2
        if checkpoint:
            fact = ReplayCheckpointFact(SESSION, 1, 2, late, 1, result.timeline_hash,
                                        result.clock_hash, result.timeline.view.revision)
            store.append((_record(fact, manifest),))
            end_sequence = 3
        _finish(store, manifest, end_sequence, occurred=late)
        with pytest.raises(ReplayIntegrityError, match="INVALID_QUERY"):
            AuditReplay(store).rebuild(ReplayRunSpec(SESSION, 1, end_sequence, late))
        recovered = _report(store, tmp_path).sessions[0]
        assert recovered.audit_integrity_valid and recovered.replay_eligible
        assert recovered.audit_complete
        assert recovered.issues == ()


@pytest.mark.parametrize("closed", [False, True])
def test_authoritative_capture_gap_prevents_complete_when_end_summaries_omit_it(tmp_path, closed):
    manifest = _manifest()
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        _begin(store, manifest)
        gap = CaptureGapStartedFact(SESSION, 1, 2, START, UUID(int=9), "capture", "paused")
        store.append((_record(gap, manifest),))
        end_sequence = 3
        if closed:
            store.append((_record(CaptureGapEndedFact(SESSION, 1, 3, START,
                                                       gap.gap_id, "capture"), manifest),))
            end_sequence = 4
        _finish(store, manifest, end_sequence)
        recovered = _report(store, tmp_path).sessions[0]
        assert not recovered.audit_complete
        assert {issue.code for issue in recovered.issues} >= {
            "CAPTURE_GAP", "CAPTURE_GAP_SUMMARY_MISMATCH",
        }
        assert recovered.replay_eligible
        assert AuditReplay(store).rebuild(ReplayRunSpec(
            SESSION, 1, end_sequence, START)).clock_revision == 0


@pytest.mark.parametrize("error_code", [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED])
def test_post_end_invalidation_retries_before_audit_with_original_ids(tmp_path, error_code):
    manifest = _manifest()
    waits = []
    with SQLiteAuditStore.open(tmp_path / "audit.db", wait=waits.append) as store:
        _begin(store, manifest)
        _finish(store, manifest, 2)
        # The real insert can succeed only if invalidation was already made durable.
        store._connection.execute("""CREATE TRIGGER require_invalidation BEFORE INSERT ON audit_records
            WHEN NEW.runtime_sequence > 2 AND NOT EXISTS (SELECT 1 FROM session_end_invalidations)
            BEGIN SELECT RAISE(ABORT, 'invalidation missing'); END""")
        pending = _record(replace(_facts(manifest)[1], runtime_sequence=3), manifest)
        fault = FaultingConnection(store._connection, operation=INVALIDATE_SQL,
                                  failures=2, error_code=error_code)
        store._connection = fault
        receipt = store.append((pending,))
        assert waits == [10, 20] and fault.matches == 3
        assert receipt.new_records == 1 and receipt.duplicate_records == 0
        assert store.append((pending,)).duplicate_records == 1
        assert [r.record_id for r in store.read_session(SESSION, 1)][-1:] == [pending.record_id]
        assert store.operational_state(SESSION, 1).critical_backlog_count == 0
        assert not store.session_shutdown_verified(SESSION, 1)


@pytest.mark.parametrize("error_code,attempts,waits_expected", [
    (sqlite3.SQLITE_FULL, 1, []), (sqlite3.SQLITE_BUSY, 3, [10, 20]),
])
def test_failed_post_end_invalidation_retains_intent_and_revokes_inprocess_clean_state(
        tmp_path, error_code, attempts, waits_expected):
    manifest = _manifest()
    waits = []
    path = tmp_path / "audit.db"
    with SQLiteAuditStore.open(path, wait=waits.append) as store:
        _begin(store, manifest)
        _finish(store, manifest, 2)
        pending = _record(replace(_facts(manifest)[1], runtime_sequence=3), manifest)
        fault = FaultingConnection(store._connection, operation=INVALIDATE_SQL,
                                  failures=attempts, error_code=error_code)
        store._connection = fault
        with pytest.raises(sqlite3.OperationalError) as raised:
            store.append((pending,))
        assert raised.value.sqlite_errorcode == error_code
        state = store.operational_state(SESSION, 1)
        assert (state.last_enqueued_runtime_sequence, state.last_committed_runtime_sequence,
                state.critical_backlog_count) == (3, 2, 1)
        assert not store.session_shutdown_verified(SESSION, 1)
        assert not _report(store, tmp_path).sessions[0].clean_shutdown_verified
        assert fault.matches == attempts and waits == waits_expected
        assert store._connection.execute("SELECT count(*) FROM session_end_invalidations").fetchone()[0] == 0
        # No disk evidence exists after failed invalidation; readers cannot infer lost RAM intent.
        with SQLiteAuditStore.open_readonly(path) as reader:
            assert reader.operational_state(SESSION, 1).last_enqueued_runtime_sequence == 2
            assert reader.session_shutdown_verified(SESSION, 1)
        conflict_fact = replace(_facts(manifest)[1], runtime_sequence=3,
                                predicted_card_id="card_02")
        conflict = replace(_record(conflict_fact, manifest), record_id=pending.record_id)
        with pytest.raises(sqlite3.IntegrityError, match="conflicting pending"):
            store.append((conflict,))
        assert fault.matches == attempts
        assert store.append((pending,)).new_records == 1
        assert store.append((pending,)).duplicate_records == 1
        assert store.operational_state(SESSION, 1).critical_backlog_count == 0


@pytest.mark.parametrize("cache", [False, True])
def test_completed_command_recovery_ignores_conflicting_completion_after_prefix(tmp_path, cache):
    manifest = _manifest()
    correlation = UUID(int=99)
    intent = CommandIntentFact(SESSION, 1, 2, START, "cmd", correlation, ())
    complete = CommandCompletedFact(SESSION, 1, 3, START, "cmd", correlation, (),
                                     {"status": "accepted"})
    completion_row = _record(complete, manifest)
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        _begin(store, manifest)
        store.append((_record(intent, manifest), completion_row))
        if cache:
            store.record_command_result(SESSION, 1, "cmd", completion_row.record_id)
        before = _report(store, tmp_path).sessions[0].command_outcome("cmd")
        store.append((_record(replace(complete, runtime_sequence=5,
                                      result={"status": "later"}), manifest),))
        recovered = _report(store, tmp_path).sessions[0]
        assert recovered.last_contiguous_durable_sequence == 3
        assert recovered.command_outcome("cmd") == before
        assert recovered.command_outcome("cmd").result == {"status": "accepted"}
        assert "RUNTIME_SEQUENCE_GAP" in {issue.code for issue in recovered.issues}
        assert not recovered.audit_integrity_valid
        assert recovered.replay_eligible
        with pytest.raises(sqlite3.IntegrityError):
            store.get_command_result(SESSION, 1, "cmd")


@pytest.mark.parametrize("field", ["game_rules", "resource_manifest_hash", "bundle_hash",
                                    "durability_profile_hash"])
@pytest.mark.parametrize("bad_digest", [[], {}, 7, None, "sha256:bad", "A" * 64, "g" * 64])
def test_malformed_manifest_digest_is_local_to_session(tmp_path, field, bad_digest):
    path = tmp_path / "audit.db"
    manifest = _manifest()
    with SQLiteAuditStore.open(path) as store:
        for current in (manifest, replace(manifest, session_id=OTHER_SESSION)):
            _begin(store, current)
            _finish(store, current, 2)
    with sqlite3.connect(path) as connection:
        raw = connection.execute("SELECT manifest_json FROM sessions WHERE session_id=?",
                                 (str(SESSION),)).fetchone()[0]
        document = json.loads(raw)
        if field == "game_rules":
            document["config_hashes"][field] = bad_digest
        else:
            document[field] = bad_digest
        connection.execute("UPDATE sessions SET manifest_json=? WHERE session_id=?",
                           (canonical_json_bytes(document).decode(), str(SESSION)))
    with SQLiteAuditStore.open_readonly(path) as store:
        sessions = {s.session_id: s for s in _report(store, tmp_path).sessions}
        damaged = sessions[str(SESSION)]
        assert "FROZEN_CONFIG_INVALID" in {issue.code for issue in damaged.issues}
        assert not damaged.audit_integrity_valid and not damaged.replay_eligible
        assert sessions[str(OTHER_SESSION)].audit_complete
        assert store._connection.total_changes == 0
