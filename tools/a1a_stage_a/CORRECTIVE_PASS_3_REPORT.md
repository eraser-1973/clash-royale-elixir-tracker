# A1a Stage A Preparation — Corrective Pass #3

Date: 2026-11-18 (Asia/Shanghai). Preparation implementation only; independent
ChatGPT review remains pending. This report is not execution authorization.

## 1. Baseline and scope

- Worktree: `D:\皇室战争\.worktrees\plan4-vision-baseline`.
- Branch: `feature/plan4-vision-baseline`.
- HEAD before/after: `f014e927ba47dbab6598917e45b3f5fa745f2494`.
- Pass #2 archive SHA256:
  `945c48cbb5406db0011c83e804b24f319cf925943f8dcf200fe6de65df3274fb`.
- Archive contains 33 preparation/test files, not the task's stated 27. The archive
  is the comparison baseline; this count discrepancy was disclosed, not silently
  treated as missing files. Before-edit verification was completed in the earlier
  portion of this same task. The final comparison is also exported.
- Only `tools/a1a_stage_a/` and `tests/unit/tools/test_a1a_stage_a/` changed.
  The detailed before/after table below compares exact bytes against Pass #2.
- Original 20 untracked files remain byte-identical. Both older corrective
  reports remain unchanged. Production tracked/staged diffs are empty; existing
  untracked files remain. No clean-tree claim is made.
- Owner clarified that isolated pytest temporary synthetic manifests are allowed.
  No real Owner approval manifest or actual measurement directory was created.

## 2. P0 correction closure — preparation evidence

| Finding | Implemented correction | Evidence / limitation |
| --- | --- | --- |
| P0-01 Finalizer bypasses PTS | Actual source sample rows trigger full `require_verified_pts` before canonical acceptance. Invalid PTS forbids canonical CSV; source rows/files remain and counts are reported, with explicit INCOMPLETE. | `m03a/finalizer.py`; unverified/missing/tampered report/review and damaged per-frame regressions in `test_corrective_3.py`. |
| P0-02 Finalizer omits Ready | Samples or successful terminal claims independently require Ready. Validate identity/version/hash/sampling and the entire actual first observer CSV row. | `m03a/handshake.py`, `finalizer.py`, `process_observer.ps1`; outer-field and first-row metric/time mutation tests. No native observer execution. |
| P0-03 Original mapping binding | v2 gate binds approved two-column source mapping, exact conversion, frame scope and documented rational base to per-frame evidence and independent review. | `m03a/pts_evidence.py`, `schema/pts-verification-v2.schema.json`; rehashed semantic mismatch tests. Genuine PTS remains unverified. |
| P0-04 Time semantics B | Pure source-PTS affine clock, per-repetition anchor, injected through existing Pipeline keyword and used in packet timestamp. | `m03a/virtual_clock.py`, `runtime.py`; integer/fake-clock tests and AST integration checks. No real Pipeline instantiated. |

Closure means implemented and isolated-test verified, not independently accepted
or demonstrated against native Windows execution or real decoding.

## 3. P1 correction closure

| Finding | Implemented correction | Evidence |
| --- | --- | --- |
| P1-01 Peak reset attribution | Preserve counters before each reset in append-only `peak_reset_events.jsonl`; reset before initialization and post-release sampling, after warmup sample; no stable-sample reset. Whole peak is max, never sum. | `phases.py`, `runtime.py`; fake peak/reset regressions. |
| P1-02 Phase lifecycle | Explicit deterministic `PhaseState`, strict event time/sequence and repetition order, terminal WHOLE_RUN, no duplicate PRE. Zero stable samples yields INCOMPLETE reasons. | `phases.py`, `contracts.py`, observer phase parser; valid/invalid lifecycle and sample-reference regressions. |
| P1-03 CSV identities | Preserve existing columns; explicit run/schema identity, independent authored source sequence/PTS, blank reasons; no inferred source identity. | `m01_m02.py`, `csv_evidence.py`, adapted legacy tests plus new tests. |
| P1-04 Missing reasons | Required fields cannot be blank. Source-specific non-applicable values must be blank with exact permitted codes; non-null fields cannot have missing reasons. | `csv_evidence.py`, `contracts.py`, `observer_gate.py`, observer writer; both-source mutation tests. |
| P1-05 Compatibility allocations | Remove `PipelineConfig()` default probe; inspect dataclass field defaults and the inspected literal-dict preprocessing factory. Only actual per-repetition Pipeline construction remains. | `runtime.py`; AST tests, production source unchanged. |

