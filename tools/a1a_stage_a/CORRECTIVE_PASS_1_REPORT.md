# A1a Stage A Preparation Corrective Pass #1 — implementation handoff

Date: 2026-11-17, Asia/Shanghai. Independent reviewer: ChatGPT (pending).
Worktree: D:/皇室战争/.worktrees/plan4-vision-baseline
Branch: feature/plan4-vision-baseline
HEAD: f014e927ba47dbab6598917e45b3f5fa745f2494 (unchanged)
This is preparation code plus isolated tests, NOT Stage A execution/acceptance.

## Finding-by-finding resolution

| Finding | Implemented correction | Evidence |
| --- | --- | --- |
| P0-01 | Native query and Vision constructor helpers nested inside independently authorized execute scope; no module-level bypass | namespace/AST and missing-approval import-guard regressions |
| P0-02 | Explicit required REAL_FOOTAGE/SYNTHETIC video input_kind; STRUCTURED rejected; Owner declaration distinguished from independent UNKNOWN classification; full provenance roles | classification/metadata regressions |
| P0-03 | No take_snapshot call; old snapshot parameter keys rejected; snapshots NOT_EVALUATED; finalization remains INCOMPLETE | AST/config/snapshot-blocker regressions |
| P0-04 | One held process handle; PID/creation/approval/run binding; terminal counts/times/last sample/errors; distinct statuses; reserved terminal budget | parser-only PS checks and pure fake observer/session tests, no native execution |
| P0-05 | PTS_MAPPING_UNVERIFIED blocks before optional/native imports absent scope-bound verification report; original PTS text/frame index retained; no FPS/tolerance invention | fake decoder verification and missing-report tests |
| P0-06 | Canonical deterministic counts/sizes/memory CSV; JSONL only payload sizing; source categories preserved | CSV quoting/Unicode/null/zero/size and M07 classification tests |
| P1-01/02 | Per-frame entity x stream rows, denominator including missing frames, separate observed subtotal/full unknown totals | explicit 3-frame/24-row regression |
| P1-03/04 | record_sequence/type/evidence/input and actual UTF-8 payload/framing sizes; CSV table byte count separate | mixed MODEL_ONLY/synthetic serialization regression |
| P1-05 | Six phases, saved pre-reset values, repetition and derived whole-run peaks separate | pure PeakBook regression; no real tracing |
| P1-06/07 | Prepared environment/source/config/fixture/output metadata with UNKNOWN for unavailable observations; tracked/untracked/tool/input hashes | pure metadata tests, source inspection |
| Additional finalization | Driver then observer phase evidence, immutable sidecars, canonical merge, overall completion then manifest last | fake temporary-file crash/missing/invalid terminal/hash-completeness tests |

All changes await independent review. Tests do not establish Windows API/native
integration, decoder semantics, measurement validity or human authenticity.

## Tests actually executed

Only command:
```powershell
.\.venv\Scripts\python.exe -B -m pytest --noconftest -p no:cacheprovider tests/unit/tools/test_a1a_stage_a -q --tb=short
```

Final complete captured pytest output:
```text
.......................................................................  [100%]
71 passed in 0.60s
```

Initial corrective RED: 13 failed / 52 passed. Later targeted regression REDs
included missing nested manifest file (1 failed / 67 passed) and malformed
observer terminal acceptance (1 failed / 70 passed), each followed by GREEN.
No existing conftest/full suite, real Vision construction/process, video decode,
process sampling, replay, benchmark or PowerShell observer execution occurred.
Old observer prepare-mode execution test was replaced with parser-only checking.
Python AST/JSON parsing and PowerShell Language.Parser checks passed;
git diff --check passed, tracked/staged diff remained empty.

## Canonical CSV schemas

UTF-8/no BOM, QUOTE_ALL, ordered columns, LF record endings, invariant formatting.
Missing is blank with explicit reasons; known zero remains 0. No float coercion.

### raw_record_counts.csv

```text
record_sequence,record_type,measurement_id,evidence_kind,input_kind,frame_id,entity_kind,stream_kind,count,frame_status,component_status,denominator_frame_count,observed_frame_count,raw_components,occupied_filtered,prequalification_rejected,qualified_components,explicit_unclassified_prequalification,prior_presence_filtered,released_region_suppressed,capacity_rejected,admitted_new,other_qualified_rejected,explicit_unclassified_qualified,missing_reasons_json
```

