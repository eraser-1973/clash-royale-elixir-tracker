"""Corrective-pass regressions: synthetic data only, no native execution."""
import importlib
import csv
import json
import ast
from pathlib import Path
from dataclasses import replace

import pytest
from test_corrective_2 import approved


def module(name):
    return importlib.import_module("tools.a1a_stage_a." + name)


def new_approval():
    from test_m03a_safety import synthetic_approval_shape
    value = synthetic_approval_shape()
    value["input"] |= dict(input_kind="SYNTHETIC", classification_source="OWNER_DECLARATION",
                           pts_mapping=dict(status="UNVERIFIED", verification_path=None,
                                            verification_sha256=None))
    value["sampling"].pop("allocation_snapshot_frames", None)
    value["sampling"].pop("snapshot_max_traces", None)
    value["resources"] |= dict(output_limit_bytes=100000, observer_output_limit_bytes=20000,
                               observer_terminal_reserve_bytes=10000,
                               finalization_output_limit_bytes=20000)
    return value


def identity():
    return dict(pid=7, creation_filetime_100ns=11, approval_sha256="a" * 64, run_id="unit-run")


def test_side_effecting_helpers_are_not_module_level_execution_entries():
    runtime = module("m03a.runtime")
    assert not hasattr(runtime, "_pipeline")
    assert not hasattr(runtime, "_windows_identity_and_memory")
    tree = ast.parse(Path(runtime.__file__).read_text(encoding="utf-8"))
    assert not any(isinstance(n, ast.Import) and any(a.name in ("cv2", "numpy", "tracemalloc") for a in n.names)
                   for n in tree.body)


def test_input_classification_is_required_and_video_rejects_structured():
    config = module("m03a.config")
    value = new_approval()
    assert config.validate_approval(value)["input"]["input_kind"] == "SYNTHETIC"
    for kind in (None, "STRUCTURED", "GUESSED_FROM_EXTENSION"):
        bad = new_approval()
        if kind is None:
            del bad["input"]["input_kind"]
        else:
            bad["input"]["input_kind"] = kind
        with pytest.raises((ValueError, TypeError)):
            config.validate_approval(bad)


def test_unverified_pts_and_old_snapshot_config_are_explicit_blockers():
    config = module("m03a.config")
    with pytest.raises(ValueError, match="PTS_MAPPING_UNVERIFIED"):
        config.require_verified_pts(new_approval())
    for key, value in [("snapshot_max_traces", 5), ("allocation_snapshot_frames", [])]:
        bad = new_approval()
        bad["sampling"][key] = value
        with pytest.raises(ValueError):
            config.validate_approval(bad)


def test_pts_report_cannot_be_replaced_by_an_owner_status_string():
    config = module("m03a.config")
    a = new_approval()
    a["input"]["pts_mapping"]["status"] = "VERIFIED"
    with pytest.raises(ValueError, match="PTS_MAPPING_UNVERIFIED"):
        config.require_verified_pts(a)


def test_canonical_csv_unicode_quoting_null_and_zero(tmp_path):
    tables = module("csv_evidence")
    p = tmp_path / "table.csv"
    tables.write_csv(p, ("value", "count", "missing_reason"), [
        dict(value='亡灵,"\n', count=0, missing_reason=None),
        dict(value=None, count=None, missing_reason="UNOBSERVED")])
    raw = p.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw
    with p.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["count"] == "0"
    assert rows[1]["count"] == ""
    assert rows[0]["value"] == '亡灵,"\n'
    with pytest.raises(FileExistsError):
        tables.write_csv(p, ("value",), [])


def complete_counts():
    from test_m01_m02 import buckets
    return buckets()


def test_m01_frame_denominator_cross_tab_and_missing_frame(tmp_path):
    m = module("m01_m02")
    frames = [dict(frame_id="empty", items=[], components=complete_counts()),
              dict(frame_id="two", items=[("track", "DETAIL"), ("track", "DETAIL")], components=complete_counts()),
              dict(frame_id="unknown", items=None, components=None)]
    p = tmp_path / "raw_record_counts.csv"
    result = m.analyze_frames(frames, p, input_kind="STRUCTURED", run_id='explicit-unit', schema_version=1)
    assert result["denominator_frame_count"] == 3
    assert result["observed_frame_count"] == 2
    assert result["observed_cross_tab"]["track"]["DETAIL"] == 2
    assert result["cross_tab"]["track"]["DETAIL"] is None
    with p.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 24
    assert {r["count"] for r in rows if r["frame_id"] == "empty"} == {"0"}
    assert {r["count"] for r in rows if r["frame_id"] == "unknown"} == {""}
    assert {r["frame_status"] for r in rows if r["frame_id"] == "unknown"} == {"INCOMPLETE"}
    assert {r["evidence_kind"] for r in rows} == {"SYNTHETIC_STRUCTURAL_TEST"}


