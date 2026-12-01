# M03-A external driver — corrective preparation, not execution

## Authorization boundary
The only execution entry is execute_approved, which independently calls authorize
before importing optional libraries. Native process queries, pipeline constructor
and decoder helpers are defined only inside that authorized invocation. Renaming
module-level functions was not used as the security boundary. Pure PTS conversion,
metadata projection and named-root object ownership estimates do no native work.

driver prepare/check defaults never import Vision/OpenCV/NumPy, instantiate or
process a frame, create a directory, start tracing, launch a process observer or
write measurement evidence. No approval manifest exists in this deliverable.
Local approval fields are an operational gate, not cryptographic proof of human
identity. Execution still requires explicit Project Owner approval outside code.

Expected worktree D:/皇室战争/.worktrees/plan4-vision-baseline;
feature/plan4-vision-baseline;
HEAD f014e927ba47dbab6598917e45b3f5fa745f2494.
Actual inspected APIs remain VisionPipeline(profile,recognizer,config,monotonic_ns=clock),
process(FramePacket), FramePacket.create and existing fixed profiles/configs.
No PilotRunner, FrameReplay, tracker replacement or monkey patch is used.
Only recognition-disabled baseline is prepared; this condition is independent
of whether the approved video is REAL_FOOTAGE or SYNTHETIC.

## Required future approval (field specification, not an approval example)
All previous source/tool/config/input hashes and explicit resource/sampling/GC/
range/warmup/repetition fields remain required. run_id is additionally mandatory
and must equal the output_directory basename. Existing schema-v1 manifests missing
the new mandatory preparation fields are deliberately rejected; none was issued.
input additionally requires input_kind=REAL_FOOTAGE or SYNTHETIC,
classification_source=OWNER_DECLARATION, and pts_mapping with status,
verification_path and verification_sha256. STRUCTURED never reaches the decoder.

sampling contains every_n_frames, tracemalloc_nframe, observer_interval_ms,
ready_timeout_ns and ready_poll_interval_ns. All are explicit Owner decisions;
there is no default Ready timeout. Old allocation_snapshot_frames and snapshot_max_traces
are rejected. No full tracemalloc snapshot is taken or snapshot directory created.
Snapshot evidence is NOT_EVALUATED because full snapshot memory is not bounded
by an export row limit. A separately reviewed resource policy is required.

resources additionally partitions observer_terminal_reserve_bytes (inside observer
budget) and finalization_output_limit_bytes (outside observer/driver budgets).
All values, including adequate terminal capacity, remain future Owner decisions;
there are no experiment defaults or invented numerical acceptance targets.
Output root stays C:/Users/yurui/Videos/Captures/royale-a1a-stage-a, never created
by this task. Existing output directories/files are not overwritten.

## PTS blocker
Original PTS text and source frame indices are preserved; Decimal seconds to
integer ns uses ROUND_HALF_EVEN. Average FPS is never used. CAP_PROP_POS_MSEC is
NOT assumed to describe the current decoded frame. This has not been established
for this VFR source by static inspection.

require_verified_pts returns PTS_MAPPING_UNVERIFIED unless a hashed verification
report satisfies pts_evidence.py and schema/pts-verification-v2.schema.json:
video/timestamp/ROI hashes, verification tool/version/hash, decoder name/version/
backend/CURRENT_DECODED_FRAME semantics, rational source time base, exact approved
half-open frame range, consistent nonempty per-frame counts and hashed frame CSV,
zero mismatches/missing frames, failure references, verification timestamp, content
digest and a SEPARATE hashed independent-review artifact. No PTS tolerance is invented.
No such report was created or independently verified in this pass. Actual runtime
would check backend/version and that already verified mapping still holds; it
does not establish the mapping by assuming equality during measurement.
verification_report_sha256 is the canonical JSON digest excluding that field;
approval.input.pts_mapping.verification_sha256 pins the complete file bytes.
The separate review binds report_core_hash (excluding self digest and review
fields), avoiding circular hashes. APPROVED must have a reviewer reference and
review timestamp. Hashes/structure are not proof of semantics or human identity.
UNIT_FAKE_NOT_EXECUTED never qualifies. Synthetic tests validate this contract,
not real video decoding. Real status remains PTS_MAPPING_UNVERIFIED.
The v1 schema is preserved for historical review, not accepted by the v2 gate.
The inspected original mapping has exactly frame_index,video_time_s. Every
approved per-frame evidence row must exactly match its original mapping index
and ROUND_HALF_EVEN nanoseconds, with no duplicate, missing or regressing PTS.
There is no tolerance or FPS reconstruction. v2 additionally requires a hashed
timestamp_mapping_metadata_reference containing schema_version=1, video_sha256,
timestamp_mapping_sha256, source_time_base and a hashed documentation_reference.
The positive rational time base must agree by exact cross multiplication.
Seconds alone cannot prove a container time base. Existing mapping-generation
source does not establish it, so genuine external verification remains required.
New metadata is an evidence contract, not a claim that such real evidence exists.

