# A1a Stage A Preparation — Corrective Pass #2

Handoff date: 2026-11-17 (Asia/Shanghai). Independent reviewer: ChatGPT, PENDING.
This is preparation implementation and isolated synthetic verification, NOT execution approval.
Worktree: D:/皇室战争/.worktrees/plan4-vision-baseline
Branch: feature/plan4-vision-baseline
HEAD: f014e927ba47dbab6598917e45b3f5fa745f2494 (unchanged).

## 1. Baseline and preservation

All 27 existing A1a files matched the Pass #1 ZIP byte-for-byte before edits.
All original 20 untracked file hashes matched their previous manifest before and
after this pass. Tracked and staged Git diffs are empty; the pre-existing untracked
preparation/diagnostic trees remain untracked. Do not describe this as a clean tree.
The Pass #1 report remains byte-identical (SHA256
628f3dc196d33d2721a0e2412cf226751c4957518b721e7dcb66917f7c23ae0b).
It is historical, not the current API specification.

Pass #1's 10 modified and 7 added files were recorded in its unchanged report and
are included in the export; Pass #2's before baseline is the final Pass #1 ZIP:
1921065bcad5d303ec0d43fe214f25535fc7e3afcc54c6460072358ef7a8af6d.
The complete baseline hashes and new/modified inventories are included below and
in the independent-review package. No reset, clean, deletion, stage, commit,
merge, push, dependency install, branch or worktree creation occurred.

## 2. P0 finding closure table

“Implemented/verified” below means isolated synthetic tests and inspection only.
It does not mean independent reviewer acceptance or real Windows integration.

| Finding | Preparation correction | Verification |
| --- | --- | --- |
| P0-01 | One public finalizer writer accepts actual manifest path, recalculates actual hash, calls full authorization, binds existing target/run/root/resources/config/source/input evidence; no dictionary bypass; pure read-only plan separated from writes | missing/direct-call/modified manifest/caller hash/wrong run/root/resources/input/source cases; valid temporary synthetic manifest; exclusive repeat refusal |
| P0-02 | Every memory row validated before writes; identity/classification/clock/phase/refs/accounting and increasing unique source-scoped sequence; terminal evidence compared to rows; zero samples never normal | parameterized row mutations, cross-run/PID/creation/approval, duplicate stream sequence, terminal count/first/last/last-success, zero observer tests |
| P0-03 | Explicit Python validator plus pts-verification-v1 JSON Schema; exact approved range/input hashes, per-frame artifact, count consistency, tool identity and separate independent review binding | empty/fake/unreviewed/range/count/input hash/evidence tamper; structural success uses synthetic artifacts only |
| P0-04 | Preparation identity + static sidecars + explicit bootstrap phase, then first valid process sample and atomic Ready publication; driver verifies Ready and actual row before Vision/OpenCV import/decode/construction; explicit Owner timeout | fake-native/fake-observer actual driver preparation stops without Ready/with invalid Ready; wrong Ready fields, missing/invalid first row, unsafe first sample; no real process sampling |

No known requested P0 preparation finding remains deliberately unimplemented.
All four still await ChatGPT independent review. Genuine PTS verification and
native integration remain blocked/unexecuted; a self-authored JSON claim is not
proof that a decoder or a human independent reviewer actually did the work.

## 3. P1 finding closure table

