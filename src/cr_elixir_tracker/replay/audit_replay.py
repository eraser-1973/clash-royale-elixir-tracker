"""Rebuild a committed audit prefix using frozen configuration and saved Clock states."""

from dataclasses import dataclass
import json
import sqlite3

from cr_elixir_tracker.application.session_facts import ReplayCheckpointFact, SessionStartedFact
from cr_elixir_tracker.config.validation import validate_card_catalog, validate_game_rules
from cr_elixir_tracker.domain.cards import CardCatalog
from cr_elixir_tracker.domain.clock_facts import ClockModelState, TimeSyncDecisionFact
from cr_elixir_tracker.domain.elixir import ElixirCalculationResult, calculate_elixir
from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.domain.rules import GameRuleSet
from cr_elixir_tracker.domain.serialization import canonical_clock_hash
from cr_elixir_tracker.domain.timeline import TimelineFact, TimelineProjection, project_timeline
from cr_elixir_tracker.persistence.audit import canonical_json_bytes, content_hash
from cr_elixir_tracker.persistence.codec import build_default_codec
from cr_elixir_tracker.persistence.sqlite_store import SQLiteAuditStore


@dataclass(frozen=True, slots=True)
class ReplayDiagnostic:
    code: str
    detail: str
    runtime_sequence: int | None = None
    fatal: bool = True


class ReplayIntegrityError(ValueError):
    def __init__(self, diagnostic: ReplayDiagnostic):
        self.diagnostics = (diagnostic,)
        super().__init__(f"{diagnostic.code}: {diagnostic.detail}")


def _fail(code: str, detail: str, sequence: int | None = None) -> None:
    raise ReplayIntegrityError(ReplayDiagnostic(code, detail, sequence))


def _validate_prefix_scope(session_id: SessionId, generation: int, cutoff: int) -> None:
    if type(session_id) is not SessionId:
        raise TypeError("session_id must be SessionId")
    if type(generation) is not int or generation <= 0:
        raise ValueError("generation must be positive")
    if type(cutoff) is not int or cutoff <= 0:
        raise ValueError("cutoff_runtime_sequence must be positive")


@dataclass(frozen=True, slots=True)
class ReplayRunSpec:
    session_id: SessionId
    generation: int
    cutoff_runtime_sequence: int
    query_monotonic_ns: int

    def __post_init__(self) -> None:
        _validate_prefix_scope(self.session_id, self.generation, self.cutoff_runtime_sequence)
        if type(self.query_monotonic_ns) is not int or self.query_monotonic_ns < 0:
            raise ValueError("query_monotonic_ns must be non-negative")


@dataclass(frozen=True, slots=True)
class ReplayResult:
    decoded_records: tuple[object, ...]
    clock_state: ClockModelState
    clock_revision: int
    timeline: TimelineProjection
    elixir: ElixirCalculationResult
    query_match_time_ns: int
    timeline_hash: str
    clock_hash: str
    audit_cutoff_runtime_sequence: int
    diagnostics: tuple[ReplayDiagnostic, ...]


@dataclass(frozen=True, slots=True)
class _RestoredPrefix:
    decoded_records: tuple[object, ...]
    clock_state: ClockModelState
    clock_revision: int
    timeline: TimelineProjection
    rules: GameRuleSet
    cards: CardCatalog