### raw_record_sizes.csv

```text
record_sequence,record_type,evidence_kind,input_kind,payload_bytes,framing_bytes,serialized_bytes,serializer_version
```

### raw_memory_samples.csv

```text
record_sequence,measurement_id,record_type,evidence_kind,input_kind,recognition_mode,run_id,approval_sha256,sample_source,phase,repetition,source_frame_index,source_pts_text,source_pts_ns,observed_monotonic_ns,observed_at_utc,observer_timestamp_ticks,observer_timestamp_frequency,target_pid,target_creation_filetime_100ns,python_current_bytes,python_phase_peak_bytes,python_repetition_peak_bytes,python_whole_run_peak_bytes,process_working_set_bytes,process_private_memory_bytes,process_peak_working_set_bytes,source_references_json,coverage_json,missing_reasons_json
```


M01 rows are authored SYNTHETIC_STRUCTURAL_TEST, never actual Vision branch counts.
M02 preserves each record's classification; MODEL_ONLY never becomes synthetic.
CSV evidence-table bytes are not measured JSONL payload bytes or retained memory.
M03-A sidecars keep DRIVER_PYTHON and EXTERNAL_PROCESS rows distinct with blanks
for non-applicable fields. Sequences are scoped to sample_source, not silently
renumbered to claim temporal ordering.

## Execution/observer/PTS/snapshot boundary

No approval manifest was created. All sampling/resource/GC/warmup/range/repetition
parameters remain explicit future Owner choices, without experiment defaults.
Preparation/check cannot execute; optional imports and native helpers occur only
after the independent gate. Approval is operational, not proof of human identity.

Real VFR current-frame CAP_PROP_POS_MSEC semantics were NOT verified here.
Execution stays blocked as PTS_MAPPING_UNVERIFIED until independent hashed mapping
evidence binds inputs, actual OpenCV/backend and exact comparison semantics.
There is no invented decoder tolerance and no video was opened.

Full allocation snapshot memory is not bounded by export limits. Snapshot support
remains NOT_EVALUATED pending a separately reviewed resource policy. No snapshot
or empty snapshot directory exists. This blocker prevents overall M03-A COMPLETE.

Observer uses stable native handle reads and checks initial creation FILETIME,
not repeated PID lookup. Terminal NORMAL_TARGET_EXIT additionally requires matching
driver completion. Errors/limits/missing records cannot mean success. Data and
terminal output budgets are separate. IO failure or inadequate configured terminal
reserve can prevent terminal persistence; absence must be INCOMPLETE, never normal.
No actual Windows observer was executed; native integration is unverified.

## Memory phases

PRE_WARMUP -> WARMUP_COMPLETED -> STABLE_SAMPLING -> REPETITION_RELEASED ->
POST_RELEASE_RETAINED, plus WHOLE_RUN. Capture pre-reset values before reset_peak;
preserve them in rows. Whole peak is derived from phase observations before resets.
Current samples are not instantaneous peaks. Process lifetime peak remains
distinct from repetition Python peaks. Imports/probes may precede tracing.
Named-root shared array backing is deduplicated, not a general deep-heap estimate.
Native/decoder/serializer/observer overhead is disclosed, not fictitiously summed.
Safety limits remain cooperative between native calls, not hard OS preemption.

## Two-phase finalization

1. Driver writes driver_completion.json and driver_memory_samples.csv.
2. Observer writes observer_completion.json and observer_memory_samples.csv.
3. Separately approved finalizer requires existing run; never creates it or runs
   Vision/decoder/sampling. Core tests pass explicit synthetic manifest mappings
   in memory, never approval files.
4. Verify identities/statuses/terminal fields/counts; merge sidecars without mutation.
5. Write completion.json. Current snapshot blocker forces INCOMPLETE.
6. Write output_manifest.json LAST, covering every actual file except itself,
   including nested same-named sidecars. Existing outputs are never overwritten.

## Files modified — full before/after SHA256

Paths below are relative to the worktree; source bytes outside the allowed trees
are unchanged. Report's own hash is supplied by the review ZIP manifest, avoiding
a self-referential checksum.

