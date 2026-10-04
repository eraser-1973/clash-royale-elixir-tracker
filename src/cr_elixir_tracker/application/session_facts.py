"""Immutable lifecycle facts recorded alongside domain evidence."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from uuid import UUID

from cr_elixir_tracker.domain.clock_facts import ClockModelState
from cr_elixir_tracker.domain.ids import SessionId


def _integer(value: object, name: str, *, positive: bool = False) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer")
    if value < (1 if positive else 0):
        raise ValueError(f"{name} must be {'positive' if positive else 'non-negative'}")


def _text(value: object, name: str, *, optional: bool = False) -> None:
    if optional and value is None:
        return
    if type(value) is not str or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _context(fact: object) -> None:
    if type(fact.session_id) is not SessionId or type(fact.session_id.value) is not UUID:
        raise TypeError("session_id must contain an exact UUID")
    _integer(fact.generation, "generation", positive=True)
    _integer(fact.runtime_sequence, "runtime_sequence", positive=True)
    _integer(fact.occurred_monotonic_ns, "occurred_monotonic_ns")


def _refs(refs: object) -> Mapping[str, str]:
    if not isinstance(refs, Mapping):
        raise TypeError("config_refs must be a mapping")
    copied = {}
    for key, value in refs.items():
        _text(key, "config_refs key")
        _text(value, "config_refs value")
        copied[key] = value
    return MappingProxyType(copied)


def _json_snapshot(value: object) -> object:
    if isinstance(value, Mapping):
        if any(type(key) is not str for key in value):
            raise TypeError("command result keys must be strings")
        return MappingProxyType({key: _json_snapshot(item) for key, item in value.items()})
    if type(value) in (tuple, list):
        return tuple(_json_snapshot(item) for item in value)
    if value is None or type(value) in (bool, int, str):
        return value
    raise TypeError("command result must contain strict JSON values")


def _command_context(fact: object) -> None:
    _context(fact)
    _text(fact.command_id, "command_id")
    if type(fact.correlation_id) is not UUID:
        raise TypeError("correlation_id must be an exact UUID")
    ids = fact.expected_generated_record_ids if isinstance(fact, CommandIntentFact) else fact.generated_record_ids
    if type(ids) is not tuple or any(type(item) is not UUID for item in ids):
        raise ValueError("generated record IDs must be a UUID tuple")
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate generated record ID")


@dataclass(frozen=True, slots=True)
class CommandIntentFact:
    """Audit authority for intended record IDs; absence of completion permits partial recovery."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    occurred_monotonic_ns: int
    command_id: str
    correlation_id: UUID
    expected_generated_record_ids: tuple[UUID, ...]

    def __post_init__(self) -> None:
        _command_context(self)


@dataclass(frozen=True, slots=True)
class CommandCompletedFact:
    """Audit authority for a command result; generated IDs exclude this marker."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    occurred_monotonic_ns: int
    command_id: str
    correlation_id: UUID
    generated_record_ids: tuple[UUID, ...]
    result: Mapping[str, object]

    def __post_init__(self) -> None:
        _command_context(self)
        if not isinstance(self.result, Mapping):
            raise TypeError("command result must be a mapping")
        object.__setattr__(self, "result", _json_snapshot(self.result))


@dataclass(frozen=True, slots=True)
class SessionStartedFact:
    session_id: SessionId
    generation: int
    runtime_sequence: int
    occurred_monotonic_ns: int
    started_at_monotonic_ns: int
    initial_clock_state: ClockModelState
    initial_clock_revision: int
    frozen_config_bundle_ref: str
    config_refs: Mapping[str, str]

    def __post_init__(self) -> None:
        _context(self)
        _integer(self.started_at_monotonic_ns, "started_at_monotonic_ns")
        if self.started_at_monotonic_ns != self.occurred_monotonic_ns:
            raise ValueError("start occurrence must equal start monotonic time")
        if type(self.initial_clock_state) is not ClockModelState:
            raise TypeError("initial_clock_state must be a ClockModelState")
        if self.initial_clock_state.segments[0].monotonic_anchor_ns != self.started_at_monotonic_ns:
            raise ValueError("initial Clock anchor must match session start")
        _integer(self.initial_clock_revision, "initial_clock_revision")
        _text(self.frozen_config_bundle_ref, "frozen_config_bundle_ref")
        object.__setattr__(self, "config_refs", _refs(self.config_refs))


@dataclass(frozen=True, slots=True)
class SessionEndedFact:
    """Match end. Later user edits may append beyond this cutoff."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    occurred_monotonic_ns: int
    audit_cutoff_runtime_sequence: int
    is_complete: bool
    capture_gap_count: int
    final_enqueued_runtime_sequence: int
    final_committed_runtime_sequence: int
    critical_backlog_count: int
    config_refs: Mapping[str, str]

    def __post_init__(self) -> None:
        _context(self)
        for name in ("audit_cutoff_runtime_sequence", "capture_gap_count",
                     "final_enqueued_runtime_sequence", "final_committed_runtime_sequence",
                     "critical_backlog_count"):
            _integer(getattr(self, name), name)
        if type(self.is_complete) is not bool:
            raise TypeError("is_complete must be a boolean")
        if self.audit_cutoff_runtime_sequence < self.runtime_sequence:
            raise ValueError("audit cutoff must include SessionEndedFact")
        if self.final_committed_runtime_sequence > self.final_enqueued_runtime_sequence:
            raise ValueError("committed watermark cannot exceed enqueued watermark")
        object.__setattr__(self, "config_refs", _refs(self.config_refs))