class AuditReplay:
    def __init__(self, store: SQLiteAuditStore, cards: CardCatalog | None = None,
                 rules: GameRuleSet | None = None):
        self.store = store
        self.cards = cards
        self.rules = rules
        self.codec = build_default_codec()

    def rebuild(self, spec: ReplayRunSpec) -> ReplayResult:
        if type(spec) is not ReplayRunSpec:
            raise TypeError("spec must be ReplayRunSpec")
        prefix = self._restore_prefix(spec.session_id, spec.generation,
                                      spec.cutoff_runtime_sequence)
        try:
            query_match_time_ns = prefix.clock_state.project(spec.query_monotonic_ns)
            elixir = calculate_elixir(prefix.timeline.view, prefix.rules, prefix.cards,
                                     query_match_time_ns)
        except (ValueError, TypeError) as exc:
            _fail("INVALID_QUERY", str(exc))
        return ReplayResult(
            prefix.decoded_records, prefix.clock_state, prefix.clock_revision,
            prefix.timeline, elixir, query_match_time_ns, prefix.timeline.view.timeline_hash,
            canonical_clock_hash(prefix.clock_state), spec.cutoff_runtime_sequence, (),
        )

    def validate_prefix(self, session_id: SessionId, generation: int,
                        cutoff_runtime_sequence: int) -> None:
        """Verify replay prerequisites and optional checkpoints without a time query."""
        self._restore_prefix(session_id, generation, cutoff_runtime_sequence)

    def _restore_prefix(self, session_id: SessionId, generation: int,
                        cutoff_runtime_sequence: int) -> _RestoredPrefix:
        _validate_prefix_scope(session_id, generation, cutoff_runtime_sequence)
        try:
            manifest = self.store.load_session_manifest(session_id, generation)
        except (ValueError, TypeError, KeyError, sqlite3.IntegrityError) as exc:
            _fail("CONFIG_MISMATCH", str(exc))
        if manifest is None:
            _fail("MISSING_SESSION_MANIFEST", "frozen session manifest is required")
        bundle = manifest.frozen_config_bundle
        try:
            rules = validate_game_rules(json.loads(canonical_json_bytes(
                bundle.canonical_bodies["game_rules"])))
            cards = validate_card_catalog(json.loads(canonical_json_bytes(
                bundle.canonical_bodies["card_catalog"])))
        except (ValueError, TypeError, KeyError) as exc:
            _fail("CONFIG_MISMATCH", str(exc))
        if ((self.rules is not None and self.rules != rules)
                or (self.cards is not None and self.cards != cards)):
            _fail("CONFIG_MISMATCH", "supplied rules/cards differ from frozen session bodies")
        bundle_ref = content_hash({
            "schema_version": bundle.schema_version,
            "content_hashes": bundle.content_hashes,
            "resource_manifest_hash": bundle.resource_manifest_hash,
        })
        try:
            records = self.store.read_session(
                session_id, generation, cutoff_runtime_sequence)
        except sqlite3.IntegrityError as exc:
            if "checksum mismatch" in str(exc):
                _fail("CHECKSUM_MISMATCH", str(exc))
            _fail("INVALID_AUDIT_RECORD", str(exc))
        except (ValueError, TypeError, KeyError) as exc:
            _fail("INVALID_AUDIT_RECORD", str(exc))
        if len(records) != cutoff_runtime_sequence:
            _fail("SEQUENCE_GAP", "committed audit prefix is incomplete")
        decoded: list[object] = []
        timeline_facts: list[object] = []
        projection: TimelineProjection | None = None
        clock_state: ClockModelState | None = None
        clock_revision: int | None = None
        for expected_sequence, record in enumerate(records, 1):
            if record.runtime_sequence != expected_sequence:
                _fail("SEQUENCE_GAP", "runtime sequence is not contiguous", expected_sequence)
            if not record.verify_checksum():
                _fail("CHECKSUM_MISMATCH", "audit checksum differs", expected_sequence)
            if record.config_refs != bundle.content_hashes:
                _fail("CONFIG_MISMATCH", "audit config refs differ from frozen manifest", expected_sequence)
            try:
                fact = self.codec.decode(record.record_type, record.payload_schema_version,
                                         record.payload)
            except (ValueError, TypeError, KeyError) as exc:
                _fail("UNSUPPORTED_SCHEMA", str(exc), expected_sequence)
            for name in ("session_id", "generation", "runtime_sequence",
                         "occurred_monotonic_ns", "source_command_id"):
                if hasattr(fact, name) and getattr(fact, name) != getattr(record, name):
                    _fail("PAYLOAD_ENVELOPE_MISMATCH", name, expected_sequence)
            decoded.append(fact)
            if expected_sequence == 1:
                if type(fact) is not SessionStartedFact:
                    _fail("MISSING_SESSION_START", "first record must start session", 1)
                if fact.config_refs != bundle.content_hashes or fact.frozen_config_bundle_ref != bundle_ref:
                    _fail("CONFIG_MISMATCH", "session start differs from frozen manifest", 1)
                clock_state = fact.initial_clock_state
                clock_revision = fact.initial_clock_revision
            elif type(fact) is SessionStartedFact:
                _fail("DUPLICATE_SESSION_START", "session started twice", expected_sequence)
            elif type(fact) is TimeSyncDecisionFact:
                assert clock_state is not None and clock_revision is not None
                if fact.previous_clock_revision != clock_revision:
                    _fail("CLOCK_REVISION_MISMATCH", "decision previous revision differs", expected_sequence)
                expected_revision = clock_revision + int(fact.resulting_clock_state != clock_state)
                if fact.resulting_clock_revision != expected_revision:
                    _fail("CLOCK_REVISION_MISMATCH", "clock revision does not match state change",
                          expected_sequence)
                if fact.resulting_clock_state != clock_state:
                    # Preserve all intervening event transitions under the old Clock.
                    # The next checkpoint, Clock change, or final fold applies the new one.
                    projection = project_timeline(
                        timeline_facts, expected_sequence - 1, clock_model=clock_state,
                        previous_projection=projection,
                    )
                clock_state = fact.resulting_clock_state
                clock_revision = fact.resulting_clock_revision
            elif isinstance(fact, TimelineFact):
                timeline_facts.append(fact)
            if type(fact) is ReplayCheckpointFact:
                assert clock_state is not None
                projection = project_timeline(
                    timeline_facts, expected_sequence, clock_model=clock_state,
                    previous_projection=projection,
                )
                if fact.timeline_hash != projection.view.timeline_hash:
                    _fail("TIMELINE_HASH_MISMATCH", "checkpoint timeline hash differs", expected_sequence)
                if fact.timeline_revision != projection.view.revision:
                    _fail("TIMELINE_REVISION_MISMATCH", "checkpoint revision differs", expected_sequence)
                if fact.clock_hash != canonical_clock_hash(clock_state):
                    _fail("CLOCK_HASH_MISMATCH", "checkpoint Clock hash differs", expected_sequence)
        assert clock_state is not None and clock_revision is not None
        if projection is None or projection.cutoff_runtime_sequence != cutoff_runtime_sequence:
            projection = project_timeline(
                timeline_facts, cutoff_runtime_sequence, clock_model=clock_state,
                previous_projection=projection,
            )
        return _RestoredPrefix(tuple(decoded), clock_state, clock_revision, projection, rules, cards)
