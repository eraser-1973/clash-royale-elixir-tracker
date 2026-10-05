"""Fault the SQLite connection only in tests, preserving real transaction semantics."""

import sqlite3

import pytest

from cr_elixir_tracker.persistence.sqlite_store import DurabilityProfile, SQLiteAuditStore
from tests.integration.persistence.test_sqlite_store import SESSION, record


class FaultingConnection:
    def __init__(self, actual, *, operation, failures, error_code):
        self.actual = actual
        self.operation = operation
        self.failures = failures
        self.error_code = error_code
        self.matches = 0

    def execute(self, sql, parameters=()):
        if sql == self.operation:
            self.matches += 1
            if self.matches <= self.failures:
                error = sqlite3.OperationalError("injected SQLite write failure")
                error.sqlite_errorcode = self.error_code
                raise error
        return self.actual.execute(sql, parameters)

    def __getattr__(self, name):
        return getattr(self.actual, name)


def test_busy_twice_then_success_commits_whole_batch_once(tmp_path):
    waits = []
    profile = DurabilityProfile(max_attempts=3, busy_backoff_ms=7)
    with SQLiteAuditStore.open(tmp_path / "audit.db", profile, wait=waits.append) as store:
        fault = FaultingConnection(store._connection, operation="BEGIN IMMEDIATE",
                                  failures=2, error_code=sqlite3.SQLITE_BUSY)
        store._connection = fault
        receipt = store.append((record(1), record(2)))
        assert receipt.new_records == 2 and receipt.duplicate_records == 0
        assert fault.matches == 3 and waits == [7, 14]
        assert [r.runtime_sequence for r in store.read_session(SESSION, 1)] == [1, 2]
        assert store.operational_state(SESSION, 1).critical_backlog_count == 0


def test_precommit_exception_rolls_back_all_rows(tmp_path):
    with SQLiteAuditStore.open(tmp_path / "audit.db") as store:
        fault = FaultingConnection(store._connection, operation="COMMIT", failures=1,
                                  error_code=sqlite3.SQLITE_IOERR)
        store._connection = fault
        with pytest.raises(sqlite3.OperationalError, match="injected"):
            store.append((record(1), record(2)))
        assert fault.matches == 1
        assert store.read_session(SESSION, 1) == ()
        state = store.operational_state(SESSION, 1)
        assert state.last_committed_runtime_sequence == 0
        assert state.last_enqueued_runtime_sequence == 2
        assert state.critical_backlog_count == 2


def test_disk_error_is_fatal_without_retry_and_preserves_backlog(tmp_path):
    waits = []
    with SQLiteAuditStore.open(tmp_path / "audit.db", wait=waits.append) as store:
        fault = FaultingConnection(store._connection, operation="COMMIT", failures=1,
                                  error_code=sqlite3.SQLITE_FULL)
        store._connection = fault
        with pytest.raises(sqlite3.OperationalError, match="injected") as raised:
            store.append((record(1),))
        assert raised.value.sqlite_errorcode == sqlite3.SQLITE_FULL
        assert fault.matches == 1 and waits == []
        assert store.read_session(SESSION, 1) == ()
        assert store.operational_state(SESSION, 1).critical_backlog_count == 1