## 4. PTS evidence binding and current external blocker

The inspected original generator schema is exactly `frame_index,video_time_s`
(`tools/annotation/package_workflow.py`). No extra original CSV columns are
invented. `read_source_mapping` reads synthetic representations in tests and, in
future execution only, the approved real mapping. Original text is preserved;
Decimal seconds convert to integer nanoseconds with ROUND_HALF_EVEN. No tolerance,
FPS reconstruction or alternative rounding rule is added.

Approved mapping entries and evidence must agree exactly over
`[first_frame,last_frame_exclusive)`: indexes, converted source PTS, decoded PTS,
strict ordering, no duplicates/missing indexes. Tests deliberately recompute valid
artifact hashes after semantic changes, proving this is more than a stale-hash check.

v2 adds `timestamp_mapping_metadata_reference`: a hashed external metadata object
with schema_version=1, source/video hashes, rational source_time_base and a hashed
documentation_reference. Time-base equality uses integer cross multiplication.
The prior v1 schema remains immutable historical evidence; the current gate
requires v2. These are preparation contract changes, not production DTO changes.

Existing generation code says container timebase was not independently probed
(`tools/vision/real_footage_pilot.py`). Decimal seconds alone do not establish the
container rational base. Missing genuine evidence therefore remains
**PTS_MAPPING_UNVERIFIED**. No real mapping, verifier or decoder was executed.
Structural hashes cannot establish decoder semantics, document truth or reviewer
identity; a separate independent review artifact remains mandatory.

## 5. Virtual clock and per-repetition integration

```text
virtual_capture_monotonic_ns = virtual_clock_anchor_monotonic_ns
                            + (source_pts_ns - source_pts_origin_ns)
```

Origin is the first processed PTS in the same approved frame range. Anchor is the
actual local timestamp of that repetition's PRE_WARMUP. Pure `SourcePtsVirtualClock`
has explicit integer inputs, no clock reads/sleeps/pacing/floats, rejects calls
before first frame and duplicate/regressing/invalid PTS, and preserves gaps exactly.
The first frame must equal the declared origin. Its callable returns current virtual
time, not elapsed local runtime.

Every repetition constructs a new clock and Pipeline. Rep 0 uses the pre-Ready
bootstrap PRE_WARMUP; the post-Ready initialization sample references that same
event. Later PRE_WARMUP follows previous POST_RELEASE_RETAINED. Immutable timeline
metadata in PRE binds anchor/origin/base/formula/version/repetition and mapping /
per-frame hashes. Phase emission and sample emission are separate operations.

Before each future process call: validate PTS, set virtual clock, construct packet
with its returned timestamp, then call the unchanged Pipeline. Existing
`VisionPipeline(..., monotonic_ns=source_pts_virtual_clock)` uses the same domain
for emitted_at. Production FramePacket, Pipeline, CandidateTracker, config public
API, thresholds, windows and stage perf_counter duration behavior are unchanged.

`source_pts_ns`, `pipeline_capture_virtual_ns`, `driver_monotonic_ns`,
`observer_monotonic_ns` and `phase_event_monotonic_ns` remain distinct.
Virtual emitted_at is NOT actual local processing completion. Configuration and
environment sidecars explicitly disclose the policy, formula and this limitation.
Pipeline lifecycle timing now follows original frame gaps even during accelerated
offline execution; no sleeps or cadence simulation. Actual offline duration may
differ from source duration. This is an approved M03-A-only policy, not an open
Owner decision or a production timing change.

## 6. Peak boundaries and phase machine

PRE_WARMUP resets before construction, then samples initialization. Warmup boundary
records peak then resets. Stable interval samples preserve peak. Decoder/Pipeline
are released before REPETITION_RELEASED. Approved GC precedes post-release reset
and sampling. Current/peak values are saved before every reset, including old
boundary peaks; old interval values are not attributed as the next phase's peak.
Whole-run peak is max of observed/preserved peaks. Sampled current is not an
instantaneous peak; process peak working set remains process-lifetime. Instrumentation
and serialization costs remain disclosed; no subtraction-based fictitious total.

