"""Read-only recovery inspection of persisted Audit, session, and asset evidence."""

from dataclasses import dataclass
from json import JSONDecodeError
import sqlite3
from uuid import UUID

from cr_elixir_tracker.application.session_facts import CommandIntentFact
from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.persistence.assets import AssetIntegrityError, AssetReference, AssetStore
from cr_elixir_tracker.persistence.audit import AuditRecord, SessionEndManifest, _snapshot_json
from cr_elixir_tracker.persistence.codec import build_default_codec
from cr_elixir_tracker.persistence.sqlite_store import (
    IncompleteCommandError, SQLiteAuditStore, _parse_canonical_json,
)


@dataclass(frozen=True, slots=True)
class RecoveryIssue:
    code: str
    detail: str
    component: str
    severity: str
    runtime_sequence: int | None = None
    affects_replay: bool = False


@dataclass(frozen=True, slots=True)
class CommandRecovery:
    """What the verified durable Audit prefix proves for one scoped command."""

    command_id: str
    status: str
    expected_generated_record_ids: tuple[UUID, ...] = ()
    durable_generated_record_ids: tuple[UUID, ...] = ()
    result: object | None = None

    def __post_init__(self) -> None:
        if self.result is not None:
            object.__setattr__(self, "result", _snapshot_json(self.result))


@dataclass(frozen=True, slots=True)
class SessionRecovery:
    session_id: str
    generation: int
    issues: tuple[RecoveryIssue, ...]
    last_contiguous_durable_sequence: int
    audit_integrity_valid: bool
    audit_complete: bool
    clean_shutdown_verified: bool
    replay_eligible: bool
    audit_cutoff_runtime_sequence: int | None
    command_outcomes: tuple[CommandRecovery, ...] = ()

    def command_outcome(self, command_id: str) -> CommandRecovery:
        """Absence means no durable command execution evidence in this Session prefix."""
        if type(command_id) is not str or not command_id:
            raise ValueError("command_id must be non-empty")
        for outcome in self.command_outcomes:
            if outcome.command_id == command_id:
                return outcome
        return CommandRecovery(command_id, "not_executed")


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    sessions: tuple[SessionRecovery, ...]

    @property
    def issue_codes(self) -> frozenset[str]:
        return frozenset(issue.code for session in self.sessions for issue in session.issues)


def _issue(code: str, detail: str, component: str, *, sequence: int | None = None,
           critical: bool = False) -> RecoveryIssue:
    return RecoveryIssue(code, detail, component, "error" if critical else "warning",
                         sequence, critical)


def _asset_issue(reference: AssetReference, asset_store: AssetStore, *,
                 sequence: int | None = None, critical: bool = False) -> RecoveryIssue | None:
    try:
        asset_store.read_verified(reference)
    except FileNotFoundError:
        return _issue("ASSET_MISSING", reference.relative_path, "asset", sequence=sequence,
                      critical=critical)
    except (AssetIntegrityError, ValueError, OSError) as exc:
        return _issue("ASSET_INVALID", str(exc), "asset", sequence=sequence,
                      critical=critical)
    return None


def _inspect_assets(manifest, asset_store: AssetStore) -> list[RecoveryIssue]:
    issues = []
    resources = manifest.frozen_config_bundle.resource_manifest
    entries = resources.get("assets", ())
    if type(entries) not in (tuple, list):
        return [_issue("ASSET_REFERENCE_INVALID", "resource assets must be an array",
                       "asset", critical=True)]
    for entry in entries:
        if not isinstance(entry, dict) and not hasattr(entry, "keys"):
            issues.append(_issue("ASSET_REFERENCE_INVALID", "asset entry is not an object",
                                 "asset", critical=True))
            continue
        critical = entry.get("role") != "diagnostic"
        try:
            reference = AssetReference(entry["relative_path"], entry["sha256"],
                                       entry["byte_length"], entry["media_type"])
            found = _asset_issue(reference, asset_store, critical=critical)
            if found is not None:
                issues.append(found)
        except (KeyError, TypeError) as exc:
            issues.append(_issue("ASSET_REFERENCE_INVALID", str(exc), "asset",
                                 critical=critical))
    return issues


