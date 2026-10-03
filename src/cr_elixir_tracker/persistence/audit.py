"""Immutable, checksummed audit envelope and canonical JSON boundary."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
from time import monotonic_ns
from types import MappingProxyType
from uuid import UUID, uuid4

from cr_elixir_tracker.domain.ids import SessionId


AUDIT_SCHEMA_VERSION = 1


def _snapshot_json(value: object) -> object:
    """Copy JSON data into immutable maps and arrays, rejecting lossy values."""
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            if type(key) is not str:
                raise TypeError("JSON object keys must be strings")
            result[key] = _snapshot_json(item)
        return MappingProxyType(result)
    if type(value) in (list, tuple):
        return tuple(_snapshot_json(item) for item in value)
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is float:
        raise TypeError("float values are not permitted in audit JSON")
    raise TypeError(f"unsupported audit JSON value: {type(value).__name__}")


def _plain_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {key: _plain_json(item) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_plain_json(item) for item in value]
    return value


def canonical_json_bytes(value: object) -> bytes:
    """Encode strict JSON as sorted, compact UTF-8 bytes for stable hashes."""
    snapshot = _snapshot_json(value)
    return json.dumps(
        _plain_json(snapshot), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


def _positive_integer(value: object, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")
    if value <= 0:
        raise ValueError(f"{name} must be positive")


def _nonnegative_integer(value: object, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")
    if value < 0:
        raise ValueError(f"{name} must be non-negative")


def _uuid(value: object, name: str, *, optional: bool = False) -> None:
    if optional and value is None:
        return
    if type(value) is not UUID:
        raise TypeError(f"{name} must be an exact UUID")


def _text(value: object, name: str, *, optional: bool = False) -> None:
    if optional and value is None:
        return
    if type(value) is not str:
        raise TypeError(f"{name} must be a string")
    if not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _utc_text(value: object) -> None:
    _text(value, "recorded_at_utc")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("recorded_at_utc must be a valid UTC timestamp") from exc
    if parsed.utcoffset() != timedelta(0):
        raise ValueError("recorded_at_utc must be UTC")


@dataclass(frozen=True, slots=True)
class AuditRecord:
    """One immutable audit row; checksum omits recording identity and time."""

    schema_version: int
    record_id: UUID
    record_type: str
    session_id: SessionId
    generation: int
    runtime_sequence: int
    occurred_monotonic_ns: int
    recorded_at_monotonic_ns: int
    recorded_at_utc: str
    payload_schema_version: int
    payload: Mapping[str, object]
    config_refs: Mapping[str, str]
    source_command_id: str | None
    causation_record_id: UUID | None
    correlation_id: UUID | None
    producer: str
    checksum: str

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != AUDIT_SCHEMA_VERSION:
            raise ValueError("unsupported audit schema_version")
        _uuid(self.record_id, "record_id")
        _text(self.record_type, "record_type")
        if not isinstance(self.session_id, SessionId):
            raise TypeError("session_id must be a SessionId")
        _uuid(self.session_id.value, "session_id value")
        _positive_integer(self.generation, "generation")
        _positive_integer(self.runtime_sequence, "runtime_sequence")
        _nonnegative_integer(self.occurred_monotonic_ns, "occurred_monotonic_ns")
        _nonnegative_integer(self.recorded_at_monotonic_ns, "recorded_at_monotonic_ns")
        _utc_text(self.recorded_at_utc)
        _positive_integer(self.payload_schema_version, "payload_schema_version")
        if not isinstance(self.payload, Mapping):
            raise TypeError("payload must be a JSON object")
        object.__setattr__(self, "payload", _snapshot_json(self.payload))
        if not isinstance(self.config_refs, Mapping):
            raise TypeError("config_refs must be a mapping")
        for key, value in self.config_refs.items():
            _text(key, "config_refs key")
            _text(value, "config_refs value")
        object.__setattr__(self, "config_refs", MappingProxyType(dict(self.config_refs)))
        _text(self.source_command_id, "source_command_id", optional=True)
        _uuid(self.causation_record_id, "causation_record_id", optional=True)
        _uuid(self.correlation_id, "correlation_id", optional=True)
        _text(self.producer, "producer")
        if type(self.checksum) is not str or len(self.checksum) != 64 or any(
            character not in "0123456789abcdef" for character in self.checksum
        ):
            raise ValueError("checksum must be a lowercase SHA-256 hex digest")

    @classmethod
    def create(
        cls,
        record_type: str,
        session_id: SessionId,
        generation: int,
        runtime_sequence: int,
        occurred_monotonic_ns: int,
        payload: Mapping[str, object],
        config_refs: Mapping[str, str],
        source_command_id: str | None = None,
        *,
        payload_schema_version: int = 1,
        causation_record_id: UUID | None = None,
        correlation_id: UUID | None = None,
        producer: str = "runtime-coordinator",
        record_id: UUID | None = None,
        recorded_at_monotonic_ns: int | None = None,
        recorded_at_utc: str | None = None,
    ) -> "AuditRecord":
        """Create at the persistence boundary; callers may fix metadata for replay tests."""
        record = cls(
            schema_version=AUDIT_SCHEMA_VERSION,
            record_id=uuid4() if record_id is None else record_id,
            record_type=record_type,
            session_id=session_id,
            generation=generation,
            runtime_sequence=runtime_sequence,
            occurred_monotonic_ns=occurred_monotonic_ns,
            recorded_at_monotonic_ns=(
                monotonic_ns() if recorded_at_monotonic_ns is None else recorded_at_monotonic_ns
            ),
            recorded_at_utc=(
                datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                if recorded_at_utc is None else recorded_at_utc
            ),
            payload_schema_version=payload_schema_version,
            payload=payload,
            config_refs=config_refs,
            source_command_id=source_command_id,
            causation_record_id=causation_record_id,
            correlation_id=correlation_id,
            producer=producer,
            checksum="0" * 64,
        )
        object.__setattr__(record, "checksum", record._computed_checksum())
        return record

    def _computed_checksum(self) -> str:
        content = {
            "schema_version": self.schema_version,
            "record_type": self.record_type,
            "session_id": str(self.session_id),
            "generation": self.generation,
            "runtime_sequence": self.runtime_sequence,
            "occurred_monotonic_ns": self.occurred_monotonic_ns,
            "payload_schema_version": self.payload_schema_version,
            "payload": self.payload,
            "config_refs": self.config_refs,
            "source_command_id": self.source_command_id,
            "causation_record_id": (
                str(self.causation_record_id) if self.causation_record_id is not None else None
            ),
            "correlation_id": str(self.correlation_id) if self.correlation_id is not None else None,
            "producer": self.producer,
        }
        return hashlib.sha256(canonical_json_bytes(content)).hexdigest()

    def verify_checksum(self) -> bool:
        """Return whether stored checksum still matches result-affecting content."""
        return self.checksum == self._computed_checksum()