## Classification and M10 provenance
Every future sample inherits approval.input.input_kind. recognition_mode is a
separate field. fixture_manifest.json binds video, timestamp index, ROI,
measurement configuration, source code and tools; classification is Owner-declared
and independent content classification remains UNKNOWN.

Prepared files align with environment_metadata.json, source_revision.json,
configuration_snapshot.json, fixture_manifest.json and output_manifest.json.
The environment schema includes Windows/build, CPU/logical processors/RAM,
Python/packages, architecture/permissions, OpenCV/backend, load, GC, warmup,
sampling and decoder configuration. Unavailable observations are UNKNOWN.
environment_metadata.memory_accounting exposes method/version, dedup scope,
shared policy, ownership scope, native coverage, exclusions, serialization-copy
treatment, GC/allocator state, observer overhead and uncertainty. Required sample
fields are explicit columns, not hidden in arbitrary coverage JSON. Every row
references the four canonical metadata sidecars by path/SHA256/byte size.
fixture_manifest distinguishes OWNER_DECLARED classification from independent
verification UNKNOWN and review UNKNOWN, with explicit references, intended use
and excluded uses. A supplied classification never establishes content authenticity.
Git source metadata records actual worktree/branch/HEAD, dirty/staged paths,
untracked files and hashes. No environment values are invented by the schema.

## Memory phases and scope
PRE_WARMUP, WARMUP_COMPLETED, STABLE_SAMPLING, REPETITION_RELEASED,
POST_RELEASE_RETAINED and WHOLE_RUN are explicit.
Current allocations and phase peaks are separate. Values are captured and retained
before reset_peak, then serialized. Repetition peaks restart at an explicit
boundary; whole-run peak is the maximum of recorded pre-reset phase observations.
peak_reset_events.jsonl preserves current/peak counters before each reset.
PRE_WARMUP resets before construction; its sample records initialization afterward.
WARMUP_COMPLETED records then resets; stable samples do not reset. Released objects
precede REPETITION_RELEASED. POST_RELEASE_RETAINED applies only approved GC, then
resets before sampling. Old peaks are audited, never attributed to a new phase.
Sampled current values are not instantaneous peaks. Process Peak Working Set
is process-lifetime, not a repetition Python peak.
There is no compatibility Pipeline probe. Only the intended per-repetition
Pipeline is constructed, after Ready. Imports may precede tracing; process totals
include imports. Shared array backing is deduplicated; Python wrapper/container deep costs,
native caches, decoder and serialization temporaries are not precisely attributed.
Observer/instrumentation overhead is disclosed, never silently subtracted or summed
into a fictitious total. Resource checks remain cooperative between native calls.

## Stable-handle external observer
PowerShell execute first passes observer_gate. It binds PID, creation FILETIME,
approval SHA256 and run ID, opens one Process object and holds its process handle
until finally/dispose. Native reads use that handle, not repeated PID reopening.
Access errors/native failures are never classified as normal exit.
Terminal states distinguish NORMAL_TARGET_EXIT, OBSERVER_ERROR,
OBSERVER_INCOMPLETE, RUNTIME_LIMIT_REACHED, OUTPUT_LIMIT_REACHED and IDENTITY_MISMATCH.
NORMAL_TARGET_EXIT additionally requires positive sample count and matching driver
completion evidence, including its actual file reference.