@dataclass(frozen=True, slots=True)
class ReplayCheckpointFact:
    """Optional comparison evidence for the causal prefix before this record."""

    session_id: SessionId
    generation: int
    runtime_sequence: int
    occurred_monotonic_ns: int
    projected_through_runtime_sequence: int
    timeline_hash: str
    clock_hash: str
    timeline_revision: int
    checkpoint_schema_version: int = 1

    def __post_init__(self) -> None:
        _context(self)
        _integer(self.projected_through_runtime_sequence, "projected_through_runtime_sequence")
        _integer(self.timeline_revision, "timeline_revision")
        if self.projected_through_runtime_sequence != self.runtime_sequence - 1:
            raise ValueError("checkpoint must describe the preceding causal prefix")
        if type(self.checkpoint_schema_version) is not int or self.checkpoint_schema_version != 1:
            raise ValueError("unsupported checkpoint schema version")
        for name in ("timeline_hash", "clock_hash"):
            digest = getattr(self, name)
            if type(digest) is not str or len(digest) != 64 or any(
                character not in "0123456789abcdef" for character in digest
            ):
                raise ValueError(f"{name} must be a lowercase SHA-256 digest")


@dataclass(frozen=True, slots=True)
class CaptureGapStartedFact:
    session_id: SessionId
    generation: int
    runtime_sequence: int
    occurred_monotonic_ns: int
    gap_id: UUID
    component: str
    reason_code: str

    def __post_init__(self) -> None:
        _context(self)
        if type(self.gap_id) is not UUID:
            raise TypeError("gap_id must be an exact UUID")
        _text(self.component, "component")
        _text(self.reason_code, "reason_code")


@dataclass(frozen=True, slots=True)
class CaptureGapEndedFact:
    session_id: SessionId
    generation: int
    runtime_sequence: int
    occurred_monotonic_ns: int
    gap_id: UUID
    component: str

    def __post_init__(self) -> None:
        _context(self)
        if type(self.gap_id) is not UUID:
            raise TypeError("gap_id must be an exact UUID")
        _text(self.component, "component")


@dataclass(frozen=True, slots=True)
class WorkerFaultFact:
    session_id: SessionId
    generation: int
    runtime_sequence: int
    occurred_monotonic_ns: int
    fault_id: UUID
    component: str
    reason_code: str
    recoverable: bool
    diagnostic_ref: str | None

    def __post_init__(self) -> None:
        _context(self)
        if type(self.fault_id) is not UUID:
            raise TypeError("fault_id must be an exact UUID")
        _text(self.component, "component")
        _text(self.reason_code, "reason_code")
        if type(self.recoverable) is not bool:
            raise TypeError("recoverable must be a boolean")
        _text(self.diagnostic_ref, "diagnostic_ref", optional=True)