| Finding | Correction | Evidence |
| --- | --- | --- |
| P1-01 | Explicit memory identity/accounting columns and canonical metadata file references | contract/row tests; csv_evidence.MEMORY_COLUMNS; m03a/contracts.py |
| P1-02 | QPC clock/ticks/frequency/integer-ns observer fields, separate UTC and source PTS | clock consistency validation in every observer row |
| P1-03 | Explicit ordered phase_events.jsonl; row phase/repetition/event sequence/time | phase stream validation; LatestPhase observer inspection/parser; fake Ready evidence |
| P1-04 | Outer and nested generator inputs materialized once, fully validated before aggregation; incomplete remains incomplete | generator consumption/count regression and invalid falsy component records; both conservation equations retained |
| P1-05 | M02 sequence unique within the whole finite export across all types; preserve input order | duplicate sequence fails before output |
| P1-06 | Explicit record type enum; evidence/input/version preserved; model stays model | invalid type regression and existing M02/M07 model tests |
| P1-07 | No canonical memory CSV if there are zero actual source rows; missing samples incomplete; snapshot blocker always retained | no-sample/no-empty-file and positive sample count tests |
| P1-08 | Serialize output plan and exact manifest bytes before writes; enforce finalizer partition and total; no manifest on failure | over-limit existing evidence and manifest-only overrun; no new bytes if even completion cannot fit |
| P1-09 | Removed compatibility construction; only intended per-repetition Pipeline construction after Ready | AST/static lifecycle test and driver import guard |
| P1-10 | Explicit method/version/dedup/shared/ownership/native/exclusions/copies/GC/allocator/overhead/uncertainty | metadata contract; UNKNOWN maintained, configured GC policy distinguished from observed state |
| P1-11 | FramePacket receives local driver monotonic ingestion time, not source PTS; source coordinates preserved separately | AST/source_ns tests; no average-FPS reconstruction |
| P1-12 | Fixture ID/type/hash/reference/origin/use/exclusions/classification/verification/review explicitly separated | fixture contract tests; Owner declaration does not become independent content verification |

## 4. Public authorization and two-phase finalization

Supported Python writer: finalize_run(approval_manifest_path,
expected_approval_sha256=optional_comparison). CLI delegates to that entry.
It reads the actual file, validates the complete approval shape, approved config,
Git/worktree/HEAD, source/tool/input/config hashes, explicit resource partitions,
run ID and isolated root. The actual file SHA256 must equal the existing
target_identity.json binding. Optional caller hash is an additional comparison,
never authority. It never creates the run and never overwrites output files.

_plan_finalization reads evidence and produces byte strings; it does no output
writes. Python private names are NOT a security boundary against arbitrary code.
This protects the supported operational workflow from accidental direct-call
bypass. It is not a cryptographic human-identity or hostile-filesystem sandbox.

Both driver and observer write their own terminal and samples first. Observer
normal exit requires positive samples and a matching completed driver plus file
reference. Finalizer checks terminal states, identities, references, counts,
first/last timestamps and last successful sample against actual rows. Source
sidecars are preserved. Invalid rows fail rather than being silently dropped or
relabeled. Missing evidence produces INCOMPLETE where structurally possible;
malformed identity evidence raises validation failure.

No samples -> no raw_memory_samples.csv. Driver and observer rows merge in that
order, not as a fabricated time sort. Sequence scope is (run_id,sample_source),
unique and strictly increasing within the stream. Full allocation snapshots are
still NOT_EVALUATED, so a normal pair of terminal records cannot claim overall
M03-A COMPLETE.

Every prospective byte, including the EXACT future manifest bytes, is counted
before writes. Exceeding either approved budget suppresses raw merge and manifest
and marks the result INCOMPLETE. completion.json is persisted only if both the
reserved partition AND remaining overall allowance permit it; otherwise returned
completion_persistence is NOT_WRITTEN_OUTPUT_LIMIT and no bytes are added.
Existing oversized evidence is retained, not deleted. Manifest is last and
inventories every actual file except itself, including nested same-named files.
Exclusive creation is not multi-writer transactional isolation; finalize only
after writers have ended. A partial finalization is not overwritten on retry.

## 5. PTS evidence contract and limits

See m03a/pts_evidence.py and schema/pts-verification-v1.schema.json. The schema
requires input hashes, verifier name/path/version/hash, decoder name/version/
backend/current-frame semantics, explicit rational source time base, exact
half-open approved frame range, total/matched/mismatched/missing counts, nonempty
hashed per-frame evidence, failure references, timestamp, report digest and
separate review status/reference. Mismatches/missing frames prevent VERIFIED.
The current prepared runtime only supports reviewed EXACT_INTEGER_NS equality;
no tolerance, new decoder or claimed VFR correctness was invented.