observer_completion.json includes identity, start/end, sample count, first/last
sample timestamps, last successful sample and error reason. Data and terminal
budgets are separate. I/O failure or an inadequate explicit terminal reserve may
prevent a terminal write; absence/partial evidence is always INCOMPLETE, never
success. Owner must approve a sufficient reserve; native execution is untested.
The observer was NOT executed, even in prepare mode, in this corrective pass.
Only PowerShell parser checks and pure fake-state tests were allowed.

## Ready and phase synchronization
Driver validates manifest/inputs/PTS/configuration, creates the approved run,
records PID/creation FILETIME/actual approval hash/run ID and static sidecars,
then publishes a PRE_WARMUP phase event. Observer validates identity, opens the
stable handle and writes/flushes the first process sample. Only a valid sample
within the approved private-memory limit permits Ready. observer_ready.json is
published by exclusive staging-file creation and no-overwrite same-directory Move.
It binds identity, observer version/hash (v3), sampling hash, first sample timestamp,
first sequence and the entire first CSV row as canonical string cells, including
memory metrics and QPC time. Driver validates Ready AGAINST the actual first row and
its complete contract before any Vision/OpenCV import, construction or decode.
Missing/invalid Ready produces DRIVER_INCOMPLETE and zero driver samples. Tests
exercise this using fake native identity and a failing fake observer; no real
process memory, Pipeline, decoder or waiting is used.

phase_events.jsonl is an explicit ordered stream: run_id, approval_sha256,
event_sequence, phase, repetition_id and monotonic_timestamp_ns. It supports all
six named phases above; PRE_WARMUP also carries immutable source_timeline metadata.
An explicit state machine enforces increasing local event times, repetition order,
one PRE_WARMUP per repetition and one terminal WHOLE_RUN with nothing afterward.
Zero stable events is allowed only as an explicitly INCOMPLETE lifecycle.
Observer reads the latest complete valid event (ignores
only a concurrent unpublished partial tail), associates its sequence/phase/time/
repetition with the sample, and never infers a phase from elapsed video time.
Observer QPC ticks/frequency and floor(ticks*1e9/frequency) are recorded; UTC is
display metadata, not the monotonic clock. Sampling/event boundary race and
instrumentation uncertainty are not claimed to be zero.

## Owner-approved source PTS virtual timeline
source_pts_ns/source_frame_index preserve video coordinates. For each repetition:
```text
pipeline_capture_virtual_ns = virtual_clock_anchor_monotonic_ns
                           + (source_pts_ns - source_pts_origin_ns)
```
The origin is the first processed frame in the approved range; the anchor is
that repetition's PRE_WARMUP local monotonic timestamp. A new SourcePtsVirtualClock
and Pipeline are created each repetition. Rep 0 reuses the bootstrap PRE_WARMUP
published before Ready; no duplicate is emitted after Ready. Later PRE_WARMUP
follows the previous POST_RELEASE_RETAINED. Samples reference existing events.

Before each process call, the pure integer clock accepts a strictly increasing
PTS and maps it exactly; the FramePacket uses that mapped value. The existing
VisionPipeline monotonic_ns callback receives the same clock. emitted_at therefore
means virtual source time, NEVER actual completion time. Driver/observer/phase
timestamps remain actual local observation clocks. Stage perf_counter durations
are unchanged. Never compare virtual values against local observation clocks.

PRE_WARMUP.source_timeline records policy/formula/version, rational base, origin,
anchor, repetition and hashed mapping/per-frame references. Configuration and
environment sidecars disclose this policy. pipeline_capture_virtual_ns is a
separate CSV column; non-frame samples leave it blank with an explicit reason.
PTS gaps remain gaps, including time-based lifecycle effects; no sleeps, decode
throttling, FPS-derived delay, smoothing or artificial increments. Actual offline
duration may differ from source duration. Production API and thresholds unchanged.