def _inspect_row(row, codec, issues: list[RecoveryIssue]) -> AuditRecord | None:
    sequence = row["runtime_sequence"]
    decoded = {}
    for column in ("payload_json", "config_refs_json"):
        try:
            decoded[column] = _parse_canonical_json(row[column])
        except (JSONDecodeError, ValueError, TypeError) as exc:
            issues.append(_issue("MALFORMED_AUDIT_JSON", f"{column}: {exc}", "audit",
                                 sequence=sequence, critical=True))
            return None
    try:
        record = AuditRecord(
            schema_version=row["schema_version"], record_id=UUID(row["record_id"]),
            record_type=row["record_type"], session_id=SessionId.parse(row["session_id"]),
            generation=row["generation"], runtime_sequence=sequence,
            occurred_monotonic_ns=row["occurred_monotonic_ns"],
            recorded_at_monotonic_ns=row["recorded_at_monotonic_ns"],
            recorded_at_utc=row["recorded_at_utc"],
            payload_schema_version=row["payload_schema_version"],
            payload=decoded["payload_json"], config_refs=decoded["config_refs_json"],
            source_command_id=row["source_command_id"],
            causation_record_id=(UUID(row["causation_record_id"])
                                 if row["causation_record_id"] else None),
            correlation_id=UUID(row["correlation_id"]) if row["correlation_id"] else None,
            producer=row["producer"], checksum=row["checksum"],
        )
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        issues.append(_issue("INVALID_AUDIT_ENVELOPE", str(exc), "audit",
                             sequence=sequence, critical=True))
        return None
    checksum_valid = record.verify_checksum()
    if not checksum_valid:
        issues.append(_issue("AUDIT_CHECKSUM_MISMATCH", str(record.record_id), "audit",
                             sequence=sequence, critical=True))
    try:
        codec.decode(record.record_type, record.payload_schema_version, record.payload)
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        code = ("UNSUPPORTED_PAYLOAD_SCHEMA" if str(exc).startswith("unsupported schema:")
                else "INVALID_PAYLOAD")
        issues.append(_issue(code, str(exc), "audit", sequence=sequence, critical=True))
        return None

    for field, envelope in (
        ("session_id", str(record.session_id)),
        ("generation", record.generation),
        ("runtime_sequence", record.runtime_sequence),
        ("occurred_monotonic_ns", record.occurred_monotonic_ns),
        ("source_command_id", record.source_command_id),
        ("correlation_id", str(record.correlation_id) if record.correlation_id else None),
    ):
        if field in record.payload and record.payload[field] != envelope:
            issues.append(_issue("PAYLOAD_ENVELOPE_MISMATCH", field, "audit",
                                 sequence=sequence, critical=True))
            return None
    if "config_refs" in record.payload and record.payload["config_refs"] != record.config_refs:
        issues.append(_issue("PAYLOAD_ENVELOPE_MISMATCH", "config_refs", "audit",
                             sequence=sequence, critical=True))
        return None
    if record.record_type in ("CommandIntentFact", "CommandCompletedFact") and (
        record.payload["command_id"] != record.source_command_id
        or record.payload["correlation_id"] != (
            str(record.correlation_id) if record.correlation_id else None
        )
    ):
        issues.append(_issue("PAYLOAD_ENVELOPE_MISMATCH", "command provenance", "audit",
                             sequence=sequence, critical=True))
        return None
    return record if checksum_valid else None