verification_report_sha256 is a canonical JSON content digest excluding itself;
the approval pins raw report file bytes. A separate review artifact pins the
verification core digest (excluding review fields/self digest) to avoid circular
hashes. Structural checks cannot establish semantic truth or reviewer identity.
UNIT_FAKE_NOT_EXECUTED never unlocks execution. Synthetic success tests exercise
the validation contract, not an executed real verifier.

Actual state: PTS_MAPPING_UNVERIFIED. No genuine report or review was created.

## 6. Ready, phases and clocks

Driver gate -> approved run/target identity/static evidence -> PRE_WARMUP event.
Observer gate -> stable process handle/creation check -> first valid process
sample -> flush CSV -> publish Ready by exclusive staging + no-overwrite Move.
Ready binds run/approval/PID/creation/observer version/hash/sampling hash and first
sample sequence/time. Driver checks both Ready AND actual first row, metadata
refs and memory safety before imports, construction, video opening or processing.
Ready timeout/poll interval are explicit Owner fields; no defaults were invented.
Failure writes DRIVER_INCOMPLETE with zero driver samples in preparation tests.

Phases: PRE_WARMUP, WARMUP_COMPLETED, STABLE_SAMPLING, REPETITION_RELEASED,
WHOLE_RUN, POST_RELEASE_RETAINED. Explicit events carry run/hash/event sequence/
phase/repetition/local monotonic ns. Observer reads latest complete valid event;
an in-progress partial tail is unpublished, not a phase inferred from video.
Rows bind phase event sequence/time and repetition. Boundary races and observation
overhead remain uncertainty, not claimed zero.

Keep source_pts_ns and source_frame_index distinct from driver_monotonic_ns,
observer_monotonic_ns and phase_event_monotonic_ns. Observer records QPC raw
ticks/frequency and integer-scaled ns; source PTS is never process observation
time. FramePacket uses local ingestion monotonic time. This does NOT recreate
source cadence and can affect time-based Candidate behavior under accelerated
offline processing. That limitation is explicit; Owner must review timing scope
before execution. No fake Vision clock, FPS pacing or new threshold was added.

## 7. Memory contract and provenance

The explicit CSV columns are reproduced below. Static sidecars are referenced by
path/SHA256/byte size in every row. Required identity, accounting and clock fields
are not hidden in coverage_json. coverage_json remains supplemental diagnostics.

Python trace scalars, process counters and named-root ndarray backing estimates
have separate scopes. No sys.getsizeof-only deep sizing. Shared backing is
deduplicated only within named roots; general Python heap/native ownership is not
claimed. NumPy/OpenCV/decoder/native allocator coverage and serialization copies
remain limited/UNKNOWN, not fabricated totals. Allocator state/uncertainty remain
UNKNOWN; GC configured policy is not an observation of runtime GC state. Startup
Ready alone does not justify continuous ACTIVE status for driver samples, so
their observer_status remains UNKNOWN. External successful samples are ACTIVE.

Fixture metadata separates OWNER_DECLARED, independent verification UNKNOWN and
review UNKNOWN; it records origin UNKNOWN rather than claiming content
authenticity. Verification references stay null absent genuine artifacts.
No Locked GT or Golden was read for tests or used for tuning.

## 8. M01/M02/M07 and test results

M01/M02 are finite authored structural tests, NOT buffer implementation
measurements. Generator evidence now preserves every valid record and rejects
invalid input before output. Missing frames preserve incomplete denominators and
both component conservation equations. M02 preserves mixed categories and exact
serialized payload/framing versus CSV evidence-file bytes. M07 remains MODEL_ONLY;
no Loss Ledger, Diagnostics instrumentation, capacity semantics or Stage C result
was implemented.

Only authorized pytest command (run repeatedly for RED/GREEN):
```powershell
.\.venv\Scripts\python.exe -B -m pytest --noconftest -p no:cacheprovider tests/unit/tools/test_a1a_stage_a -q --tb=short
```

Final exact combined stdout:
```text
........................................................................ [ 51%]
...................................................................      [100%]
139 passed in 11.49s
```