def test_m02_preserves_sequence_and_model_only_and_separates_csv_bytes(tmp_path):
    m = module("m01_m02")
    records = [dict(record_sequence=91, record_type="LEDGER_MODEL", evidence_kind="MODEL_ONLY",
                    input_kind="STRUCTURED", ref="shared", text="中文"),
               dict(record_sequence=4, record_type="DETAIL", evidence_kind="SYNTHETIC_STRUCTURAL_TEST",
                    input_kind="SYNTHETIC", ref="shared", optional=None)]
    p = tmp_path / "raw_record_sizes.csv"
    rows, total = m.analyze_sizes(records, p, run_id='explicit-unit', schema_version=1)
    assert [r["record_sequence"] for r in rows] == [91, 4]
    assert [r["evidence_kind"] for r in rows] == ["MODEL_ONLY", "SYNTHETIC_STRUCTURAL_TEST"]
    assert total["csv_evidence_file_bytes"] == p.stat().st_size
    assert total["serialized_bytes"] == sum(r["serialized_bytes"] for r in rows)
    assert total["csv_evidence_file_bytes"] != total["serialized_bytes"]
    with p.open(encoding="utf-8", newline="") as f:
        header = next(csv.reader(f))
    assert header[:4] == ["record_sequence", "record_type", "evidence_kind", "input_kind"]


def test_memory_phases_preserve_pre_reset_and_whole_run_peaks():
    phases = module("m03a.phases")
    book = phases.PeakBook()
    assert book.boundary("PRE_WARMUP", 0, 10, 30)["python_phase_peak_bytes"] == 30
    assert book.boundary("WARMUP_COMPLETED", 0, 12, 40)["before_reset"] is True
    assert book.boundary("STABLE_SAMPLING", 0, 15, 20)["python_whole_run_peak_bytes"] == 40
    book.boundary("REPETITION_RELEASED", 0, 8, 22)
    book.boundary("POST_RELEASE_RETAINED", 0, 7, 22)
    assert book.boundary("PRE_WARMUP", 1, 11, 18)["python_repetition_peak_bytes"] == 18
    final = book.boundary("WHOLE_RUN", 1, 6, 19)
    assert final["python_whole_run_peak_bytes"] == 40
    assert final["sampled_current_is_instantaneous_peak"] is False


def test_observer_errors_are_not_normal_exit_and_terminal_tracks_counts():
    obs = module("m03a.observer_model")
    assert obs.classify_error(PermissionError("denied")) == "OBSERVER_ERROR"
    assert obs.classify_error(ProcessLookupError("missing before bind")) == "OBSERVER_INCOMPLETE"
    state = obs.ObserverSession(identity(), "start")
    state.add_sample(dict(observed_at_utc="t1", process_private_memory_bytes=3))
    state.add_sample(dict(observed_at_utc="t2", process_private_memory_bytes=4))
    driver = dict(status="DRIVER_COMPLETE", target_identity=identity())
    terminal = state.finish("TARGET_EXIT", "end", driver=driver)
    assert terminal["status"] == "NORMAL_TARGET_EXIT"
    assert terminal["sample_count"] == 2
    assert terminal["first_sample_timestamp"] == "t1"
    assert terminal["last_sample_timestamp"] == "t2"
    assert terminal["last_successful_sample"]["process_private_memory_bytes"] == 4
    assert state.finish("TARGET_EXIT", "end", driver=None)["status"] == "OBSERVER_INCOMPLETE"
    for event in ("RUNTIME_LIMIT_REACHED", "OUTPUT_LIMIT_REACHED", "IDENTITY_MISMATCH", "OBSERVER_ERROR"):
        assert state.finish(event, "end", reason="unit fake")["status"] == event


def test_memory_csv_schema_has_separate_sources_and_blank_nonapplicable_values(tmp_path, approved):
    from test_corrective_2 import rows_for
    tables = module("csv_evidence")
    row = rows_for(approved)[0]
    assert row["input_kind"] == "SYNTHETIC"
    assert row["process_working_set_bytes"] is None
    assert "process_working_set_bytes" in json.loads(row["missing_reasons_json"])
    p = tmp_path / "raw_memory_samples.csv"
    tables.write_csv(p, tables.MEMORY_COLUMNS, [row])


def test_provenance_declares_classification_and_all_input_sources():
    model = module("m03a.metadata")
    a = new_approval()
    result = model.fixture_metadata(a)
    assert result["input_kind"] == "SYNTHETIC"
    assert result["classification_source"] == "OWNER_DECLARATION"
    assert result["independent_content_classification"] == "UNKNOWN"
    assert {r["role"] for r in result["references"]} >= {"VIDEO", "TIMESTAMP_MAPPING", "ROI", "MEASUREMENT_CONFIG", "SOURCE_CODE", "MEASUREMENT_TOOL"}