## Canonical CSV and two-phase finalization
Driver writes driver_memory_samples.csv and driver_completion.json (phase 1).
Observer writes observer_memory_samples.csv and observer_completion.json (phase 2).
Driver-side Python values and external process values use separate rows, with
non-applicable values blank plus reasons. Source PTS/classification/recognition/
provenance/phase fields have explicit columns. Neither process writes overall
completion.json or output_manifest.json.

Finalizer requires an existing approved run, never creates one, samples, decodes
or imports Vision. The one public writer is finalize_run(approval_manifest_path,
expected_approval_sha256=optional_comparison). CLI calls exactly that API. It reads
the actual file, validates complete approval/config schema, worktree/branch/HEAD,
source/tool/input/config hashes, approved root, run ID and explicit resources;
actual manifest SHA256 must match target_identity.json. A caller hash cannot
replace this check. _plan_finalization only reads and returns a serialization
plan; private names do not prevent arbitrary Python execution. This is an
operational fail-closed protection against accidental bypass, not a security sandbox.
It verifies EVERY row before writes: M03-A/A/MEMORY_SAMPLE, identity, source,
classification, recognition, references, explicit accounting, timestamp/clock,
phase/repetition and strictly increasing unique source-scoped sequences. Invalid
rows fail, not disappear. Terminal count/first/last/last-success match the actual
observer rows. Missing/zero samples remain INCOMPLETE. No empty canonical memory
CSV is emitted. It preserves sidecars and merges deterministically
(driver then observer; sequence scoped to source), writes overall completion,
then hashes every actual file except the root output_manifest itself.
Missing/crashed/inconsistent processes force INCOMPLETE.
Full allocation snapshot capability is still blocked, so this preparation never
upgrades M03-A overall status to COMPLETE even when both processes ended normally.
Existing finalization outputs cause refusal, not overwrite.
All serialized prospective output bytes, including exact manifest bytes, are
planned before writes. Both finalizer partition and total output limit are
checked. Exceeded budget emits only an INCOMPLETE completion if BOTH its reserved
partition and remaining total budget can hold it, never a manifest; existing
evidence is retained even if it already exceeds the total limit. If completion
cannot fit, the API returns INCOMPLETE / NOT_WRITTEN_OUTPUT_LIMIT without writing
or deleting evidence; missing completion never means success. Normal-path manifest is LAST and
covers every actual file except itself, including nested same-named files.
Exclusive creation provides no multi-writer transaction or hostile filesystem
security guarantee. Finalization must occur only after both writers have ended;
crash/partial output cannot be overwritten by rerunning this API.

Actual sample rows trigger full PTS gate validation before accepting any samples.
Invalid PTS returns INCOMPLETE/PTS_MAPPING_UNVERIFIED, retains source row counts
and all source artifacts, emits no raw_memory_samples.csv, and marks dependent
sample validation NOT_EVALUATED_PTS_BLOCKED. It does not relabel or discard rows.
Missing/invalid Ready also forbids canonical output and adds its own reason.
Ready is independently required for actual samples OR a successful terminal claim.
No samples/unverified PTS can only be explicitly INCOMPLETE. Snapshot blocking
still prevents overall COMPLETE even when all structural gates pass.

Missing reason contracts are strict by source. DRIVER_PYTHON requires Python
metrics/local driver time; process/QPC values are not applicable. EXTERNAL_PROCESS
requires process metrics/QPC identity; Python/driver/frame values are not applicable.
Allowed codes: NOT_APPLICABLE_TO_DRIVER_PYTHON,
NOT_APPLICABLE_TO_EXTERNAL_PROCESS, NO_FRAME_CONTEXT,
OPTIONAL_DIAGNOSTIC_NOT_RECORDED. Required blanks, reasons on non-null fields,
unknown codes and non-applicable data are rejected. NO_FRAME_CONTEXT is permitted
for non-frame driver boundaries, but stable driver samples require frame context.

## Review limits
Preparation tests cover synthetic/fake inputs only. They do not invoke real
Vision.process, decode video, sample native memory or execute the observer.
Independent ChatGPT review is still required. PTS verification, snapshot resource
policy, adequate terminal/output budgets and all execution parameters remain
blocked or Owner decisions. No Stage B/C, Remediation core or Plan 5 is started.