def _capture_gap_issues(records: list[AuditRecord], end: SessionEndManifest | None,
                        cutoff: int) -> list[RecoveryIssue]:
    """Gap facts remain observation-loss evidence after resume closes the gap."""
    gap_ids = {
        record.payload["gap_id"] for record in records
        if record.runtime_sequence <= cutoff and record.record_type in (
            "CaptureGapStartedFact", "CaptureGapEndedFact")
    }
    issues = []
    if gap_ids or end is not None and end.capture_gaps:
        detail = (", ".join(sorted(gap_ids)) if gap_ids else ", ".join(end.capture_gaps))
        issues.append(_issue("CAPTURE_GAP", detail, "capture"))
    if end is not None:
        if len(gap_ids) != len(end.capture_gaps):
            issues.append(_issue(
                "CAPTURE_GAP_SUMMARY_MISMATCH",
                f"Audit records {len(gap_ids)} gaps; End summarizes {len(end.capture_gaps)}",
                "capture",
            ))
        if end.incomplete_live_observation and not gap_ids and not end.capture_gaps:
            issues.append(_issue("LIVE_OBSERVATION_INCOMPLETE",
                                 "Session End records incomplete live observation", "capture"))
    return issues


def scan_store(store: SQLiteAuditStore, asset_store: AssetStore) -> RecoveryReport:
    """Inspect durable rows; never repair Audit or infer lost in-memory submissions."""
    codec = build_default_codec()
    asset_rows = {row["content_hash"]: row for row in store.read_raw_asset_manifests()}
    sessions = []
    for session_text, generation in store.list_session_keys():
        issues: list[RecoveryIssue] = []
        prefix = 0
        expected = 1
        try:
            session_id = SessionId.parse(session_text)
        except (TypeError, ValueError) as exc:
            sessions.append(SessionRecovery(session_text, generation,
                (_issue("INVALID_SESSION_ID", str(exc), "session", critical=True),),
                0, False, False, False, False, None))
            continue

        try:
            manifest = store.load_session_manifest(session_id, generation)
        except (ValueError, TypeError, KeyError, sqlite3.IntegrityError, JSONDecodeError) as exc:
            manifest = None
            issues.append(_issue("FROZEN_CONFIG_INVALID", str(exc), "config", critical=True))
        if manifest is None and not any(i.code == "FROZEN_CONFIG_INVALID" for i in issues):
            issues.append(_issue("SESSION_MANIFEST_MISSING", "frozen session manifest absent",
                                 "config", critical=True))
        if manifest is not None:
            issues.extend(_inspect_assets(manifest, asset_store))

        try:
            end = store.load_session_end(session_id, generation)
        except (ValueError, TypeError, KeyError, sqlite3.IntegrityError, JSONDecodeError) as exc:
            end = None
            issues.append(_issue("SESSION_END_INVALID", str(exc), "session", critical=True))
        if end is None and not any(i.code == "SESSION_END_INVALID" for i in issues):
            issues.append(_issue("SESSION_NOT_ENDED", "no persisted Session End", "session"))

        rows = store.read_raw_session(session_id, generation)
        valid_records: list[AuditRecord] = []
        end_rows = [row for row in rows if row["record_type"] == "SessionEndedFact"]
        valid_end_records: list[AuditRecord] = []
        for row in rows:
            sequence = row["runtime_sequence"]
            if sequence != expected:
                issues.append(_issue("RUNTIME_SEQUENCE_GAP",
                                     f"expected {expected}, found {sequence}", "audit",
                                     sequence=sequence, critical=True))
            record = _inspect_row(row, codec, issues)
            if record is not None and sequence == prefix + 1:
                prefix = sequence
                valid_records.append(record)
            if record is not None and record.record_type == "SessionEndedFact":
                valid_end_records.append(record)
            if record is not None and record.payload.get("diagnostic_ref") is not None:
                asset_ref = record.payload["diagnostic_ref"]
                digest = asset_ref[7:] if type(asset_ref) is str and asset_ref.startswith("sha256:") else None
                metadata = asset_rows.get(digest) if digest is not None else None
                if metadata is None:
                    issues.append(_issue("ASSET_METADATA_MISSING", str(asset_ref), "asset",
                                         sequence=sequence))
                elif metadata["schema_version"] != 1 or metadata["content_hash"] != digest:
                    issues.append(_issue("ASSET_REFERENCE_INVALID", str(asset_ref), "asset",
                                         sequence=sequence))
                else:
                    reference = AssetReference(metadata["relative_path"], digest,
                                               metadata["byte_length"], metadata["media_type"])
                    found = _asset_issue(reference, asset_store, sequence=sequence)
                    if found is not None:
                        issues.append(found)
            expected = sequence + 1

        cutoff = end.audit_cutoff_runtime_sequence if end is not None else None
        if end is not None:
            if len(end_rows) != 1 or len(valid_end_records) != 1:
                issues.append(_issue("SESSION_END_AUDIT_MISMATCH",
                                     "End manifest requires one valid SessionEndedFact",
                                     "session", critical=True))
            else:
                fact = valid_end_records[0]
                expected_end_fields = {
                    "audit_cutoff_runtime_sequence": end.audit_cutoff_runtime_sequence,
                    "is_complete": end.is_complete,
                    "capture_gap_count": len(end.capture_gaps),
                    "final_enqueued_runtime_sequence": end.final_enqueued_runtime_sequence,
                    "final_committed_runtime_sequence": end.final_committed_runtime_sequence,
                    "critical_backlog_count": end.critical_backlog_count,
                    "config_refs": end.config_hashes,
                }
                mismatches = [name for name, expected_value in expected_end_fields.items()
                              if fact.payload[name] != expected_value]
                if fact.runtime_sequence > cutoff:
                    mismatches.append("runtime_sequence beyond cutoff")
                if mismatches:
                    issues.append(_issue("SESSION_END_AUDIT_MISMATCH",
                                         "End Fact differs in " + ", ".join(mismatches),
                                         "session", sequence=fact.runtime_sequence,
                                         critical=True))
        if cutoff is not None and cutoff > prefix:
            issues.append(_issue("AUDIT_CUTOFF_UNAVAILABLE",
                                 f"cutoff {cutoff} exceeds verified prefix {prefix}",
                                 "audit", critical=True))
        capture_issues = _capture_gap_issues(valid_records, end,
                                             cutoff if cutoff is not None else prefix)
        issues.extend(capture_issues)
        if end is not None and end.critical_backlog_count:
            issues.append(_issue("CRITICAL_BACKLOG", str(end.critical_backlog_count), "persistence"))
        if end is not None and not end.is_complete:
            issues.append(_issue("SESSION_MARKED_INCOMPLETE", "Session End is not complete",
                                 "session"))

        clean = False
        if end is not None:
            if (end.final_committed_runtime_sequence > prefix
                or end.final_committed_runtime_sequence < end.audit_cutoff_runtime_sequence
                or end.final_committed_runtime_sequence > end.final_enqueued_runtime_sequence
                or end.clean_shutdown_verified and (
                    not end.submission_history_verified
                    or end.final_enqueued_runtime_sequence != end.final_committed_runtime_sequence
                    or end.final_committed_runtime_sequence != end.audit_cutoff_runtime_sequence
                    or end.critical_backlog_count != 0
                )
            ):
                issues.append(_issue("END_WATERMARK_MISMATCH",
                                     "End contradicts durable prefix, cutoff, watermarks, or backlog",
                                     "persistence", critical=True))
            try:
                clean = (not any(i.code == "END_WATERMARK_MISMATCH" for i in issues)
                         and store.session_shutdown_verified(session_id, generation))
            except (ValueError, TypeError, KeyError, sqlite3.IntegrityError) as exc:
                issues.append(_issue("SHUTDOWN_EVIDENCE_INVALID", str(exc), "persistence",
                                     critical=True))
            if not clean:
                issues.append(_issue("CLEAN_SHUTDOWN_UNVERIFIED",
                                     "stored shutdown evidence does not cover current Audit",
                                     "persistence"))

        if manifest is not None and prefix > 0:
            from cr_elixir_tracker.replay.audit_replay import (
                AuditReplay, ReplayIntegrityError,
            )
            try:
                AuditReplay(store).validate_prefix(session_id, generation, prefix)
            except ReplayIntegrityError as exc:
                for diagnostic in exc.diagnostics:
                    issues.append(_issue(diagnostic.code, diagnostic.detail, "replay",
                                         sequence=diagnostic.runtime_sequence, critical=True))

        grouped: dict[str, list[AuditRecord]] = {}
        for record in valid_records:
            if record.source_command_id:
                grouped.setdefault(record.source_command_id, []).append(record)
        command_ids = sorted(grouped)
        outcomes: list[CommandRecovery] = []
        for command_id in command_ids:
            evidence = grouped.get(command_id, [])
            intent_records = [record for record in evidence
                              if record.record_type == "CommandIntentFact"]
            expected_ids: tuple[UUID, ...] = ()
            generated_ids = tuple(record.record_id for record in evidence if record.record_type
                                  not in ("CommandIntentFact", "CommandCompletedFact"))
            if len(intent_records) == 1:
                intent = codec.decode(intent_records[0].record_type,
                                      intent_records[0].payload_schema_version,
                                      intent_records[0].payload)
                if type(intent) is CommandIntentFact:
                    expected_ids = intent.expected_generated_record_ids
            elif len(intent_records) > 1:
                issues.append(_issue("COMMAND_INTEGRITY_INVALID", "multiple command intents",
                                     "command", critical=True))
            if not evidence or len(intent_records) != 1 or any(
                record.correlation_id != intent_records[0].correlation_id
                for record in evidence
            ) or any(identifier not in expected_ids for identifier in generated_ids):
                outcomes.append(CommandRecovery(command_id, "integrity_invalid",
                                                expected_ids, generated_ids))
                if not any(issue.code == "COMMAND_INTEGRITY_INVALID" for issue in issues):
                    issues.append(_issue("COMMAND_INTEGRITY_INVALID",
                                         f"invalid Audit command lineage: {command_id}",
                                         "command", critical=True))
                continue
            completions = [record for record in evidence
                           if record.record_type == "CommandCompletedFact"]
            if not completions:
                issues.append(_issue("COMMAND_INCOMPLETE",
                                     f"command {command_id} is incomplete in verified Audit prefix",
                                     "command"))
                outcomes.append(CommandRecovery(command_id, "partial", expected_ids,
                                                generated_ids))
                continue
            if len(completions) != 1:
                issues.append(_issue("COMMAND_INTEGRITY_INVALID",
                                     f"multiple command completions: {command_id}",
                                     "command", critical=True))
                outcomes.append(CommandRecovery(command_id, "integrity_invalid", expected_ids,
                                                generated_ids))
                continue
            try:
                result = store.get_command_result(session_id, generation, command_id,
                                                  cutoff_runtime_sequence=prefix)
                outcomes.append(CommandRecovery(command_id, "complete", expected_ids,
                                                generated_ids, result))
            except sqlite3.IntegrityError as exc:
                issues.append(_issue("COMMAND_INTEGRITY_INVALID", str(exc), "command",
                                     critical=True))
                outcomes.append(CommandRecovery(command_id, "integrity_invalid", expected_ids,
                                                generated_ids))
            except (ValueError, TypeError, KeyError, JSONDecodeError) as exc:
                issues.append(_issue("COMMAND_CACHE_INVALID", str(exc), "command",
                                     critical=True))
                outcomes.append(CommandRecovery(command_id, "integrity_invalid", expected_ids,
                                                generated_ids))
            except IncompleteCommandError as exc:
                issues.append(_issue("COMMAND_INCOMPLETE", str(exc), "command"))
                outcomes.append(CommandRecovery(command_id, "partial", expected_ids,
                                                generated_ids))

        integrity = not any(issue.affects_replay and issue.component != "asset"
                            for issue in issues)
        audit_complete = bool(end is not None and end.is_complete and clean and integrity
                              and not capture_issues)
        recovery_cutoff = cutoff if cutoff is not None else prefix
        eligible = (
            recovery_cutoff > 0 and recovery_cutoff <= prefix
            and not any(issue.affects_replay and (
                issue.code != "RUNTIME_SEQUENCE_GAP"
                or issue.runtime_sequence is None
                or issue.runtime_sequence <= recovery_cutoff
            ) for issue in issues)
        )
        sessions.append(SessionRecovery(session_text, generation, tuple(issues), prefix,
                                        integrity, audit_complete, clean, eligible, cutoff,
                                        tuple(outcomes)))
    return RecoveryReport(tuple(sessions))