Final: 139 PASS, 0 FAIL, 0 SKIP; no warning summary.
Python 3.13.9; pytest 8.4.2. NumPy distribution 2.5.3 and OpenCV distribution
4.14.0.94 metadata were read; neither library was imported by these tests.
RED evidence: initial 60 failed/68 passed included absent new APIs and old-fixture
schema migration, and its captured output was tool-truncated (not a full log).
Subsequent full captures include Ready publication 3 failed/131 passed (two
driver cases initially had invalid synthetic ROI fixtures, corrected before they
actually verified the Ready failure), unsafe Ready/falsy component 5 failed/134
passed, fallback-budget 1 failed/138 passed, and unknown-metadata 1 failed/138
passed; all followed by GREEN. No claim is made that a test-harness failure proves
a product defect. Full available logs are exported with these labels.

Additional checks: Python AST (26 files), JSON parsing (2 schemas),
PowerShell Language.Parser only (no observer execution), git diff --check.
No full suite or old conftest was executed, per the explicit task restriction.
Tests use temporary synthetic manifests/rows/PTS artifacts, fake Git, fake native
identity and fake observer failure; they do NOT start tracing, sample a real
process, instantiate/process Vision, decode video, execute observer, Replay or
benchmark. The only test subprocess is the explicitly permitted PS parser.

## 9. Output scope, export and remaining decisions

13 existing files modified; 6 files added including this report. No file removed.
Only tools/a1a_stage_a and tests/unit/tools/test_a1a_stage_a changed. The before/
after table below records every modified file. This report's own hash is in the
ZIP member manifest to avoid self-reference.

The independent export is named
a1a_stage_a_corrective_pass_2_independent_review.zip and lives outside the worktree
in TEMP. It includes all preparation tools/tests, both corrective reports,
required existing Vision/config source dependencies, relevant A1a references,
exact test logs, Git/environment evidence and complete SHA256 member inventory.
No .venv/cache/video/GT/Golden/secret/actual measurement output is included.
ZIP hash and byte-identity/CRC/member verification are reported in the conversation
and an external receipt, not embedded circularly into the ZIP's own contents.

Remaining open gates / Owner decisions:
- ChatGPT independent review of Pass #2 (all closures above remain review pending).
- Genuine source PTS/decode semantic verification plus separate independent review.
- Snapshot resource policy/capability (still NOT_EVALUATED, blocks overall COMPLETE).
- Approve every sampling/range/GC/warmup/repetition/safety budget and Ready timeout.
- Approve local-ingestion versus source-cadence baseline timing interpretation.
- Windows stable-handle, QPC/phase concurrent I/O, Ready publication and native
  integration remain unexecuted; parser/fakes do not validate live behavior.
- Cooperative runtime checks are not native-call preemption or a hard OS quota.
- Finalization byte planning retains serialized data in Python memory; it is not
  a validated bounded-memory streaming implementation. No memory claim is made.
- No real execution approval exists; real output root remains absent.
- No A1a Stage B/C, core Remediation or Plan 5 execution is authorized by this pass.

PREPARATION_CORRECTIVE_PASS_2_IMPLEMENTED
UNIT_TESTS_VERIFIED
MEASUREMENT_NOT_EXECUTED
M03_A_NOT_EXECUTED
STAGE_A_NOT_COMPLETED
PLAN_5_NOT_STARTED

STOP for independent review.


## 10. Modified files — exact before/after SHA256