```text
START -> PRE_WARMUP(0) -> WARMUP_COMPLETED(0) -> STABLE_SAMPLING(0)*
 -> REPETITION_RELEASED(0) -> POST_RELEASE_RETAINED(0)
 -> [same lifecycle for subsequent repetitions]
 -> WHOLE_RUN -> TERMINAL
```

Strict increasing local phase timestamps and exact sequence/repetition are required.
Only one terminal WHOLE_RUN; no following events. Incomplete prefixes and zero
stable samples remain explicitly INCOMPLETE. Every accepted sample references an
existing same-phase/repetition event no later than the sample's local observation.
Virtual timestamps are never compared with local observer time.

## 7. CSV and missing-reason contracts

M01 and M02 add explicit run_id/schema_version/source_sequence/source_pts_ns while
preserving existing columns. Record sequence is export identity, not source
sequence. Missing source fields use NO_AUTHORED_SOURCE_REFERENCE; no row-order or
frame-index inference. M01 stays SYNTHETIC_STRUCTURAL_TEST. M02 preserves row
evidence_kind; M07 stays MODEL_ONLY. Serialized sizes remain payload/framing costs,
not actual buffer measurements or deep-memory estimates.

Memory CSV adds `pipeline_capture_virtual_ns`. DRIVER_PYTHON requires Python metrics,
driver local time and identity; external process/QPC fields are not applicable.
EXTERNAL_PROCESS requires process metrics/QPC fields and identity; Python/driver/
frame fields are not applicable. Non-frame driver boundaries may use NO_FRAME_CONTEXT;
stable driver samples require complete source context. Every blank has an exact
permitted reason; required metrics cannot use missing codes. Known zero remains
zero, unknown never becomes zero. Non-applicable non-null values are errors.

Allowed memory reason codes: NOT_APPLICABLE_TO_DRIVER_PYTHON,
NOT_APPLICABLE_TO_EXTERNAL_PROCESS, NO_FRAME_CONTEXT,
OPTIONAL_DIAGNOSTIC_NOT_RECORDED. No generic fallback.

## 8. Finalizer integration and failure evidence

Manifest bytes and SHA, target identity, source/tool/input/config hashes, output
scope and explicit resources remain prerequisites. Actual rows require complete
reviewed v2 PTS and original mapping validation before canonical acceptance.
Ready independently verifies actual first observer row, identities, observer file
hash/version and sampling hash, then terminals/counts/references/metadata/phase/
clocks/accounting contracts and budgets are checked.

If PTS fails, no rows are accepted or relabeled. Source evidence remains unchanged,
row counts remain visible, result is INCOMPLETE/PTS_MAPPING_UNVERIFIED, dependent
sample validation is NOT_EVALUATED_PTS_BLOCKED. Ready/terminal checks still run;
no canonical CSV is emitted. A damaged per-frame hash previously caused a later
phase-reference exception; the new regression and fix ensure explicit blocked
completion is returned/persisted when budget permits. Valid-PTS malformed sample
rows still fail before writes. Malformed authorization/identity may fail closed
without emitting completion; lack of completion never means success.

No rows + unverified PTS is allowed only as INCOMPLETE. Missing/invalid Ready with
rows or successful completion claims forbids canonical output. Source files are
not deleted. Exclusive no-overwrite and no-directory-creation remain. Exact planned
bytes are checked against total and finalization budgets, manifest written last;
if even completion cannot fit, return explicit INCOMPLETE without writing. Full
allocation snapshots stay NOT_EVALUATED, preventing overall M03-A COMPLETE.

## 9. Tests, static checks and evidence limitations

Only authorized pytest command (workdir above):
```powershell
.\.venv\Scripts\python.exe -B -m pytest --noconftest -p no:cacheprovider tests/unit/tools/test_a1a_stage_a -q --tb=short
```
Final result: **212 passed in 23.64s; 0 failed, 0 skipped**.
Python 3.13.9 (Anaconda); pytest 8.4.2; parser host PowerShell 7.6.9.
All tests use synthetic fixtures/fake clocks/process metadata/temp artifacts.
No actual allocation sampling, native observer, decoder or Pipeline executed.