| File | Before | After |
| --- | --- | --- |
| tests/unit/tools/test_a1a_stage_a/test_m01_m02.py | b768ec3768d7f2746fbf845bb9f787576ff0961cabacaf90e6b90ce218e6bfd1 | e56146ff25f21658facbacf47bc3b3dcc259c6f310f89410f436596edc83a612 |
| tests/unit/tools/test_a1a_stage_a/test_m03a_safety.py | d76528baee826b44d88c74e66673e14cf0ede83335038d7df144a3a52486ad83 | 36a62ca32831d3f83c27c71000e4ef6144fc4b91996af96fb33ccb126bbb4833 |
| tools/a1a_stage_a/m01_m02.py | 2213465d7f177124df01f6cbee065ac403797bea256748034b758a135713d03a | 941fdf1b572a3ed10961c339e85f7297de78f65db28072b3348023fd43b1298f |
| tools/a1a_stage_a/provenance.py | 9489b0c61a543555b771a7bba4cdddbebb1e762a150e7afbe608cda72875a891 | 6d8133afbd80a54a1f5aac74e52f29722c42602c5294dcd02b153d32be96848c |
| tools/a1a_stage_a/README.md | 54f8e35eacab97ca7d0883efcfbf0bf3bed3f75d75a98ff34cb6a84bbee77f68 | 8c9f0724d4bdc00e85aa8be287bbdbd91fea12ab708a12c71c9de71ad7b62eea |
| tools/a1a_stage_a/m03a/config.py | db9401d289ab1fe57c67da7674fba293e317627a430b6757c9586daedb1c983c | ea62de7594f171ce606600ec81bc08f9473bcef96859baa18a8945edbe9a5cca |
| tools/a1a_stage_a/m03a/observer_gate.py | bb7dbdb84c932cd57ff1baf9cf714a1dce2e654ff4085dcfa55b9edd8c265e2f | 6dc286f35d1b50e643f30887a95d21063b32abf27dda264cafac3760a18209e4 |
| tools/a1a_stage_a/m03a/process_observer.ps1 | d77f1de34a397249457305bbcc4d363d316d7941e2fbc6be5b7dce53bc5dd4da | 2173b3cd70f0dc7635333f68c36a2b8c62d5d86a84759ea6f140b82f43fcd6b0 |
| tools/a1a_stage_a/m03a/README.md | afe4f628c169650f171807ae248a6d876e40254d46a605d169bb9a23bdbb6f3a | f6317c79a14c549522710e60e443bc73f018d9e6d6db961618190fd0492a1918 |
| tools/a1a_stage_a/m03a/runtime.py | e17ea9b03c5ae93642261a1c42e8913d96c8323fff09ec7389d6c64ac796e6bf | 5addf6ba81f33a72641b3136c260de44db7931f32625ab05e977d187bdcd3879 |

## Files added

- tests/unit/tools/test_a1a_stage_a/test_corrective.py
- tools/a1a_stage_a/csv_evidence.py
- tools/a1a_stage_a/m03a/finalizer.py
- tools/a1a_stage_a/m03a/metadata.py
- tools/a1a_stage_a/m03a/observer_model.py
- tools/a1a_stage_a/m03a/phases.py
- tools/a1a_stage_a/CORRECTIVE_PASS_1_REPORT.md (this report)

## Original 20 untracked files — verified byte-identical

| Original path relative to worktree | Before SHA256 = After SHA256 |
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

No reset, checkout, clean, deletion, branch/worktree creation, stage, commit,
merge or push occurred. No dependency was installed. No production source, test
outside the authorized preparation directory, configuration, GT, Golden,
specification, register, ledger or historical evidence was changed.
Only authorized Stage A preparation trees changed. The requested review ZIP is
exported to TEMP, outside the repository. Other temporary files are only the
explicitly permitted synthetic pytest fixtures, not real measurement outputs.

## Remaining blockers and Owner decisions

- ChatGPT independent code review is pending.
- Independent original-VFR decoder mapping verification is absent.
- Full allocation snapshot resource policy remains blocked.
- Select/approve all sampling, range, GC, warmup, repetition and safety budgets.
- Explicit adequate terminal/finalizer budgets and storage/permission review.
- Owner's real execution approval remains separate from this preparation pass.
- Windows native observer, video decoder, full runtime and live resource behavior
  remain unexecuted; fake tests/parser checks are not substitutes.

PREPARATION_CORRECTIVE_PASS_IMPLEMENTED
UNIT_TESTS_VERIFIED
MEASUREMENT_NOT_EXECUTED
M03_A_NOT_EXECUTED
STAGE_A_NOT_COMPLETED
PLAN_5_NOT_STARTED