| Worktree-relative file | Before | After |
| --- | --- | --- |
| tests/unit/tools/test_a1a_stage_a/test_corrective.py | 6dc7a4bc25545c33d9c2e61c9693167c709003caeba23eeed430a8fd1bfbb4e1 | 8f21c21d85e0564492300f30e90ac0a7d3edd82c95c06fd087cb99f741b1d6f2 |
| tests/unit/tools/test_a1a_stage_a/test_m03a_safety.py | 36a62ca32831d3f83c27c71000e4ef6144fc4b91996af96fb33ccb126bbb4833 | 2258ad5fde567c2c8dd14afec800b88c5195ab2c3950ec26569bf20db80c2e0a |
| tools/a1a_stage_a/README.md | 8c9f0724d4bdc00e85aa8be287bbdbd91fea12ab708a12c71c9de71ad7b62eea | e9a33bb82060e43355a312f4de7e8db93b9b1ce01a45c1a6ba96417ebdd21077 |
| tools/a1a_stage_a/csv_evidence.py | 87badecfcfced12a5797c6979d44aa9d556690a21285ea7fb2a806c81515fe46 | ac52661e615aa868168abb28d9c6078c429379453967a9c24f1c793ad8f9fdfc |
| tools/a1a_stage_a/m01_m02.py | 941fdf1b572a3ed10961c339e85f7297de78f65db28072b3348023fd43b1298f | f5912e20ab3a9e931067b595d149529998f12330439ee6ddc0edc210bf7e110a |
| tools/a1a_stage_a/m03a/README.md | f6317c79a14c549522710e60e443bc73f018d9e6d6db961618190fd0492a1918 | 37d2ee742310d7ecea0450b0be1b9f0ef946c144d3e6c6db579035069d5edc6f |
| tools/a1a_stage_a/m03a/config.py | ea62de7594f171ce606600ec81bc08f9473bcef96859baa18a8945edbe9a5cca | e43547205d40706a03141a64e5017037fcc802b22d30cf759140adef88088576 |
| tools/a1a_stage_a/m03a/finalizer.py | 16b0103841d6173cf8d5b484f1b594d25b990a604b195f0d5ace099471ab02c8 | 5497a8385757288ca7f10b00ab394e626d17fd3394f626a13e5a5f57f42ad9b7 |
| tools/a1a_stage_a/m03a/metadata.py | 479722fc8294aba607b751b710ce04789377554efce37503dfaada26c44ea818 | e880e71c8e1092fbaa15106e62f11e956cff6bf520e57be1dbbb150fe889983f |
| tools/a1a_stage_a/m03a/observer_gate.py | 6dc286f35d1b50e643f30887a95d21063b32abf27dda264cafac3760a18209e4 | 937480daa6d50c682d5cb824a8fd6fef748eb184c38ab52ccd1d50979486c117 |
| tools/a1a_stage_a/m03a/observer_model.py | 001aa008cb0a68f3220d502bed92750ce149a46f8b37b7458293ceae27fdf542 | ebba05a7c776b8a49534f2e4858202a3181845d31be1dba959b1db95b001bfde |
| tools/a1a_stage_a/m03a/process_observer.ps1 | 2173b3cd70f0dc7635333f68c36a2b8c62d5d86a84759ea6f140b82f43fcd6b0 | 1c27e2a0da43fb7c57c5a2f395da3a0f384e138d1d2d49f6e6e768cfe03e0814 |
| tools/a1a_stage_a/m03a/runtime.py | 5addf6ba81f33a72641b3136c260de44db7931f32625ab05e977d187bdcd3879 | 833bbfbbf0b78faa61f6589bd922075ddf4e264ea3e92e3f8c149a95cf1f6edd |

## 11. New files — complete inventory

- tests/unit/tools/test_a1a_stage_a/test_corrective_2.py — f8f40d25384d1cea6db9c7721a46ffb062b279e4ed763d31bcbbe5625fde7f91
- tools/a1a_stage_a/m03a/contracts.py — 3fdee52ae845368be7181dc48b64d7e3216e68da49a55c87b9873ae595961c98
- tools/a1a_stage_a/m03a/handshake.py — d9d67dd87723319be0e95319ae5ff8b4e261449ab403802edf9be83daa89b5e3
- tools/a1a_stage_a/m03a/pts_evidence.py — 422c14592ccdfccb0a885e790faaa6f651ea226ccb9dc2cf999177ce678000b2
- tools/a1a_stage_a/schema/pts-verification-v1.schema.json — c4b5ad3ffb21c4fe888c159121606d9ec01f1c53d6cc0fe4d1c202227129a402
- tools/a1a_stage_a/CORRECTIVE_PASS_2_REPORT.md — see ZIP manifest

## 12. Original 20 untracked files — before = after

