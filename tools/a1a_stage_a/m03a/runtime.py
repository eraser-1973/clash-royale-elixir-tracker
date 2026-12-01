"""Prepared future runtime. Importing this module performs no measurement.

Only driver.main's approved execute branch calls execute_approved. Its native
and Vision paths are deliberately not exercised by preparation unit tests.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN


def configuration_snapshot(path):
    from pathlib import Path
    from ..provenance import file_reference
    return {**file_reference(path), "original_json_text": Path(path).read_text(encoding="utf-8")}


def source_ns(value):
    if type(value) is not str:
        raise TypeError("preserve source PTS text; no implicit float coercion")
    try:
        number = Decimal(value)
        if not number.is_finite() or number < 0:
            raise ValueError("invalid source PTS")
        return int((number * 1_000_000_000).to_integral_value(rounding=ROUND_HALF_EVEN))
    except InvalidOperation as exc:
        raise ValueError("invalid source PTS") from exc


def _ownership(pipeline):
    """Limited named-root array estimate, NOT a generic deep/native heap walk."""
    arrays = [("frame", pipeline._last_frame.image)] if pipeline._last_frame else []
    arrays.append(("mask", pipeline._mask))
    previous = pipeline._previous
    if previous is not None:
        # Actual dataclass fields may add native resources; report only ndarrays.
        from dataclasses import fields
        for f in fields(previous):
            v = getattr(previous, f.name)
            if hasattr(v, "nbytes"):
                arrays.append(("previous." + f.name, v))
    arrays.extend(("candidate_view", v.patch) for v in pipeline._views.values())
    arrays.extend(("tracker_patch", v.patch) for v in pipeline._tracker._tracks)
    owners, wrappers = {}, set()
    for scope, array in arrays:
        wrappers.add(id(array))
        owner = array
        seen = set()
        while getattr(owner, "base", None) is not None and id(owner) not in seen:
            seen.add(id(owner))
            owner = owner.base
        key = id(owner)
        if key not in owners:
            try:
                size = memoryview(owner).nbytes
            except TypeError:
                size = None
            owners[key] = dict(allocation_id=str(key), backing_bytes=size, scopes=[])
        owners[key]["scopes"].append(scope)
    return dict(accounting_method="named-root-ndarray-owner-dedup-v1", array_wrapper_count=len(wrappers),
                backing_allocations=list(owners.values()),
                retained_memory_estimate_scope="array backing only; Python containers/wrappers not deep-sized",
                native_coverage="OpenCV/decoder/allocator caches NOT_COVERED individually",
                serialization_temporary_copies="outside Vision; not independently quantified",
                observer_overhead="tracemalloc, ownership scan and serialization present; not subtracted; full snapshots blocked",
                total_memory_bytes=None)


def execute_approved(approval, configuration, approval_path):
    """Only authorized execution scope owns native/Vision/sampling helpers."""
    from .config import authorize, require_verified_pts, OUTPUT_ROOT
    verified, config = authorize(approval_path)
    if approval != verified or configuration != config:
        raise ValueError("approval/configuration changed across gate")
    pts_report = require_verified_pts(approval)
    # Nothing above imports optional modules, instantiates Vision or samples.
    import csv
    import gc
    import os
    import sys
    import platform
    import subprocess
    from pathlib import Path
    from time import monotonic_ns, sleep
    from datetime import datetime, timezone
    from importlib.metadata import version, PackageNotFoundError
    import tracemalloc
    from ..csv_evidence import CSVStream, MEMORY_COLUMNS, memory_row, json_text
    from ..provenance import create_run_directory, file_reference, read_json, write_json_exclusive, ByteBudget
    from .metadata import fixture_metadata, environment_metadata
    from .phases import PeakBook, PhaseState
    from .virtual_clock import SourcePtsVirtualClock, timeline_metadata, TIME_SEMANTICS, VIRTUAL_CLOCK_POLICY, FORMULA
    from .pts_evidence import read_source_mapping
    from .contracts import METADATA_FILES, sample_values
    from .handshake import wait_for_ready
    if os.name != "nt" or tracemalloc.is_tracing():
        raise RuntimeError("Windows and exclusive tracemalloc ownership required")
    def _windows_identity_and_memory(query_memory=True):
        # Native calls only after explicit future execution authorization.
        import ctypes as c
        from ctypes import wintypes as w
        import os
        if os.name != "nt":
            raise RuntimeError("Windows process observer required")
        class Counters(c.Structure):
            _fields_ = [("cb", w.DWORD), ("faults", w.DWORD)] + [
                (n, c.c_size_t) for n in ("peak_working", "working", "peak_paged_pool",
                "paged_pool", "peak_nonpaged_pool", "nonpaged_pool", "pagefile", "peak_pagefile", "private")]
        kernel = c.WinDLL("kernel32", use_last_error=True)
        psapi = c.WinDLL("psapi", use_last_error=True)
        kernel.GetCurrentProcess.restype = w.HANDLE
        handle = kernel.GetCurrentProcess()
        psapi.GetProcessMemoryInfo.argtypes = [w.HANDLE, c.POINTER(Counters), w.DWORD]
        psapi.GetProcessMemoryInfo.restype = w.BOOL
        info = Counters()
        info.cb = c.sizeof(info)
        if query_memory and not psapi.GetProcessMemoryInfo(handle, c.byref(info), info.cb):
            raise c.WinError(c.get_last_error())
        created, exited, kerneltime, usertime = (w.FILETIME() for _ in range(4))
        kernel.GetProcessTimes.argtypes = [w.HANDLE] + [c.POINTER(w.FILETIME)] * 4
        kernel.GetProcessTimes.restype = w.BOOL
        if not kernel.GetProcessTimes(handle, c.byref(created), c.byref(exited), c.byref(kerneltime), c.byref(usertime)):
            raise c.WinError(c.get_last_error())
        return dict(pid=os.getpid(), creation_filetime_100ns=(created.dwHighDateTime << 32) | created.dwLowDateTime,
                    working_set_bytes=int(info.working), private_memory_bytes=int(info.private),
                    peak_working_set_bytes=int(info.peak_working))


    def _pipeline(configuration, roi_document, source_pts_virtual_clock):
        # These are the inspected real signatures, not PilotRunner or FrameReplay.
        from dataclasses import fields
        import json
        from pathlib import Path
        from .config import EXPECTED_WORKTREE
        import cr_elixir_tracker.vision.pipeline as module
        if Path(module.__file__).resolve() != (EXPECTED_WORKTREE / "src/cr_elixir_tracker/vision/pipeline.py").resolve():
            raise RuntimeError("imported Vision is not from the approved worktree")
        from cr_elixir_tracker.vision.pipeline import VisionPipeline, PipelineConfig
        from cr_elixir_tracker.vision.candidates import CandidateConfig
        from cr_elixir_tracker.vision.profiles import VisionProfile
        from cr_elixir_tracker.vision.models import RecognitionResult
        from cr_elixir_tracker.vision.recognition import TemplateRecognizer
        class RecognitionDisabled(TemplateRecognizer):
            def __init__(self):
                self.minimum_score, self.minimum_margin = 0.70, 0.08
                self.size, self.method_name = (24, 24), "DISABLED_NO_REAL_TEMPLATES"
            def recognize(self, candidate_patch):
                return RecognitionResult(None, 0.0, (), 0.0, {"reason": "real_templates_unavailable"})
        # Inspect frozen dataclass fields; never construct a compatibility config
        # (its __post_init__ allocates a dummy image and preprocesses it).
        defaults = {f.name: f for f in fields(PipelineConfig)}
        candidate_defaults = {f.name: f.default for f in fields(CandidateConfig)}
        preprocess_defaults = defaults['preprocess'].default_factory()  # inspected literal-dict factory only
        candidates = configuration["candidate_config"]
        values = configuration["pipeline_config"]
        if candidates != candidate_defaults:
            raise ValueError("candidate parameters must equal unchanged baseline")
        required = {"preprocess", "roi_name", "change_threshold", "event_weight_permyriad", "card_weight_permyriad",
                    "config_version", "config_ref", "profile_ref", "template_resources"}
        if type(values) is not dict or set(values) != required:
            raise ValueError("explicit complete PipelineConfig parameters required")
        for key in ("roi_name", "change_threshold", "event_weight_permyriad", "card_weight_permyriad"):
            if values[key] != defaults[key].default:
                raise ValueError("pipeline behavior differs from unchanged baseline")
        if json.dumps(values["preprocess"], sort_keys=True) != json.dumps(preprocess_defaults, sort_keys=True):
            raise ValueError("preprocessing differs from unchanged baseline")
        profile = VisionProfile.from_mapping(configuration["profile"])
        crop = roi_document["game_original_xyxy"]
        rect = profile.rois[values["roi_name"]]
        if (profile.frame_width, profile.frame_height) != (crop[2] - crop[0], crop[3] - crop[1]):
            raise ValueError("approved crop and profile geometry disagree")
        if [rect.x, rect.y, rect.width, rect.height] != roi_document["arena_local_xywh"] or profile.masks:
            raise ValueError("approved ROI must preserve original unmasked arena")
        return VisionPipeline(profile, RecognitionDisabled(), PipelineConfig(
            candidates=CandidateConfig(**candidates), **values), monotonic_ns=source_pts_virtual_clock)




    inp, sampling, limits = approval["input"], approval["sampling"], approval["resources"]
    started = monotonic_ns()
    roi = read_json(inp["roi_path"])
    source_mapping = read_source_mapping(inp)
    source_origin = source_mapping[inp['first_frame']][1]
    mapping_reference = file_reference(inp['timestamps_path'])
    time_policy = dict(time_semantics=TIME_SEMANTICS, virtual_clock_policy=VIRTUAL_CLOCK_POLICY,
        source_time_base=pts_report['source_time_base'], source_pts_origin_ns=source_origin,
        mapping_formula=FORMULA, mapping_version=1,
        anchors='immutable source_timeline in each PRE_WARMUP phase event',
        emitted_at_clock='virtual source timeline; NOT local processing completion',
        local_observation_clocks='driver_monotonic_ns/observer_monotonic_ns/phase_event_monotonic_ns',
        offline_duration='actual processing duration may differ from source video duration',
        timestamp_mapping_reference=mapping_reference,
        per_frame_evidence_reference=pts_report['per_frame_mapping_evidence_reference'])
    run = create_run_directory(approval["output_directory"], OUTPUT_ROOT)
    approval_hash = file_reference(approval_path)["sha256"]
    budget = ByteBudget(limits["output_limit_bytes"] - limits["observer_output_limit_bytes"]
                        - limits["finalization_output_limit_bytes"])
    initial = _windows_identity_and_memory(query_memory=False)
    identity = dict(pid=initial["pid"], creation_filetime_100ns=initial["creation_filetime_100ns"],
                    approval_sha256=approval_hash, run_id=run.name)
    snapshot = dict(status="NOT_EVALUATED",
                    reason="Full tracemalloc snapshot memory is not bounded by the current export limit.")
    write_json_exclusive(run / "target_identity.json", identity, budget)
    fixture = fixture_metadata(approval)
    write_json_exclusive(run / "fixture_manifest.json", fixture, budget)
    def git(*args):
        return subprocess.run(["git", "-C", approval["worktree"], *args],
            check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()
    untracked = git("ls-files", "--others", "--exclude-standard").splitlines()
    source = dict(worktree=approval["worktree"], branch=git("branch", "--show-current"),
                  HEAD=git("rev-parse", "HEAD"), dirty_tracked=git("diff", "--name-only"),
                  staged=git("diff", "--cached", "--name-only"),
                  untracked=[file_reference(Path(approval["worktree"]) / p) for p in untracked],
                  tool_hashes=approval["tool_hashes"], source_hashes=approval["source_hashes"])
    write_json_exclusive(run / "source_revision.json", source, budget)
    write_json_exclusive(run / "configuration_snapshot.json",
        dict(configuration=configuration_snapshot(approval["configuration_path"]), approval=approval,
             approval_sha256=approval_hash, recognition_mode=configuration["recognition_mode"],
             pts_verification=pts_report, allocation_snapshots=snapshot, **time_policy), budget)
    packages = {}
    for name in ("numpy", "opencv-python", "pytest"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = "UNKNOWN"
    observed = dict(windows_version=platform.version(), windows_build=str(sys.getwindowsversion().build),
                    cpu_model="UNKNOWN", logical_processor_count=os.cpu_count() or "UNKNOWN",
                    physical_ram_bytes="UNKNOWN", python_version=sys.version,
                    package_versions=packages, process_architecture="64-bit" if sys.maxsize > 2**32 else "32-bit",
                    process_permissions="current-process query succeeded; other permissions UNKNOWN",
                    opencv_version=pts_report["decoder_version"], decoder_backend=pts_report["decoder_backend"], system_load="UNKNOWN")
    env = environment_metadata(observed, approval)
    env.update(recognition_mode=configuration["recognition_mode"],
               construction_scope="only intended per-repetition Pipeline; imports after Ready, before tracing; process peaks include imports",
               **time_policy,
               private_memory_scope="process-wide; decoder/native/observer costs not attributed",
               peak_working_set_scope="process lifetime, not repetition Python peak")
    write_json_exclusive(run / "environment_metadata.json", env, budget)
    metadata_refs = {name: file_reference(run / name) for name in METADATA_FILES}
    phase_sequence = 0
    phase_state = PhaseState(approval['repetition_count'])
    phase_file = (run / "phase_events.jsonl").open("xb")
    def emit_phase(phase, repetition):
        nonlocal phase_sequence
        event = dict(run_id=run.name, approval_sha256=approval_hash, event_sequence=phase_sequence,
                     phase=phase, repetition_id=repetition, monotonic_timestamp_ns=monotonic_ns())
        if phase == 'PRE_WARMUP':
            event['source_timeline'] = timeline_metadata(event['monotonic_timestamp_ns'],source_origin,
                                                       repetition,pts_report,mapping_reference)
        phase_state.add(event)
        encoded = (json_text(event) + "\n").encode("utf-8")
        budget.consume(len(encoded)); phase_file.write(encoded); phase_file.flush()
        phase_sequence += 1
        return event
    pre_warmup_event = emit_phase("PRE_WARMUP", 0)  # Reused after Ready, not duplicated.
    try:
        wait_for_ready(run, approval, configuration, identity, now=monotonic_ns, pause=sleep)
    except BaseException as exc:
        phase_file.close()
        write_json_exclusive(run / "driver_completion.json",
            dict(status="DRIVER_INCOMPLETE", terminal_state="DRIVER_INCOMPLETE", run_id=run.name,
                 approval_sha256=approval_hash, target_identity=identity, sample_count=0,
                 completion_reference="driver_completion.json", error_reason=str(exc)), budget)
        raise
    # Ready and its first process sample have been validated; only now load Vision/decoder.
    import cv2
    from cr_elixir_tracker.vision.models import FramePacket
    if pts_report["decoder_name"] != "opencv-python" or cv2.__version__ != pts_report["decoder_version"]:
        phase_file.close()
        raise ValueError("PTS_MAPPING_UNVERIFIED: actual decoder differs from reviewed evidence")
    def safety():
        if monotonic_ns() - started >= limits["runtime_limit_ns"]:
            raise RuntimeError("RUNTIME_LIMIT_REACHED")
        reading = _windows_identity_and_memory()
        if reading["private_memory_bytes"] > limits["private_memory_limit_bytes"]:
            raise RuntimeError("PRIVATE_MEMORY_LIMIT_REACHED")
        return reading
    sample_sequence = 0
    peaks = PeakBook()
    completed = False
    error_reason = None
    tracemalloc.start(sampling["tracemalloc_nframe"])
    reset_file = (run / 'peak_reset_events.jsonl').open('xb')
    try:
        with CSVStream(run / "driver_memory_samples.csv", MEMORY_COLUMNS, budget) as samples:
            def reset_preserving(phase,repetition):
                current,peak = tracemalloc.get_traced_memory()
                evidence = peaks.before_reset(phase,repetition,current,peak)
                evidence.update(run_id=run.name,approval_sha256=approval_hash,driver_monotonic_ns=monotonic_ns())
                encoded = (json_text(evidence)+'\n').encode('utf-8')
                budget.consume(len(encoded));reset_file.write(encoded);reset_file.flush()
                tracemalloc.reset_peak()  # Old counters have been preserved in append-only audit.

            def emit_sample(event, pipeline=None, frame_index=None, pts_text=None, virtual_capture=None):
                nonlocal sample_sequence
                current, peak = tracemalloc.get_traced_memory()
                recorded = peaks.boundary(event['phase'],event['repetition_id'],current,peak)
                coverage = _ownership(pipeline) if pipeline is not None else {"retained": "pipeline released/not sampled"}
                coverage.update(sampled_current_is_instantaneous_peak=False,
                    process_peak_scope="external process lifetime peak", allocation_snapshots=snapshot)
                observed = monotonic_ns()
                stamp = datetime.now(timezone.utc).isoformat()
                values = sample_values(approval, configuration, identity, "DRIVER_PYTHON", sample_sequence, event, metadata_refs)
                values.update(source_frame_index=frame_index, source_pts_text=pts_text,
                    source_pts_ns=source_ns(pts_text) if pts_text is not None else None,
                    pipeline_capture_virtual_ns=virtual_capture,
                    observed_monotonic_ns=observed, driver_monotonic_ns=observed,
                    sample_time=stamp, observed_at_utc=stamp,
                    **{k: v for k, v in recorded.items() if k.startswith("python_")},
                    coverage_json=json_text(coverage))
                samples.write(memory_row(values))
                sample_sequence += 1
            for repetition in range(approval["repetition_count"]):
                if repetition:
                    pre_warmup_event = emit_phase('PRE_WARMUP',repetition)
                if approval["gc_policy"] == "COLLECT_AT_BOUNDARIES":
                    gc.collect()
                reset_preserving('PRE_WARMUP',repetition)
                source_pts_virtual_clock = SourcePtsVirtualClock(
                    anchor_monotonic_ns=pre_warmup_event['monotonic_timestamp_ns'],source_pts_origin_ns=source_origin)
                pipeline = _pipeline(configuration, roi, source_pts_virtual_clock)
                emit_sample(pre_warmup_event,pipeline)
                capture = cv2.VideoCapture(inp["video_path"])
                if not capture.isOpened():
                    capture.release()
                    raise RuntimeError("decoder open failure")
                if capture.getBackendName() != pts_report["decoder_backend"]:
                    capture.release()
                    raise ValueError("PTS_MAPPING_UNVERIFIED: decoder backend differs")
                processed = 0
                previous = -1
                if approval["warmup_frames"] == 0:
                    emit_sample(emit_phase('WARMUP_COMPLETED',repetition),pipeline)
                    reset_preserving('WARMUP_COMPLETED',repetition)
                try:
                    with open(inp["timestamps_path"], encoding="utf-8-sig", newline="") as stream:
                        mapping = csv.DictReader(stream)
                        for frame_index in range(inp["last_frame_exclusive"]):
                            safety()
                            ok, image = capture.read()
                            if not ok:
                                raise RuntimeError("early decoder EOF")
                            row = next(mapping, None)
                            if row is None or row["frame_index"] != str(frame_index):
                                raise ValueError("source frame index mismatch")
                            pts_text = row["video_time_s"]
                            timestamp = source_ns(pts_text)
                            decoder_value = str(capture.get(cv2.CAP_PROP_POS_MSEC) / 1000)
                            if timestamp <= previous or source_ns(decoder_value) != timestamp:
                                raise ValueError("PTS_MAPPING_UNVERIFIED: verified mapping no longer holds")
                            previous = timestamp
                            if frame_index < inp["first_frame"]:
                                del image
                                continue
                            if list(image.shape[:2][::-1]) != roi["video_dimensions"]:
                                raise ValueError("source geometry mismatch")
                            left, top, right, bottom = roi["game_original_xyxy"]
                            driver_monotonic_ns = monotonic_ns()
                            virtual_capture_monotonic_ns = source_pts_virtual_clock.set_frame(timestamp)
                            packet = FramePacket.create(f"a1a-{repetition}-{frame_index}", None, None,
                                virtual_capture_monotonic_ns, frame_index, image[top:bottom, left:right], pipeline.profile.profile_id)
                            outputs = pipeline.process(packet)
                            del outputs, packet, image
                            processed += 1
                            if processed == approval["warmup_frames"]:
                                emit_sample(emit_phase('WARMUP_COMPLETED',repetition),pipeline,frame_index,pts_text,virtual_capture_monotonic_ns)
                                reset_preserving('WARMUP_COMPLETED',repetition)
                            elif processed > approval["warmup_frames"] and (processed - approval["warmup_frames"] - 1) % sampling["every_n_frames"] == 0:
                                emit_sample(emit_phase('STABLE_SAMPLING',repetition),pipeline,frame_index,pts_text,virtual_capture_monotonic_ns)
                            safety()
                finally:
                    capture.release()
                del pipeline, capture
                emit_sample(emit_phase('REPETITION_RELEASED',repetition))
                if approval["gc_policy"] == "COLLECT_AT_BOUNDARIES":
                    gc.collect()
                event = emit_phase('POST_RELEASE_RETAINED',repetition)
                reset_preserving('POST_RELEASE_RETAINED',repetition)
                emit_sample(event)
            emit_sample(emit_phase('WHOLE_RUN',approval['repetition_count']-1))
        completed = True
    except BaseException as exc:
        error_reason = type(exc).__name__ + ": " + str(exc)
        raise
    finally:
        phase_file.close()
        reset_file.close()
        tracemalloc.stop()
        # Phase 1 only. No overall completion or manifest before the observer ends.
        write_json_exclusive(run / "driver_completion.json",
            dict(status="DRIVER_COMPLETE" if completed else "DRIVER_INCOMPLETE",
                 terminal_state="DRIVER_COMPLETE" if completed else "DRIVER_INCOMPLETE",
                 run_id=run.name, approval_sha256=approval_hash, completion_reference="driver_completion.json",
                 target_identity=identity, sample_count=sample_sequence, error_reason=error_reason,
                 allocation_snapshots=snapshot, input_kind=inp["input_kind"],
                 recognition_mode=configuration["recognition_mode"],
                 safety_limits="cooperative between native calls"), budget)
