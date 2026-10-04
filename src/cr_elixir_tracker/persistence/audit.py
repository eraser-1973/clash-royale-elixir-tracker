"""Immutable, checksummed audit envelope and canonical JSON boundary."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
from hashlib import sha256
from time import monotonic_ns
from types import MappingProxyType
from uuid import UUID, uuid4

from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.config.validation import (
    validate_card_catalog, validate_game_rules, validate_time_sync_config,
)


AUDIT_SCHEMA_VERSION = 1
REQUIRED_CONFIG_KINDS = frozenset((
    "game_rules", "card_catalog", "vision", "confidence_policy", "time_sync",
    "durability_profile", "target_metrics",
))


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


def content_hash(value: object) -> str:
    return sha256(canonical_json_bytes(value)).hexdigest()


def _digest(value: object, name: str) -> None:
    if type(value) is not str or len(value) != 64 or any(
        character not in "0123456789abcdef" for character in value
    ):
        raise ValueError(f"{name} must be lowercase SHA-256 hex")


@dataclass(frozen=True, slots=True)
class FrozenConfigBundle:
    schema_version: int
    canonical_bodies: Mapping[str, Mapping[str, object]]
    content_hashes: Mapping[str, str]
    resource_manifest: Mapping[str, object]
    resource_manifest_hash: str

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("unsupported frozen bundle schema version")
        bodies = _snapshot_json(self.canonical_bodies)
        hashes = _snapshot_json(self.content_hashes)
        resources = _snapshot_json(self.resource_manifest)
        if not isinstance(bodies, Mapping) or not isinstance(hashes, Mapping):
            raise TypeError("frozen config bodies and hashes must be mappings")
        if not isinstance(resources, Mapping):
            raise TypeError("resource manifest must be a mapping")
        if not REQUIRED_CONFIG_KINDS <= bodies.keys() or bodies.keys() != hashes.keys():
            raise ValueError("frozen config kinds or hashes are missing")
        for name, body in bodies.items():
            if (not isinstance(body, Mapping) or type(body.get("schema_version")) is not int
                    or body.get("schema_version") != 1):
                raise ValueError(f"{name} must have supported schema_version")
            if type(body.get("config_version")) is not str or not body["config_version"]:
                raise ValueError(f"{name} must have config_version")
            _digest(hashes[name], f"{name} hash")
            if content_hash(body) != hashes[name]:
                raise ValueError(f"{name} hash/body mismatch")
            _reject_absolute_paths(body)
        if (type(resources.get("schema_version")) is not int
                or resources.get("schema_version") != 1
                or type(resources.get("config_version")) is not str
                or not resources.get("config_version")):
            raise ValueError("resource manifest needs schema and config versions")
        _reject_absolute_paths(resources)
        _digest(self.resource_manifest_hash, "resource manifest hash")
        if content_hash(resources) != self.resource_manifest_hash:
            raise ValueError("resource manifest hash/body mismatch")
        if bodies["vision"].get("resource_manifest_ref") != "sha256:" + self.resource_manifest_hash:
            raise ValueError("vision resource manifest ref mismatch")
        validate_game_rules(_plain_json(bodies["game_rules"]))
        validate_card_catalog(_plain_json(bodies["card_catalog"]))
        validate_time_sync_config(_plain_json(bodies["time_sync"]))
        object.__setattr__(self, "canonical_bodies", bodies)
        object.__setattr__(self, "content_hashes", hashes)
        object.__setattr__(self, "resource_manifest", resources)


def _reject_absolute_paths(value: object) -> None:
    if isinstance(value, Mapping):
        for child in value.values():
            _reject_absolute_paths(child)
    elif type(value) in (tuple, list):
        for child in value:
            _reject_absolute_paths(child)
    elif type(value) is str:
        if value.startswith(("/", "\\")) or (len(value) > 1 and value[1] == ":"):
            raise ValueError("frozen config cannot contain an absolute development path")


@dataclass(frozen=True, slots=True)
class SessionManifest:
    session_id: SessionId
    generation: int
    frozen_config_bundle: FrozenConfigBundle
    durability_profile: object

    def __post_init__(self) -> None:
        if type(self.session_id) is not SessionId:
            raise TypeError("session_id must be SessionId")
        _positive_integer(self.generation, "generation")
        if type(self.frozen_config_bundle) is not FrozenConfigBundle:
            raise TypeError("frozen_config_bundle must be FrozenConfigBundle")

    @property
    def config_hashes(self) -> Mapping[str, str]:
        return self.frozen_config_bundle.content_hashes


@dataclass(frozen=True, slots=True)
class SessionEndManifest:
    session_id: SessionId
    generation: int
    audit_cutoff_runtime_sequence: int
    is_complete: bool
    capture_gaps: tuple[str, ...]
    incomplete_live_observation: bool
    final_enqueued_runtime_sequence: int = 0
    final_committed_runtime_sequence: int = 0
    critical_backlog_count: int = 0
    submission_history_verified: bool = False
    clean_shutdown_verified: bool = False
    durability_profile_name: str | None = None
    config_hashes: Mapping[str, str] | None = None
    frozen_config_bundle_ref: str | None = None

    def __post_init__(self) -> None:
        if type(self.session_id) is not SessionId:
            raise TypeError("session_id must be SessionId")
        _positive_integer(self.generation, "generation")
        _nonnegative_integer(self.audit_cutoff_runtime_sequence, "audit cutoff")
        if type(self.is_complete) is not bool or type(self.incomplete_live_observation) is not bool:
            raise TypeError("session end completeness must be boolean")
        if type(self.capture_gaps) is not tuple or any(
            type(gap) is not str or not gap for gap in self.capture_gaps
        ):
            raise ValueError("capture_gaps must be a tuple of non-empty strings")
        for name in ("final_enqueued_runtime_sequence", "final_committed_runtime_sequence",
                     "critical_backlog_count"):
            _nonnegative_integer(getattr(self, name), name)
        if self.durability_profile_name is not None:
            _text(self.durability_profile_name, "durability_profile_name")
        if self.frozen_config_bundle_ref is not None:
            _digest(self.frozen_config_bundle_ref, "frozen config bundle ref")
        if self.config_hashes is not None:
            if not isinstance(self.config_hashes, Mapping):
                raise TypeError("config_hashes must be a mapping")
            for kind, digest in self.config_hashes.items():
                _text(kind, "config kind")
                _digest(digest, f"{kind} config hash")
            object.__setattr__(self, "config_hashes", MappingProxyType(dict(self.config_hashes)))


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
