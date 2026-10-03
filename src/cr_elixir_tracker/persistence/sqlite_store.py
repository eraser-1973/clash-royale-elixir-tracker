"""Single-writer SQLite audit store with immutable, ordered records."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from uuid import UUID

from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.persistence.audit import AuditRecord, canonical_json_bytes


DATABASE_SCHEMA_VERSION = 1
_WRITERS: set[Path] = set()
_WRITERS_LOCK = threading.Lock()
_IMMUTABLE_COLUMNS = (
    "schema_version", "record_id", "record_type", "session_id", "generation",
    "runtime_sequence", "occurred_monotonic_ns", "payload_schema_version",
    "payload_json", "config_refs_json", "source_command_id",
    "causation_record_id", "correlation_id", "producer", "checksum",
)


@dataclass(frozen=True, slots=True)
class DurabilityProfile:
    """Versioned SQLite policy; later session metadata freezes this same contract."""

    name: str = "audit-full-v1"
    schema_version: int = 1
    database_schema_version: int = DATABASE_SCHEMA_VERSION
    journal_mode: str = "WAL"
    synchronous: str = "FULL"
    max_batch_records: int = 256
    flush_interval_ms: int = 0
    shutdown_flush_deadline_ms: int = 5000
    max_attempts: int = 3
    busy_backoff_ms: int = 10
    busy_timeout_ms: int = 0

    def __post_init__(self) -> None:
        if not self.name or type(self.name) is not str:
            raise ValueError("profile name must be non-empty")
        if self.schema_version != 1 or self.database_schema_version != DATABASE_SCHEMA_VERSION:
            raise ValueError("unsupported profile or database schema version")
        if self.journal_mode != "WAL" or self.synchronous not in ("FULL", "EXTRA"):
            raise ValueError("audit durability requires WAL and FULL or EXTRA synchronous")
        for name in ("max_batch_records", "max_attempts"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        for name in ("flush_interval_ms", "shutdown_flush_deadline_ms", "busy_backoff_ms",
                     "busy_timeout_ms"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class AppendReceipt:
    session_id: SessionId
    generation: int
    submitted_records: int
    new_records: int
    duplicate_records: int
    durable_through_runtime_sequence: int


@dataclass(frozen=True, slots=True)
class OperationalState:
    """In-process submission accounting; prior process submissions are unknowable."""

    last_enqueued_runtime_sequence: int
    last_committed_runtime_sequence: int
    critical_backlog_count: int
    submission_history_verified: bool


def _lock_file(handle) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        handle.write(b"\0")
        handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_file(handle) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _canonical_text(value: object) -> str:
    return canonical_json_bytes(value).decode("utf-8")


def _reject_float(_value: str) -> object:
    raise ValueError("audit JSON numbers must be integers")


def _reject_constant(_value: str) -> object:
    raise ValueError("audit JSON cannot contain non-finite values")


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("audit JSON has duplicate keys")
        result[key] = value
    return result


def _parse_canonical_json(value: str) -> object:
    parsed = json.loads(value, parse_float=_reject_float, parse_constant=_reject_constant,
                        object_pairs_hook=_unique_pairs)
    if _canonical_text(parsed) != value:
        raise ValueError("non-canonical audit JSON")
    return parsed


def _row_values(record: AuditRecord) -> tuple[object, ...]:
    return (
        record.schema_version, str(record.record_id), record.record_type,
        str(record.session_id), record.generation, record.runtime_sequence,
        record.occurred_monotonic_ns, record.payload_schema_version,
        _canonical_text(record.payload), _canonical_text(record.config_refs),
        record.source_command_id,
        str(record.causation_record_id) if record.causation_record_id else None,
        str(record.correlation_id) if record.correlation_id else None,
        record.producer, record.checksum,
    )


def _row_to_record(row: sqlite3.Row) -> AuditRecord:
    payload = _parse_canonical_json(row["payload_json"])
    refs = _parse_canonical_json(row["config_refs_json"])
    record = AuditRecord(
        schema_version=row["schema_version"], record_id=UUID(row["record_id"]),
        record_type=row["record_type"], session_id=SessionId.parse(row["session_id"]),
        generation=row["generation"], runtime_sequence=row["runtime_sequence"],
        occurred_monotonic_ns=row["occurred_monotonic_ns"],
        recorded_at_monotonic_ns=row["recorded_at_monotonic_ns"],
        recorded_at_utc=row["recorded_at_utc"],
        payload_schema_version=row["payload_schema_version"], payload=payload,
        config_refs=refs, source_command_id=row["source_command_id"],
        causation_record_id=(UUID(row["causation_record_id"])
                             if row["causation_record_id"] else None),
        correlation_id=UUID(row["correlation_id"]) if row["correlation_id"] else None,
        producer=row["producer"], checksum=row["checksum"],
    )
    if not record.verify_checksum():
        raise sqlite3.IntegrityError(f"checksum mismatch for record {record.record_id}")
    return record


class SQLiteAuditStore:
    """Owns exactly one writer for a database path; readers use SQLite mode=ro."""

    def __init__(self, path: Path, connection: sqlite3.Connection,
                 profile: DurabilityProfile, *, readonly: bool, lock_handle=None,
                 wait: Callable[[int], None] | None = None,
                 submission_history_verified: bool = False) -> None:
        self.path = path
        self._connection = connection
        self.profile = profile
        self._readonly = readonly
        self._lock_handle = lock_handle
        self._closed = False
        self._owner_thread = threading.get_ident()
        self._wait = wait or (lambda milliseconds: time.sleep(milliseconds / 1000))
        self._submitted: dict[tuple[str, int], dict[UUID, tuple[object, ...]]] = {}
        self._last_enqueued: dict[tuple[str, int], int] = {}
        self._submission_history_verified = submission_history_verified

    @classmethod
    def open(cls, path: Path, profile: DurabilityProfile | None = None,
             *, wait: Callable[[int], None] | None = None) -> "SQLiteAuditStore":
        path = Path(path).resolve()
        profile = DurabilityProfile() if profile is None else profile
        if not isinstance(profile, DurabilityProfile):
            raise TypeError("profile must be DurabilityProfile")
        path.parent.mkdir(parents=True, exist_ok=True)
        with _WRITERS_LOCK:
            if path in _WRITERS:
                raise RuntimeError("SQLite audit writer already owned for this database")
            _WRITERS.add(path)
        handle = None
        connection = None
        try:
            handle = open(path.with_name(path.name + ".writer.lock"), "a+b")
            try:
                _lock_file(handle)
            except (OSError, BlockingIOError) as exc:
                raise RuntimeError("SQLite audit writer already owned for this database") from exc
            new_database = not path.exists()
            connection = sqlite3.connect(path, timeout=profile.busy_timeout_ms / 1000,
                                         isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={profile.busy_timeout_ms}")
            mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if mode.lower() != "wal":
                raise sqlite3.OperationalError("SQLite WAL mode unavailable")
            connection.execute(f"PRAGMA synchronous={profile.synchronous}")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, profile.database_schema_version):
                raise ValueError(f"unsupported database schema version: {version}")
            if version == 0:
                cls._create_schema(connection, profile.database_schema_version)
            return cls(path, connection, profile, readonly=False, lock_handle=handle, wait=wait,
                       submission_history_verified=new_database)
        except BaseException:
            if connection is not None:
                connection.close()
            if handle is not None:
                try:
                    _unlock_file(handle)
                except OSError:
                    pass
                handle.close()
            with _WRITERS_LOCK:
                _WRITERS.discard(path)
            raise

    @classmethod
    def open_readonly(cls, path: Path) -> "SQLiteAuditStore":
        path = Path(path).resolve(strict=True)
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
                                     isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version != DATABASE_SCHEMA_VERSION:
                raise ValueError(f"unsupported database schema version: {version}")
            return cls(path, connection, DurabilityProfile(), readonly=True)
        except BaseException:
            connection.close()
            raise

    @staticmethod
    def _create_schema(connection: sqlite3.Connection, version: int) -> None:
        connection.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE audit_records (
                schema_version INTEGER NOT NULL,
                record_id TEXT PRIMARY KEY,
                record_type TEXT NOT NULL,
                session_id TEXT NOT NULL,
                generation INTEGER NOT NULL CHECK(generation > 0),
                runtime_sequence INTEGER NOT NULL CHECK(runtime_sequence > 0),
                occurred_monotonic_ns INTEGER NOT NULL,
                recorded_at_monotonic_ns INTEGER NOT NULL,
                recorded_at_utc TEXT NOT NULL,
                payload_schema_version INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                config_refs_json TEXT NOT NULL,
                source_command_id TEXT,
                causation_record_id TEXT,
                correlation_id TEXT,
                producer TEXT NOT NULL,
                checksum TEXT NOT NULL,
                UNIQUE(session_id, generation, runtime_sequence)
            );
            CREATE INDEX audit_records_command ON audit_records
                (session_id, generation, source_command_id);
            CREATE TABLE sessions (
                session_id TEXT NOT NULL,
                generation INTEGER NOT NULL,
                schema_version INTEGER NOT NULL,
                manifest_json TEXT NOT NULL,
                PRIMARY KEY(session_id, generation)
            );
            CREATE TABLE config_snapshots (
                content_hash TEXT PRIMARY KEY,
                schema_version INTEGER NOT NULL,
                canonical_json TEXT NOT NULL
            );
            CREATE TABLE asset_manifests (
                content_hash TEXT PRIMARY KEY,
                schema_version INTEGER NOT NULL,
                relative_path TEXT NOT NULL,
                byte_length INTEGER NOT NULL,
                media_type TEXT NOT NULL
            );
            CREATE TABLE processed_commands (
                session_id TEXT NOT NULL,
                generation INTEGER NOT NULL,
                command_id TEXT NOT NULL,
                schema_version INTEGER NOT NULL,
                result_json TEXT NOT NULL,
                PRIMARY KEY(session_id, generation, command_id)
            );
        """)
        try:
            connection.execute(f"PRAGMA user_version={version}")
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("SQLite audit store is closed")

    def _require_writer(self) -> None:
        self._require_open()
        if self._readonly:
            raise sqlite3.OperationalError("readonly SQLite audit reader cannot append")
        if threading.get_ident() != self._owner_thread:
            raise RuntimeError("SQLite audit writer used from non-owner thread")

    def database_settings(self) -> tuple[str, int, int]:
        self._require_open()
        return (
            self._connection.execute("PRAGMA journal_mode").fetchone()[0].lower(),
            self._connection.execute("PRAGMA synchronous").fetchone()[0],
            self._connection.execute("PRAGMA user_version").fetchone()[0],
        )

    def append(self, batch: Sequence[AuditRecord]) -> AppendReceipt:
        self._require_writer()
        if not batch or len(batch) > self.profile.max_batch_records:
            raise ValueError("batch must contain 1..max_batch_records audit records")
        if not all(type(record) is AuditRecord for record in batch):
            raise TypeError("batch must contain AuditRecord instances")
        first = batch[0]
        if any(record.session_id != first.session_id or record.generation != first.generation
               for record in batch):
            raise ValueError("batch must have one session and generation")
        for record in batch:
            if not record.verify_checksum():
                raise sqlite3.IntegrityError(f"checksum mismatch for record {record.record_id}")
        key = (str(first.session_id), first.generation)
        submitted = self._submitted.setdefault(key, {})
        pending_values: dict[UUID, tuple[object, ...]] = {}
        for record in batch:
            values = _row_values(record)
            earlier = pending_values.get(record.record_id, submitted.get(record.record_id))
            if earlier is not None and earlier != values:
                raise sqlite3.IntegrityError(
                    f"conflicting pending audit record: {record.record_id}"
                )
            pending_values[record.record_id] = values
        submitted.update(pending_values)
        for record in batch:
            self._last_enqueued[key] = max(self._last_enqueued.get(key, 0),
                                           record.runtime_sequence)
        for attempt in range(1, self.profile.max_attempts + 1):
            try:
                new_records, duplicates = self._append_transaction(batch)
                for record in batch:
                    if submitted.get(record.record_id) == pending_values[record.record_id]:
                        submitted.pop(record.record_id)
                watermark = self._contiguous_watermark(first.session_id, first.generation)
                return AppendReceipt(first.session_id, first.generation, len(batch),
                                     new_records, duplicates, watermark)
            except sqlite3.OperationalError as exc:
                code = getattr(exc, "sqlite_errorcode", None)
                if code is None or code & 0xff not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) \
                        or attempt >= self.profile.max_attempts:
                    raise
                self._wait(self.profile.busy_backoff_ms * attempt)
        raise AssertionError("unreachable SQLite retry state")

    def _append_transaction(self, batch: Sequence[AuditRecord]) -> tuple[int, int]:
        connection = self._connection
        new_records = duplicates = 0
        try:
            connection.execute("BEGIN IMMEDIATE")
            for record in batch:
                values = _row_values(record)
                try:
                    connection.execute(
                        "INSERT INTO audit_records (" + ",".join(_IMMUTABLE_COLUMNS) +
                        ",recorded_at_monotonic_ns,recorded_at_utc) VALUES (" +
                        ",".join("?" for _ in range(len(values) + 2)) + ")",
                        values + (record.recorded_at_monotonic_ns, record.recorded_at_utc),
                    )
                    new_records += 1
                except sqlite3.IntegrityError as exc:
                    if exc.sqlite_errorcode not in (
                        sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY,
                        sqlite3.SQLITE_CONSTRAINT_UNIQUE,
                    ):
                        raise
                    rows = connection.execute(
                        "SELECT * FROM audit_records WHERE record_id=? OR "
                        "(session_id=? AND generation=? AND runtime_sequence=?)",
                        (str(record.record_id), str(record.session_id), record.generation,
                         record.runtime_sequence),
                    ).fetchall()
                    if len(rows) != 1 or tuple(rows[0][name] for name in _IMMUTABLE_COLUMNS) != values:
                        raise sqlite3.IntegrityError(
                            f"conflicting audit record ID or runtime sequence: {record.record_id}"
                        ) from None
                    duplicates += 1
            connection.execute("COMMIT")
            return new_records, duplicates
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    def _contiguous_watermark(self, session_id: SessionId, generation: int) -> int:
        expected = 1
        for row in self._connection.execute(
            "SELECT runtime_sequence FROM audit_records WHERE session_id=? AND generation=? "
            "ORDER BY runtime_sequence", (str(session_id), generation),
        ):
            if row[0] != expected:
                break
            expected += 1
        return expected - 1

    def operational_state(self, session_id: SessionId, generation: int) -> OperationalState:
        self._require_open()
        key = (str(session_id), generation)
        row = self._connection.execute(
            "SELECT MAX(runtime_sequence) FROM audit_records WHERE session_id=? AND generation=?",
            key,
        ).fetchone()
        durable_max = row[0] or 0
        return OperationalState(
            max(durable_max, self._last_enqueued.get(key, 0)),
            self._contiguous_watermark(session_id, generation),
            len(self._submitted.get(key, {})),
            self._submission_history_verified,
        )

    def read_raw_session(self, session_id: SessionId, generation: int,
                         cutoff_runtime_sequence: int | None = None) -> tuple[sqlite3.Row, ...]:
        """Return fixed columns verbatim so recovery can inspect malformed rows."""
        self._require_open()
        if cutoff_runtime_sequence is not None and (type(cutoff_runtime_sequence) is not int
                                                    or cutoff_runtime_sequence < 0):
            raise ValueError("cutoff_runtime_sequence must be non-negative")
        sql = "SELECT * FROM audit_records WHERE session_id=? AND generation=?"
        params: tuple[object, ...] = (str(session_id), generation)
        if cutoff_runtime_sequence is not None:
            sql += " AND runtime_sequence<=?"
            params += (cutoff_runtime_sequence,)
        sql += " ORDER BY runtime_sequence"
        return tuple(self._connection.execute(sql, params))

    def read_session(self, session_id: SessionId, generation: int,
                     cutoff_runtime_sequence: int | None = None) -> tuple[AuditRecord, ...]:
        return tuple(_row_to_record(row) for row in self.read_raw_session(
            session_id, generation, cutoff_runtime_sequence))

    def list_session_keys(self) -> tuple[tuple[str, int], ...]:
        """Include manifest-only sessions for recovery without decoding Audit rows."""
        self._require_open()
        return tuple((row[0], row[1]) for row in self._connection.execute(
            "SELECT session_id,generation FROM audit_records UNION "
            "SELECT session_id,generation FROM sessions ORDER BY session_id,generation"
        ))

    def get_command_result(self, session_id: SessionId, generation: int,
                           command_id: str) -> object | None:
        self._require_open()
        row = self._connection.execute(
            "SELECT result_json FROM processed_commands WHERE session_id=? "
            "AND generation=? AND command_id=?", (str(session_id), generation, command_id),
        ).fetchone()
        return None if row is None else _parse_canonical_json(row[0])

    def close(self) -> None:
        if self._closed:
            return
        if threading.get_ident() != self._owner_thread:
            raise RuntimeError("SQLite audit store must be closed by its owner thread")
        self._connection.close()
        if self._lock_handle is not None:
            try:
                _unlock_file(self._lock_handle)
            finally:
                self._lock_handle.close()
                with _WRITERS_LOCK:
                    _WRITERS.discard(self.path)
        self._closed = True

    def __enter__(self) -> "SQLiteAuditStore":
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback) -> None:
        self.close()