Preserved complete additional RED output: 1 failed, 207 passed in 22.85s, proving
the damaged per-frame finalization regression (`artifact reference mismatch`).
After its fix: 208 passed in 24.37s. Four further static/phase-reference checks
then passed in the final 212-test run. Initial earlier RED/GREEN cycles reported
40 failed/141 passed, 181 passed, then 1 failed/206 passed; complete raw outputs
from that earlier context were not retained in persistent export storage. They
are historical notes only, not reconstructed/fabricated raw evidence. One interim
new test had an incorrect dictionary key and was corrected before the retained
behavioral RED. The retained RED proves the actual code defect, not that typo.

Additional checks: 28 Python files AST-parse successfully; three JSON schema files
parse successfully (not a third-party schema-engine validation); PowerShell
Language.Parser::ParseFile passes without executing the observer; `git diff --check`
passes. Git diff does not inspect untracked files. Hash inventories and AST parsing
provide complementary evidence, not a replacement full-suite claim.

The review ZIP includes exact final/retained RED output, commands, versions, static
evidence, source inventory and hash verification. No full repository tests were run.

## 10. External blockers and remaining Owner decisions

- Independent ChatGPT review of this preparation remains required.
- Genuine decoder/current-frame PTS verification, documented rational source base
  and separate independent evidence review remain absent/unverified.
- Native Windows observer/driver integration is not evaluated by synthetic tests.
- Snapshot resource policy remains blocked; allocation_snapshots=NOT_EVALUATED.
- Future execution approval, source/config hashes, frame range, warmup/repetitions,
  sampling/GC policy, runtime/private-memory limits, Ready timeout/poll interval,
  output/terminal/finalization budgets and approved parent creation remain explicit
  Owner decisions. No numeric experiment defaults were invented.
- Source-PTS virtual semantics B is already approved; do not reopen that choice.
- No real approval file/run directory, no dependency installation, no Git mutation,
  no real video/GT/Golden reading, no Stage B/C, Remediation or Plan 5–7 execution.

## 11. Status

```text
PREPARATION_CORRECTIVE_PASS_3_IMPLEMENTED
UNIT_TESTS_VERIFIED
SOURCE_PTS_VIRTUAL_TIMELINE_PREPARED
PTS_MAPPING_UNVERIFIED
MEASUREMENT_NOT_EXECUTED
M03_A_NOT_EXECUTED
STAGE_A_NOT_COMPLETED
PLAN_5_NOT_STARTED
```

Stop for independent review. ZIP SHA256 is recorded outside this report to avoid
a report/archive self-hash cycle. The report's own final SHA is in ZIP manifest.

## 12. Before/after SHA256 and file inventory

The following table is generated from Pass #2 archive bytes and current files.
Unchanged files remain included in the archive and machine-readable inventory.
The new report's self hash is excluded from its own text, recorded in ZIP manifest.

