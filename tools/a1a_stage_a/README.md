# A1a Stage A preparation — Corrective Pass #3

This is preparation code, not a measurement run. ChatGPT is the independent
reviewer; this corrective pass is not execution approval. Production Vision,
tests outside this isolated directory, GT, Golden, specifications, management
registers and historical evidence are unchanged.

## Verification workflow
Only the following isolated test command is authorized:
```powershell
.\.venv\Scripts\python.exe -B -m pytest --noconftest -p no:cacheprovider tests/unit/tools/test_a1a_stage_a -q --tb=short
```
No existing conftest or full suite is loaded. Tests use synthetic memory/temporary
files and fake metadata. They never decode, instantiate Vision, invoke process,
sample a process or execute the PowerShell observer. PowerShell is parser-checked
only. Temporary synthetic test approval files are allowed; no real approval
manifest or measurement run directory is provided. No child process is launched
by tests except the explicitly allowed PowerShell parser-only invocation.

## Schema and payload serializer
models.Record and schema/a1a-structural-v1.schema.json remain independent external
Stage A contracts, not production Domain/Vision DTOs or SQLite codecs.
serializer.payload/line use a1a-jsonl-v1: UTF-8, no BOM, compact sorted JSON,
allow_nan=False and one LF per object. Explicit registered dataclass/enum
conversion only; no default=str, floats or implicit float-to-integer conversion.
This JSONL is the payload being sized by M02, NOT a replacement for evidence CSV.

## Canonical evidence tables
csv_evidence uses UTF-8/no BOM, explicitly ordered columns, LF terminators,
QUOTE_ALL, invariant text/integer conversion and exclusive creation.
Missing values are blank, known zero is "0"; memory rows carry per-field reasons.

- raw_record_counts.csv: M01 per-frame/entity/stream rows, denominator and
  observed-frame counts, component buckets and missing reasons.
- raw_record_sizes.csv: record_sequence, record_type, evidence_kind, input_kind,
  payload_bytes, framing_bytes, serialized_bytes, serializer_version; explicit
  run_id/schema_version, independent source_sequence/source_pts_ns and reasons.
- raw_memory_samples.csv: finalized M03-A driver Python/process-observer rows;
  source/phase/provenance and non-applicable field reasons remain distinct.

M02 CSV evidence-table file bytes are independently verified and separate from
the sum of JSONL payload/framing bytes. Serialized bytes are not retained memory.
M07 model serialization always retains MODEL_ONLY; mixed evidence is reported
by row, never relabeled synthetic.
M02 record_sequence is unique across one finite export (all record types), not
sorted or renumbered; unknown record types fail before any CSV is created.
M01 and M02 require explicit run_id and schema_version (arguments or, for M02,
individual records). Missing source references stay blank with
NO_AUTHORED_SOURCE_REFERENCE; row order never supplies source identity or PTS.
M01 count rows carry the same identity fields. Existing columns are preserved.

## Structural models
M01 analyze_frames operates only on authored STRUCTURED/SYNTHETIC data. Every
frame participates in the explicit denominator. items=[] is observed zero;
items=None is unobserved/incomplete. It exports eight entity x stream cells per
frame and both observed cross-tab subtotals and unknown full totals when needed.
Component/proposal/track/notification and SUMMARY/DETAIL are separate dimensions.
Both component conservation equations and explicit unclassified buckets remain;
none of this is actual Vision branch-count or detector-accuracy evidence.
Both outer frames and nested items iterators are materialized once. Every input
is validated before aggregation; invalid records fail rather than disappear.

M07 Gap/representation supports exact/non-contiguous versus covering alternatives,
different streams/reasons and shared metadata references. Python-int counter
representation is explicitly unbounded MODEL_ONLY, not fixed-byte storage.
merge/overflow/eviction/capacity stay null; no production Loss Ledger is added.

## M03-A and finalization
See m03a/README.md. All native/Vision/decoder/tracing execution helpers are nested
inside execute_approved after independent manifest validation. Prepare/check
does not execute. input_kind is required, never inferred from extension.
PTS mapping must be independently verified before native/optional imports;
currently it is blocked. Full allocation snapshots are blocked as NOT_EVALUATED.

Finalization is an existing-run, separately approved operation: verify driver
and observer terminal records, merge source sidecars into raw_memory_samples.csv,
write completion.json, then output_manifest.json last. Every actual file except
that root manifest is included. Source sidecars are not changed or overwritten.
Current snapshot policy means overall M03-A cannot be COMPLETE.
With actual sample rows, Finalizer independently revalidates reviewed PTS evidence
and original mapping, plus Observer Ready and its exact first CSV row snapshot.
Blocked PTS/Ready never yields a canonical memory CSV. PTS-blocked sample counts
are retained, but dependent row validation is explicitly NOT_EVALUATED_PTS_BLOCKED.
Source-specific missing reasons reject missing required metrics and non-applicable
fields carrying data. No unknown metric is substituted with zero.
The only public finalizer writer is finalize_run(approval_manifest_path,
expected_approval_sha256=optional_comparison). The manifest's actual bytes are
hashed; dictionary/hash-shaped-string authorization is unsupported. See the
M03-A README for per-row validation, Ready, phase and evidence contracts.

The Owner-approved M03-A policy is SOURCE_PTS_PRESERVING, using the existing
Vision clock injection. Virtual frame/emission time is separate from actual
driver/observer/phase observation time. No frame pacing or threshold changes.
See CORRECTIVE_PASS_3_REPORT.md for regression evidence and external blockers.

Dependencies remain standard library plus the already installed runtime packages
only in future authorized execution. No numerical experiment defaults are chosen.