def put_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def test_finalizer_preserves_sidecars_and_hashes_every_output_last(approved):
    from test_corrective_2 import seed
    finalize = module("m03a.finalizer")
    seed(approved)
    tmp_path = approved.run
    before = (tmp_path / "driver_memory_samples.csv").read_bytes()
    result = finalize.finalize_run(approved.path)
    assert result["status"] == "INCOMPLETE"  # Snapshots are still blocked.
    assert (tmp_path / "driver_memory_samples.csv").read_bytes() == before
    with (tmp_path / "raw_memory_samples.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["sample_source"] for r in rows] == ["DRIVER_PYTHON", "EXTERNAL_PROCESS"]
    manifest = json.loads((tmp_path / "output_manifest.json").read_text())
    actual = {p.name for p in tmp_path.iterdir() if p.is_file()} - {"output_manifest.json"}
    assert {r["relative_path"] for r in manifest["files"]} == actual
    with pytest.raises(FileExistsError):
        finalize.finalize_run(approved.path)


def test_missing_observer_completion_cannot_be_complete(approved):
    finalize = module("m03a.finalizer")
    result = finalize.finalize_run(approved.path)
    assert result["status"] == "INCOMPLETE"
    assert "OBSERVER_COMPLETION_MISSING" in result["reasons"]


def test_manifest_includes_nested_same_name_and_validates_hashes(approved):
    import hashlib
    finalize = module("m03a.finalizer")
    tmp_path = approved.run
    nested = tmp_path / "sidecar"
    nested.mkdir()
    (nested / "output_manifest.json").write_bytes(b'{"synthetic":true}')
    result = finalize.finalize_run(approved.path)
    manifest = json.loads((tmp_path / "output_manifest.json").read_text())
    paths = {r["relative_path"] for r in manifest["files"]}
    assert "sidecar/output_manifest.json" in paths
    for ref in manifest["files"]:
        raw = (tmp_path / ref["relative_path"]).read_bytes()
        assert len(raw) == ref["byte_size"]
        assert hashlib.sha256(raw).hexdigest() == ref["sha256"]
    assert result["status"] == "INCOMPLETE"


def test_environment_unknown_values_are_not_invented():
    metadata = module("m03a.metadata")
    result = metadata.environment_metadata({}, new_approval())
    for key in ("windows_version", "windows_build", "cpu_model", "physical_ram_bytes", "system_load"):
        assert result[key] == "UNKNOWN"
    assert result["snapshot_status"] == "NOT_EVALUATED"


def test_m02_missing_sequence_and_m07_misclassification_fail(tmp_path):
    m = module("m01_m02")
    p = tmp_path / "raw_record_sizes.csv"
    for value in [dict(record_type="DETAIL", evidence_kind="MODEL_ONLY", input_kind="STRUCTURED"),
                  dict(record_sequence=1, record_type="LEDGER_MODEL", evidence_kind="SYNTHETIC_STRUCTURAL_TEST", input_kind="STRUCTURED")]:
        with pytest.raises(ValueError):
            m.analyze_sizes([value], p, run_id='explicit-unit', schema_version=1)
    assert not p.exists()


def test_fake_decoder_verification_must_bind_current_frame_semantics(tmp_path):
    import hashlib
    from importlib.metadata import version
    config = module("m03a.config")
    a = new_approval()
    path = tmp_path / "synthetic_verification_not_real_video.json"
    report = dict(status="VERIFIED", position_semantics="CURRENT_DECODED_FRAME",
                  comparison_policy="EXACT_INTEGER_NS", video_sha256=a["input"]["video_sha256"],
                  timestamps_sha256=a["input"]["timestamps_sha256"], roi_sha256=a["input"]["roi_sha256"],
                  opencv_distribution=version("opencv-python"), opencv_version="unit-fake",
                  decoder_backend="UNIT_FAKE_NOT_EXECUTED")
    put_json(path, report)
    a["input"]["pts_mapping"] = dict(status="VERIFIED", verification_path=str(path),
        verification_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="PTS_MAPPING_UNVERIFIED"):
        config.require_verified_pts(a)
    put_json(path, report | {"position_semantics": "UNESTABLISHED"})
    a["input"]["pts_mapping"]["verification_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="PTS_MAPPING_UNVERIFIED"):
        config.require_verified_pts(a)


def test_runtime_has_no_full_snapshot_call_and_classification_is_not_literal():
    runtime = module("m03a.runtime")
    tree = ast.parse(Path(runtime.__file__).read_text())
    assert not any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "take_snapshot"
                   for n in ast.walk(tree))
    assert not any(isinstance(n, ast.keyword) and n.arg == "input_kind" and isinstance(n.value, ast.Constant)
                   for n in ast.walk(tree))


def test_finalizer_reports_invalid_observer_terminal_not_just_snapshot_blocker(approved):
    from test_corrective_2 import seed
    finalize = module("m03a.finalizer")
    seed(approved)
    p = approved.run / "observer_completion.json"
    item = json.loads(p.read_text(encoding="utf-8"))
    item["sample_count"] = True
    put_json(p, item)
    result = finalize.finalize_run(approved.path)
    assert "OBSERVER_TERMINAL_INVALID" in result["reasons"]