| File | Before SHA256 | After SHA256 |
| --- | --- | --- |
| tests/unit/tools/test_a1a_stage_a/test_corrective.py | 8f21c21d85e0564492300f30e90ac0a7d3edd82c95c06fd087cb99f741b1d6f2 | 65e336a7f424be63d3eea60a44dfbc27cae7b3cae35b521f6aa8f515643d5537 |
| tests/unit/tools/test_a1a_stage_a/test_corrective_2.py | f8f40d25384d1cea6db9c7721a46ffb062b279e4ed763d31bcbbe5625fde7f91 | cb0fe5bf744ad22621a89570d170a8b678c822da595a8a211cb39837c7e38d52 |
| tests/unit/tools/test_a1a_stage_a/test_corrective_3.py | NEW | 40da6439118c19b56c6e870205c40ebabfffa187816f57d455d025634f23b125 |
| tests/unit/tools/test_a1a_stage_a/test_m01_m02.py | e56146ff25f21658facbacf47bc3b3dcc259c6f310f89410f436596edc83a612 | c0ce562a573093fd439a3674947a8cc363700305f7409a32b0201d2e2104cf79 |
| tools/a1a_stage_a/README.md | e9a33bb82060e43355a312f4de7e8db93b9b1ce01a45c1a6ba96417ebdd21077 | 05a2c7603e56ca3893d0be4752abd460054b92ff2a5b54aca750edc96d7d3c6f |
| tools/a1a_stage_a/csv_evidence.py | ac52661e615aa868168abb28d9c6078c429379453967a9c24f1c793ad8f9fdfc | 7a0e994def1b66aa4e2f093d2eaab926f4036fbb96c9c1279e90c0706b862809 |
| tools/a1a_stage_a/m01_m02.py | f5912e20ab3a9e931067b595d149529998f12330439ee6ddc0edc210bf7e110a | c1f24d9d9f295c20cf162d08ec9e45423b8bcd60e30069b8fd9bb57fe9f93d06 |
| tools/a1a_stage_a/m03a/README.md | 37d2ee742310d7ecea0450b0be1b9f0ef946c144d3e6c6db579035069d5edc6f | 6cbabf98566da50914c8e4f0878647a1ff967bcb507489d2d4dc376a2f0f6a73 |
| tools/a1a_stage_a/m03a/config.py | e43547205d40706a03141a64e5017037fcc802b22d30cf759140adef88088576 | 2f016d18aa5f56a8fcb773b525e4769718de6ca32e5fbb3d830efa8935d95106 |
| tools/a1a_stage_a/m03a/contracts.py | 3fdee52ae845368be7181dc48b64d7e3216e68da49a55c87b9873ae595961c98 | 79f9b02d228723dc119bc9cb73f20c5cb596f47e89a5cd232a8ad0e8ab4e7f34 |
| tools/a1a_stage_a/m03a/finalizer.py | 5497a8385757288ca7f10b00ab394e626d17fd3394f626a13e5a5f57f42ad9b7 | 9f837c17e2558cacedf63fcbc1f3b787a937ac9299a08ad598ab9ad710007fc1 |
| tools/a1a_stage_a/m03a/handshake.py | d9d67dd87723319be0e95319ae5ff8b4e261449ab403802edf9be83daa89b5e3 | 6ea2a170564211b68913d69f819e6bd9227860e8f8db9b55de0350f50d1f17ba |
| tools/a1a_stage_a/m03a/observer_gate.py | 937480daa6d50c682d5cb824a8fd6fef748eb184c38ab52ccd1d50979486c117 | 5e2b71d2b1f193d1632589c6cfb4f0fa2b4f79dd5753f81ce34ba45697c3f5b6 |
| tools/a1a_stage_a/m03a/phases.py | 0b309ce2dcf87750e27387101876bc97b5e9e1852e6cc5fd6f4d6480226cd93c | 9be7f2f0e7bad574d31bed73397d25b8dc39aac9aa5a9fd0555b195047fdfffe |
| tools/a1a_stage_a/m03a/process_observer.ps1 | 1c27e2a0da43fb7c57c5a2f395da3a0f384e138d1d2d49f6e6e768cfe03e0814 | 3cc928ae8523bbd692cc5086de6c21931153b6c0292bc6e6599bf08c7108d62c |
| tools/a1a_stage_a/m03a/pts_evidence.py | 422c14592ccdfccb0a885e790faaa6f651ea226ccb9dc2cf999177ce678000b2 | 38dd816ee12cc09e0727e3f6a1438897f7ad57c7af739b6d4cae3fbd0f43f094 |
| tools/a1a_stage_a/m03a/runtime.py | 833bbfbbf0b78faa61f6589bd922075ddf4e264ea3e92e3f8c149a95cf1f6edd | 401b593f9732f1227034bf10e2c9a91993fa56308aa9682201dff89fdc4bbe7b |
| tools/a1a_stage_a/m03a/virtual_clock.py | NEW | 5b92cb3b0ab520aa994719d9035c9b1d94300792fd051eee35e6cef40a8d1f19 |
| tools/a1a_stage_a/schema/pts-verification-v2.schema.json | NEW | cb0d4dee3969af9e44e9f6e17c992adfafb9ecf447f9d328c4ac6156a220664b |

New report: tools/a1a_stage_a/CORRECTIVE_PASS_3_REPORT.md (self hash in ZIP manifest).

### Original 20 preservation

| File | Before = after SHA256 |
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

Pass #1 report remains 628f3dc196d33d2721a0e2412cf226751c4957518b721e7dcb66917f7c23ae0b.
Pass #2 report remains 89ba5fee14fe7ca8398399caac7d66489a762c3b1e908cab1c0c03d3decab047.