| File | SHA256 |
| --- | --- |
| tests/unit/tools/test_candidate_failure_analysis.py | dc0cdaa73ff2b35ab0e0501f8971a72b0a174030a3d5c7f51a8b2db1e2d861a4 |
| tests/unit/tools/test_gt_annotation.py | 0713cdc2c6729dd7c271eadd51865f57e26193e5ef852caebab82b03eb90dbce |
| tests/unit/tools/test_real_footage_pilot.py | 26cc7929616cbb0b2e5c513de724382a3032ca1fe4f7aa344bbd09feed994cc5 |
| tests/unit/tools/test_stage_b_pilot.py | 41edeadca644d60af8506405b4090ec5074396856b8d245d9879be11fb369940 |
| tools/annotation/annotation_viewer.py | 004bf0383548fcd3c64607fc080f1e472b7d2c209a141bbee7876681fceb1edf |
| tools/annotation/gt_validator.py | 655fd229a34804842d4b6bd9ab8de7b401c6276147cfdb0de16e01989080ebcd |
| tools/annotation/package_workflow.py | e8af3ee5daf4a484bf8c38d6e283a2cdd08a60150725a10cc5093a17af8847a9 |
| tools/vision/candidate_failure_analysis.py | 68cfef8b78f84fde9ad61fec166e0a2e836968cc31d47e4fc513b0a7660d844b |
| tools/vision/real_footage_pilot.py | 482cb7f65da1bb7798b237e361c60486fffa2ab4848b0c296da2498764c0e113 |
| tools/vision/stage_b_pilot.py | fe3725c004aaf2e83417507f9d30afd129506f08acfa5bb55c896ec7dbc665b2 |
| tools/annotation/workflow/annotation_guide_zh.md | b2de63179b9f22c6f2cfb6fa62a8139f8318392cd766eb21927c2df5586439c6 |
| tools/annotation/workflow/canonical_cards.csv | e4beb46ead4463d01af818c957cf35eff645056f3c354f50aea56623e82f3365 |
| tools/annotation/workflow/evaluation_protocol.md | e7ded0961836c62a3f4e39c5e7c17106e41b630977d23382525078c3b0d97b48 |
| tools/annotation/workflow/ground_truth_blank.csv | cc3a99d9fa0dfb961464edb09cf415ea1691ea512ed286eea4cddf3ac09e5c3b |
| tools/annotation/workflow/ground_truth_example.csv | 19be8b718902193ca4467c76bbe13bce85a6611e3bf634a4be282228cb2e083d |
| tools/annotation/workflow/gt_schema.md | 05b03888653bdc867bbdbc567c63de9a8fea794630ab57ae1f7336036bf08409 |
| tools/annotation/workflow/README.md | 8c1a0a7f393778362e7c601e5ad8085620b5f975e07a5b5192969453fd9602be |
| tools/annotation/workflow/start_annotation.cmd | 9ad78f58ae42b220c8c819672930a6f8bc445a30f13ab3281bb2f19f21486924 |
| tools/annotation/workflow/validate_gt.cmd | 8e8a7c8e0cbda90549667a168d1c03fcbb5996957269dee815b4b0aab38110d9 |
| tools/annotation/workflow/verification.json | 9be12c22c9642583d0776cb467707fa244d32764e0223549855e24a30929e60a |

## 13. Explicit memory CSV columns (ordered)

```text
record_sequence,measurement_id,record_type,evidence_kind,input_kind,recognition_mode,run_id,approval_sha256,sample_source,phase,repetition,source_frame_index,source_pts_text,source_pts_ns,observed_monotonic_ns,observed_at_utc,observer_timestamp_ticks,observer_timestamp_frequency,target_pid,target_creation_filetime_100ns,python_current_bytes,python_phase_peak_bytes,python_repetition_peak_bytes,python_whole_run_peak_bytes,process_working_set_bytes,process_private_memory_bytes,process_peak_working_set_bytes,source_references_json,coverage_json,missing_reasons_json,measurement_stage,implementation_revision,accounting_method,accounting_method_version,sample_id,sample_sequence,sample_time,dedup_scope,shared_allocation_policy,ownership_scope,native_coverage,excluded_allocations,serialization_copy_policy,allocator_status,gc_status,observer_status,uncertainty,metadata_references_json,observer_timestamp_clock,observer_monotonic_timestamp,observer_monotonic_ns,driver_monotonic_ns,phase_event_sequence,phase_event_monotonic_ns,repetition_id
```
