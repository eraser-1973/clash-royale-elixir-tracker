"""Single-writer SQLite audit store with immutable, ordered records."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields, replace
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from uuid import UUID

from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.application.session_facts import CommandIntentFact, CommandCompletedFact
from cr_elixir_tracker.persistence.assets import AssetReference
from cr_elixir_tracker.persistence.audit import (
    AuditRecord, FrozenConfigBundle, SessionManifest, SessionEndManifest,
    canonical_json_bytes, content_hash, _digest,
)


DATABASE_SCHEMA_VERSION = 2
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
        if (type(self.schema_version) is not int or self.schema_version != 1
                or type(self.database_schema_version) is not int
                or self.database_schema_version != DATABASE_SCHEMA_VERSION):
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


class IncompleteCommandError(RuntimeError):
    """Audit contains scoped command evidence but no verified completed result."""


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


def _profile_body(profile: DurabilityProfile) -> dict[str, object]:
    body = {field.name: getattr(profile, field.name) for field in fields(DurabilityProfile)}
    body["config_version"] = profile.name
    return body


def _profile_from_body(body: object) -> DurabilityProfile:
    if not isinstance(body, dict):
        raise ValueError("persisted durability profile must be a JSON object")
    names = {field.name for field in fields(DurabilityProfile)}
    if set(body) != names | {"config_version"} or body["config_version"] != body["name"]:
        raise ValueError("persisted durability profile fields mismatch")
    return DurabilityProfile(**{name: body[name] for name in names})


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
                 wait: Callable[[int], None] | None = None) -> None:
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
        self._verified_submission_sessions: set[tuple[str, int]] = set()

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
            connection = sqlite3.connect(path, timeout=profile.busy_timeout_ms / 1000,
                                         isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={profile.busy_timeout_ms}")
            mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if mode.lower() != "wal":
                raise sqlite3.OperationalError("SQLite WAL mode unavailable")
            connection.execute(f"PRAGMA synchronous={profile.synchronous}")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, profile.database_schema_version):
                raise ValueError(f"unsupported database schema version: {version}")
            if version == 0:
                cls._create_schema(connection, profile.database_schema_version)
            elif version == 1:
                cls._migrate_schema_1(connection)
            return cls(path, connection, profile, readonly=False, lock_handle=handle, wait=wait)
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
            CREATE TABLE session_ends (
                session_id TEXT NOT NULL,
                generation INTEGER NOT NULL,
                schema_version INTEGER NOT NULL,
                end_json TEXT NOT NULL,
                PRIMARY KEY(session_id, generation)
            );
            CREATE TABLE session_end_invalidations (
                session_id TEXT NOT NULL,
                generation INTEGER NOT NULL,
                first_submitted_runtime_sequence INTEGER NOT NULL,
                PRIMARY KEY(session_id, generation)
            );
        """)
        try:
            connection.execute(f"PRAGMA user_version={version}")
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    @staticmethod
    def _migrate_schema_1(connection: sqlite3.Connection) -> None:
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""CREATE TABLE session_ends (
                session_id TEXT NOT NULL, generation INTEGER NOT NULL,
                schema_version INTEGER NOT NULL, end_json TEXT NOT NULL,
                PRIMARY KEY(session_id, generation))""")
            connection.execute("""CREATE TABLE session_end_invalidations (
                session_id TEXT NOT NULL, generation INTEGER NOT NULL,
                first_submitted_runtime_sequence INTEGER NOT NULL,
                PRIMARY KEY(session_id, generation))""")
            connection.execute(f"PRAGMA user_version={DATABASE_SCHEMA_VERSION}")
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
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

    def begin_session(self, manifest: SessionManifest) -> SessionManifest:
        """Atomically freeze exact config bodies and the active SQLite policy."""
        self._require_writer()
        if type(manifest) is not SessionManifest:
            raise TypeError("manifest must be SessionManifest")
        if manifest.durability_profile != self.profile:
            raise ValueError("session durability profile differs from writer profile")
        bundle = manifest.frozen_config_bundle
        if dict(bundle.canonical_bodies["durability_profile"]) != _profile_body(self.profile):
            raise ValueError("frozen durability profile body differs from active profile")
        document = {
            "schema_version": 1,
            "session_id": str(manifest.session_id), "generation": manifest.generation,
            "config_hashes": bundle.content_hashes,
            "resource_manifest_hash": bundle.resource_manifest_hash,
            "bundle_hash": content_hash({
                "schema_version": bundle.schema_version,
                "content_hashes": bundle.content_hashes,
                "resource_manifest_hash": bundle.resource_manifest_hash,
            }),
            "durability_profile_hash": bundle.content_hashes["durability_profile"],
        }
        serialized = _canonical_text(document)
        key = (str(manifest.session_id), manifest.generation)
        connection = self._connection
        fresh_history = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT manifest_json FROM sessions WHERE session_id=? AND generation=?", key,
            ).fetchone()
            if existing is not None:
                if existing[0] != serialized:
                    raise sqlite3.IntegrityError("conflicting immutable session manifest")
                self.load_session_manifest(manifest.session_id, manifest.generation)
            else:
                # A new manifest must not bless orphan Audit recovered from an
                # earlier process. Only a fresh session's submissions are known.
                fresh_history = connection.execute(
                    "SELECT 1 FROM audit_records WHERE session_id=? AND generation=? LIMIT 1",
                    key,
                ).fetchone() is None
                snapshots = [(name, body, bundle.content_hashes[name])
                             for name, body in bundle.canonical_bodies.items()]
                snapshots.append(("resource_manifest", bundle.resource_manifest,
                                  bundle.resource_manifest_hash))
                for name, body, digest in snapshots:
                    raw = _canonical_text(body)
                    if content_hash(body) != digest:
                        raise ValueError(f"{name} hash/body mismatch")
                    row = connection.execute(
                        "SELECT canonical_json FROM config_snapshots WHERE content_hash=?",
                        (digest,),
                    ).fetchone()
                    if row is not None and row[0] != raw:
                        raise sqlite3.IntegrityError(f"stored {name} hash/body mismatch")
                    if row is None:
                        connection.execute(
                            "INSERT INTO config_snapshots VALUES (?,?,?)", (digest, 1, raw),
                        )
                connection.execute(
                    "INSERT INTO sessions VALUES (?,?,?,?)", (*key, 1, serialized),
                )
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        if fresh_history:
            self._verified_submission_sessions.add(key)
        return manifest

    def _load_snapshot(self, digest: str) -> dict[str, object]:
        _digest(digest, "config snapshot hash")
        row = self._connection.execute(
            "SELECT schema_version,canonical_json FROM config_snapshots WHERE content_hash=?",
            (digest,),
        ).fetchone()
        if row is None or row[0] != 1:
            raise sqlite3.IntegrityError(f"missing or unsupported config snapshot: {digest}")
        body = _parse_canonical_json(row[1])
        if not isinstance(body, dict) or content_hash(body) != digest:
            raise sqlite3.IntegrityError(f"config snapshot hash mismatch: {digest}")
        return body

    def load_session_manifest(self, session_id: SessionId,
                              generation: int) -> SessionManifest | None:
        self._require_open()
        row = self._connection.execute(
            "SELECT schema_version,manifest_json FROM sessions WHERE session_id=? AND generation=?",
            (str(session_id), generation),
        ).fetchone()
        if row is None:
            return None
        if row[0] != 1:
            raise ValueError("unsupported session manifest schema")
        document = _parse_canonical_json(row[1])
        if (not isinstance(document, dict) or type(document.get("schema_version")) is not int
                or document["schema_version"] != 1):
            raise ValueError("unsupported session manifest schema")
        if document["session_id"] != str(session_id) or document["generation"] != generation:
            raise sqlite3.IntegrityError("session manifest identity mismatch")
        hashes = document["config_hashes"]
        if not isinstance(hashes, dict):
            raise ValueError("invalid session manifest config hashes")
        for name, digest in hashes.items():
            _digest(digest, f"{name} config hash")
        for name in ("resource_manifest_hash", "bundle_hash", "durability_profile_hash"):
            _digest(document[name], name)
        resources = self._load_snapshot(document["resource_manifest_hash"])
        bodies = {name: self._load_snapshot(digest) for name, digest in hashes.items()}
        bundle = FrozenConfigBundle(1, bodies, hashes, resources,
                                    document["resource_manifest_hash"])
        expected = content_hash({
            "schema_version": 1, "content_hashes": hashes,
            "resource_manifest_hash": bundle.resource_manifest_hash,
        })
        if document["bundle_hash"] != expected or document["durability_profile_hash"] != hashes["durability_profile"]:
            raise sqlite3.IntegrityError("session bundle hash mismatch")
        profile = _profile_from_body(bodies["durability_profile"])
        return SessionManifest(session_id, generation, bundle, profile)

    def load_frozen_config(self, session_id: SessionId, generation: int,
                           kind: str) -> object:
        manifest = self.load_session_manifest(session_id, generation)
        if manifest is None:
            raise KeyError("unknown session")
        if kind == "resource_manifest":
            return manifest.frozen_config_bundle.resource_manifest
        return manifest.frozen_config_bundle.canonical_bodies[kind]

    def end_session(self, end: SessionEndManifest) -> SessionEndManifest:
        """Persist match-end cutoff and observed durability without closing Audit."""
        self._require_writer()
        if type(end) is not SessionEndManifest:
            raise TypeError("end must be SessionEndManifest")
        manifest = self.load_session_manifest(end.session_id, end.generation)
        if manifest is None:
            raise ValueError("session has not begun")
        bundle = manifest.frozen_config_bundle
        bundle_ref = content_hash({
            "schema_version": bundle.schema_version,
            "content_hashes": bundle.content_hashes,
            "resource_manifest_hash": bundle.resource_manifest_hash,
        })
        if (end.durability_profile_name not in (None, manifest.durability_profile.name)
                or end.config_hashes is not None and end.config_hashes != manifest.config_hashes
                or end.frozen_config_bundle_ref not in (None, bundle_ref)):
            raise ValueError("Session End profile or config refs mismatch frozen session")
        key = (str(end.session_id), end.generation)
        request = {
            "audit_cutoff_runtime_sequence": end.audit_cutoff_runtime_sequence,
            "is_complete": end.is_complete, "capture_gaps": end.capture_gaps,
            "incomplete_live_observation": end.incomplete_live_observation,
        }
        prior = self._connection.execute(
            "SELECT end_json FROM session_ends WHERE session_id=? AND generation=?", key,
        ).fetchone()
        if prior is not None:
            if _parse_canonical_json(prior[0]).get("_request") != json.loads(_canonical_text(request)):
                raise sqlite3.IntegrityError("conflicting immutable session end")
            return self.load_session_end(end.session_id, end.generation)
        state = self.operational_state(end.session_id, end.generation)
        if end.audit_cutoff_runtime_sequence > state.last_committed_runtime_sequence:
            raise ValueError("audit cutoff exceeds durable contiguous watermark")
        incomplete = end.incomplete_live_observation or bool(end.capture_gaps)
        clean = (state.submission_history_verified and state.critical_backlog_count == 0
                 and state.last_enqueued_runtime_sequence == state.last_committed_runtime_sequence
                 and end.audit_cutoff_runtime_sequence == state.last_committed_runtime_sequence)
        persisted = replace(
            end, is_complete=end.is_complete and not incomplete and clean,
            incomplete_live_observation=incomplete,
            final_enqueued_runtime_sequence=state.last_enqueued_runtime_sequence,
            final_committed_runtime_sequence=state.last_committed_runtime_sequence,
            critical_backlog_count=state.critical_backlog_count,
            submission_history_verified=state.submission_history_verified,
            clean_shutdown_verified=clean,
            durability_profile_name=manifest.durability_profile.name,
            config_hashes=manifest.config_hashes,
            frozen_config_bundle_ref=bundle_ref,
        )
        data = _canonical_text({**{field.name: (str(getattr(persisted, field.name))
                                   if field.name == "session_id" else getattr(persisted, field.name))
                                   for field in fields(SessionEndManifest)}, "_request": request,
                                "schema_version": 1})
        connection = self._connection
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT end_json FROM session_ends WHERE session_id=? AND generation=?", key,
            ).fetchone()
            if existing is not None:
                if existing[0] != data:
                    raise sqlite3.IntegrityError("conflicting immutable session end")
            else:
                connection.execute("INSERT INTO session_ends VALUES (?,?,?,?)",
                                   (*key, 1, data))
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        return persisted

    def load_session_end(self, session_id: SessionId,
                         generation: int) -> SessionEndManifest | None:
        self._require_open()
        row = self._connection.execute(
            "SELECT schema_version,end_json FROM session_ends WHERE session_id=? AND generation=?",
            (str(session_id), generation),
        ).fetchone()
        if row is None:
            return None
        if row[0] != 1:
            raise ValueError("unsupported session end schema")
        body = _parse_canonical_json(row[1])
        if (not isinstance(body, dict) or type(body.get("schema_version")) is not int
                or body["schema_version"] != 1):
            raise ValueError("unsupported session end schema")
        body.pop("schema_version")
        body.pop("_request", None)
        if body["session_id"] != str(session_id) or body["generation"] != generation:
            raise sqlite3.IntegrityError("session end identity mismatch")
        body["session_id"] = session_id
        body["capture_gaps"] = tuple(body["capture_gaps"])
        end = SessionEndManifest(**body)
        manifest = self.load_session_manifest(session_id, generation)
        if manifest is None:
            raise sqlite3.IntegrityError("End references missing Session manifest")
        bundle = manifest.frozen_config_bundle
        bundle_ref = content_hash({
            "schema_version": bundle.schema_version,
            "content_hashes": bundle.content_hashes,
            "resource_manifest_hash": bundle.resource_manifest_hash,
        })
        if (end.durability_profile_name != manifest.durability_profile.name
                or end.config_hashes != manifest.config_hashes
                or end.frozen_config_bundle_ref != bundle_ref):
            raise sqlite3.IntegrityError("End profile or config refs mismatch frozen Session")
        return end

    def session_shutdown_verified(self, session_id: SessionId, generation: int) -> bool:
        """Stored shutdown evidence is stale after any post-End Audit append."""
        end = self.load_session_end(session_id, generation)
        if end is None or not end.clean_shutdown_verified or not end.submission_history_verified:
            return False
        if self._connection.execute(
            "SELECT 1 FROM session_end_invalidations WHERE session_id=? AND generation=?",
            (str(session_id), generation),
        ).fetchone() is not None:
            return False
        state = self.operational_state(session_id, generation)
        return (state.last_committed_runtime_sequence == end.audit_cutoff_runtime_sequence
                and state.last_enqueued_runtime_sequence == end.final_enqueued_runtime_sequence
                and state.critical_backlog_count == 0)

    def append(self, batch: Sequence[AuditRecord]) -> AppendReceipt:
        self._require_writer()
        batch = tuple(batch)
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
                # Account for accepted immutable intent before any fallible I/O.
                # Its watermark/backlog already revokes in-process clean status;
                # only a successful invalidation write supplies crash evidence.
                self._record_post_end_submission(batch)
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

    def _record_post_end_submission(self, batch: Sequence[AuditRecord]) -> None:
        first = batch[0]
        key = (str(first.session_id), first.generation)
        row = self._connection.execute(
            "SELECT end_json FROM session_ends WHERE session_id=? AND generation=?", key,
        ).fetchone()
        if row is None:
            return
        end_document = _parse_canonical_json(row[0])
        if type(end_document.get("schema_version")) is not int or end_document["schema_version"] != 1:
            raise ValueError("unsupported session end schema")
        cutoff = end_document["audit_cutoff_runtime_sequence"]
        later = [record.runtime_sequence for record in batch
                 if record.runtime_sequence > cutoff]
        if later:
            # Committed separately: an Audit batch failure still leaves verifiable
            # evidence that the prior clean-shutdown observation became stale.
            self._connection.execute(
                "INSERT OR IGNORE INTO session_end_invalidations VALUES (?,?,?)",
                (*key, min(later)),
            )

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
            key in self._verified_submission_sessions,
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

    def register_assets(self, references: Sequence[AssetReference]) -> None:
        """Register verified content-addressed metadata without overwriting it."""
        self._require_writer()
        rows = []
        for reference in references:
            if type(reference) is not AssetReference:
                raise TypeError("Expected an AssetReference.")
            digest = reference.sha256
            _digest(digest, "asset SHA256")
            if (reference.relative_path != f"{digest[:2]}/{digest[2:4]}/{digest}"
                    or type(reference.byte_length) is not int or reference.byte_length < 0
                    or type(reference.media_type) is not str or not reference.media_type):
                raise ValueError("Invalid asset manifest reference.")
            rows.append((digest, 1, reference.relative_path, reference.byte_length, reference.media_type))
        if not rows:
            return

        connection = self._connection
        try:
            connection.execute("BEGIN IMMEDIATE")
            for row in rows:
                existing = connection.execute(
                    "SELECT * FROM asset_manifests WHERE content_hash=?", (row[0],),
                ).fetchone()
                if existing is None:
                    connection.execute("INSERT INTO asset_manifests VALUES (?,?,?,?,?)", row)
                elif tuple(existing) != row:
                    raise sqlite3.IntegrityError("Conflicting immutable asset manifest.")
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    def read_raw_asset_manifests(self) -> tuple[sqlite3.Row, ...]:
        """Expose immutable asset metadata to read-only recovery inspection."""
        self._require_open()
        return tuple(self._connection.execute(
            "SELECT * FROM asset_manifests ORDER BY content_hash"
        ))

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
                           command_id: str, *,
                           cutoff_runtime_sequence: int | None = None) -> object | None:
        """Return a scoped Audit-backed result, cross-checking any derived cache."""
        self._require_open()
        row = self._connection.execute(
            "SELECT schema_version,result_json FROM processed_commands WHERE session_id=? "
            "AND generation=? AND command_id=?", (str(session_id), generation, command_id),
        ).fetchone()
        if row is None:
            records = self._read_command_records(session_id, generation, command_id,
                                                 cutoff_runtime_sequence)
            if not records:
                return None
            completions = [record for record in records
                           if record.record_type == "CommandCompletedFact"]
            if len(completions) == 1:
                return self._verified_command_completion(
                    session_id, generation, command_id, completions[0].record_id,
                    cutoff_runtime_sequence=cutoff_runtime_sequence)
            if len(completions) > 1:
                raise sqlite3.IntegrityError("multiple command completion Audit records")
            raise IncompleteCommandError(f"command {command_id} is incomplete in Audit")
        if row[0] != 1:
            raise ValueError(f"unsupported processed-command schema version: {row[0]}")
        cached = _parse_canonical_json(row[1])
        if not isinstance(cached, dict) or set(cached) != {"completion_record_id", "result"}:
            raise sqlite3.IntegrityError("invalid derived command cache")
        result = self._verified_command_completion(
            session_id, generation, command_id, UUID(cached["completion_record_id"]),
            cutoff_runtime_sequence=cutoff_runtime_sequence)
        if result != cached["result"]:
            raise sqlite3.IntegrityError("derived command result differs from Audit")
        return result

    def _read_command_records(self, session_id: SessionId, generation: int, command_id: str,
                               cutoff_runtime_sequence: int | None) -> tuple[AuditRecord, ...]:
        if cutoff_runtime_sequence is not None and (type(cutoff_runtime_sequence) is not int
                                                    or cutoff_runtime_sequence < 0):
            raise ValueError("cutoff_runtime_sequence must be non-negative")
        sql = ("SELECT * FROM audit_records WHERE session_id=? AND generation=? "
               "AND source_command_id=?")
        params: tuple[object, ...] = (str(session_id), generation, command_id)
        if cutoff_runtime_sequence is not None:
            sql += " AND runtime_sequence<=?"
            params += (cutoff_runtime_sequence,)
        sql += " ORDER BY runtime_sequence"
        return tuple(_row_to_record(row) for row in self._connection.execute(sql, params))

    def _verified_command_completion(self, session_id: SessionId, generation: int,
                                     command_id: str, completion_record_id: UUID, *,
                                     cutoff_runtime_sequence: int | None = None) -> object:
        """Audit alone supplies command intent, all generated rows, and result."""
        from cr_elixir_tracker.persistence.codec import build_default_codec

        records = self._read_command_records(session_id, generation, command_id,
                                             cutoff_runtime_sequence)
        codec = build_default_codec()
        intents = [record for record in records if record.record_type == "CommandIntentFact"]
        completions = [record for record in records if record.record_type == "CommandCompletedFact"]
        if len(intents) != 1 or len(completions) != 1 or completions[0].record_id != completion_record_id:
            raise sqlite3.IntegrityError("command intent/completion Audit provenance mismatch")
        intent = codec.decode(intents[0].record_type, intents[0].payload_schema_version,
                              intents[0].payload)
        completion = codec.decode(completions[0].record_type,
                                  completions[0].payload_schema_version,
                                  completions[0].payload)
        if type(intent) is not CommandIntentFact or type(completion) is not CommandCompletedFact:
            raise sqlite3.IntegrityError("invalid command marker type")
        for record, fact in ((intents[0], intent), (completions[0], completion)):
            if (fact.session_id != record.session_id or fact.generation != record.generation
                    or fact.runtime_sequence != record.runtime_sequence
                    or fact.occurred_monotonic_ns != record.occurred_monotonic_ns
                    or fact.correlation_id != record.correlation_id
                    or fact.command_id != record.source_command_id):
                raise sqlite3.IntegrityError("command marker payload/envelope mismatch")
        correlation = completion.correlation_id
        if (intent.command_id != command_id or completion.command_id != command_id
                or intent.correlation_id != correlation
                or tuple(intent.expected_generated_record_ids) != tuple(completion.generated_record_ids)
                or intents[0].runtime_sequence >= completions[0].runtime_sequence):
            raise sqlite3.IntegrityError("command intent/completion mismatch")
        generated = [record for record in records if record not in intents + completions]
        actual_ids = {record.record_id for record in generated}
        expected_ids = set(intent.expected_generated_record_ids)
        if actual_ids != expected_ids or len(generated) != len(expected_ids):
            raise sqlite3.IntegrityError("generated command Audit records missing or unexpected")
        if tuple(record.record_id for record in generated) != intent.expected_generated_record_ids:
            raise sqlite3.IntegrityError("generated command Audit record order mismatch")
        if any(record.correlation_id != correlation for record in records) or any(
            not intents[0].runtime_sequence < record.runtime_sequence < completions[0].runtime_sequence
            for record in generated
        ):
            raise sqlite3.IntegrityError("command source/correlation/order mismatch")
        return json.loads(_canonical_text(completion.result))

    def record_command_result(self, session_id: SessionId, generation: int,
                              command_id: str, completion_record_id: UUID) -> object:
        """Cache a completed Audit command; completion ID excludes generated IDs."""
        self._require_writer()
        if type(command_id) is not str or not command_id:
            raise ValueError("command_id must be non-empty")
        if type(completion_record_id) is not UUID:
            raise TypeError("completion_record_id must be UUID")
        result = self._verified_command_completion(session_id, generation, command_id,
                                                   completion_record_id)
        cached = _canonical_text({"completion_record_id": str(completion_record_id),
                                  "result": result})
        key = (str(session_id), generation, command_id)
        connection = self._connection
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT schema_version,result_json FROM processed_commands WHERE session_id=? AND generation=? "
                "AND command_id=?", key,
            ).fetchone()
            if existing is not None:
                if existing[0] != 1:
                    raise ValueError(f"unsupported processed-command schema version: {existing[0]}")
                if existing[1] != cached:
                    raise sqlite3.IntegrityError("conflicting immutable command result")
            else:
                connection.execute("INSERT INTO processed_commands VALUES (?,?,?,?,?)",
                                   (*key, 1, cached))
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        return result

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
