import importlib
from pathlib import Path
import subprocess
import sys

import pytest


def test_default_prepare_does_not_import_pipeline_or_write(tmp_path, monkeypatch):
    driver = importlib.import_module("tools.a1a_stage_a.m03a.driver")
    monkeypatch.chdir(tmp_path)
    assert driver.main([]) == 0
    assert list(tmp_path.iterdir()) == []
    assert not any(n.startswith("cr_elixir_tracker.vision") for n in sys.modules)
    assert "cv2" not in sys.modules
    assert "numpy" not in sys.modules


def test_execute_without_approval_is_blocked_before_any_output(tmp_path):
    driver = importlib.import_module("tools.a1a_stage_a.m03a.driver")
    assert driver.main(["--mode", "execute", "--approval", str(tmp_path / "absent.json")]) != 0
    assert list(tmp_path.iterdir()) == []


def test_gate_rejects_absent_configuration_and_resource_defaults():
    c = importlib.import_module("tools.a1a_stage_a.m03a.config")
    with pytest.raises((ValueError, TypeError)):
        c.validate_approval({})
    for missing in ["sampling", "resources", "gc_policy", "input", "configuration_hash"]:
        with pytest.raises((ValueError, TypeError)):
            c.validate_approval({"approval_type": "M03-A_EXECUTION", missing: None})


def test_exclusive_run_creation_never_overwrites_existing_directory(tmp_path):
    p = importlib.import_module("tools.a1a_stage_a.provenance")
    existing = tmp_path / "run"
    existing.mkdir()
    marker = existing / "marker"
    marker.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        p.create_run_directory(existing, tmp_path)
    assert marker.read_bytes() == b"original"
    with pytest.raises(ValueError):
        p.create_run_directory(tmp_path.parent / "escape", tmp_path)


def test_prepare_never_loads_optional_runtime_dependencies(tmp_path, monkeypatch):
    import builtins
    original = builtins.__import__
    def guarded(name, *args, **kwargs):
        if name.startswith(('cv2', 'numpy', 'cr_elixir_tracker')):
            raise AssertionError('prepare imported optional runtime')
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', guarded)
    monkeypatch.chdir(tmp_path)
    assert importlib.import_module('tools.a1a_stage_a.m03a.driver').main(['--mode', 'check']) == 0
    assert list(tmp_path.iterdir()) == []


def test_powershell_observer_prepare_is_read_only():
    path = Path("tools/a1a_stage_a/m03a/process_observer.ps1")
    assert path.exists(), "external observer is not implemented"
    # Corrective pass permits parsing only, never executing even prepare mode.
    command = ("$t=$null;$e=$null;[System.Management.Automation.Language.Parser]::ParseFile('"
               + str(path.resolve()).replace("'", "''")
               + "',[ref]$t,[ref]$e)|Out-Null;if($e.Count){exit 1};'PARSE_ONLY_OK'")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "PARSE_ONLY_OK" in result.stdout


def synthetic_approval_shape():
    # Synthetic-only; Pass #2 permits a temporary test manifest, never real authority.
    return dict(schema_version=1, approval_type="M03-A_EXECUTION", approved=True,
                owner_approval_ref="UNIT_FIXTURE_NOT_OWNER_AUTHORIZATION",
                source_revision="f014e927ba47dbab6598917e45b3f5fa745f2494",
                worktree="D:/皇室战争/.worktrees/plan4-vision-baseline",
                configuration_path="C:/unit/config.json", configuration_hash="b" * 64,
                source_hashes={"C:/unit/source.py": "c" * 64},
                tool_hashes={"C:/unit/tool.py": "d" * 64},
                input=dict(video_path="C:/unit/video.mp4", video_sha256="e" * 64,
                           timestamps_path="C:/unit/timestamps.csv", timestamps_sha256="f" * 64,
                           roi_path="C:/unit/roi.json", roi_sha256="a" * 64,
                           first_frame=0, last_frame_exclusive=3, history_policy="COLD_START_AT_FIRST_FRAME",
                           input_kind="SYNTHETIC", classification_source="OWNER_DECLARATION",
                           pts_mapping=dict(status="UNVERIFIED", verification_path=None, verification_sha256=None)),
                output_directory="C:/unit/run", run_id="run", warmup_frames=0, repetition_count=1,
                sampling=dict(every_n_frames=1, tracemalloc_nframe=1, observer_interval_ms=1,
                              ready_timeout_ns=1000000000, ready_poll_interval_ns=1000000),
                resources=dict(runtime_limit_ns=1, private_memory_limit_bytes=2,
                               output_limit_bytes=10, observer_output_limit_bytes=4,
                               observer_terminal_reserve_bytes=2, finalization_output_limit_bytes=3),
                gc_policy="PRESERVE")


def test_complete_shape_has_no_implicit_sampling_or_resource_defaults():
    c = importlib.import_module("tools.a1a_stage_a.m03a.config")
    value = synthetic_approval_shape()
    assert c.validate_approval(value) is value
    for key in value:
        with pytest.raises((ValueError, TypeError)):
            c.validate_approval({k: v for k, v in value.items() if k != key})
    for section in ("resources", "sampling", "input"):
        for key in value[section]:
            changed = value | {section: {k: v for k, v in value[section].items() if k != key}}
            with pytest.raises((ValueError, TypeError)):
                c.validate_approval(changed)


@pytest.mark.parametrize("value", [1.2, True, -1, None])
def test_sampling_requires_exact_positive_integers(value):
    c = importlib.import_module("tools.a1a_stage_a.m03a.config")
    approval = synthetic_approval_shape()
    approval["sampling"]["every_n_frames"] = value
    with pytest.raises((ValueError, TypeError)):
        c.validate_approval(approval)


def test_source_timestamp_conversion_preserves_original_text_and_never_uses_fps():
    runtime = importlib.import_module("tools.a1a_stage_a.m03a.runtime")
    assert runtime.source_ns("143.348530") == 143348530000
    assert runtime.source_ns("0.016666666666666666") == 16666667
    for bad in ("NaN", "Infinity", "-1", 1.0):
        with pytest.raises((ValueError, TypeError)):
            runtime.source_ns(bad)
    assert "cv2" not in sys.modules


def test_observer_identity_validation_rejects_pid_reuse():
    gate = importlib.import_module("tools.a1a_stage_a.m03a.observer_gate")
    identity = dict(pid=12, creation_filetime_100ns=30, approval_sha256="a" * 64, run_id="unit")
    gate.check_identity(identity, 12, 30, "a" * 64, "unit")
    for pid, start, digest in [(13, 30, "a" * 64), (12, 31, "a" * 64), (12, 30, "b" * 64)]:
        with pytest.raises(ValueError):
            gate.check_identity(identity, pid, start, digest, "unit")


def test_no_execution_test_imported_runtime_vision():
    assert "cv2" not in sys.modules
    assert not any(n.startswith("cr_elixir_tracker.vision") for n in sys.modules)


def test_configuration_provenance_keeps_float_parameters_as_original_text(tmp_path):
    runtime = importlib.import_module("tools.a1a_stage_a.m03a.runtime")
    serializer = importlib.import_module("tools.a1a_stage_a.serializer")
    p = tmp_path / "synthetic_config.json"
    p.write_bytes(b'{"appearance_rmse":12.0,"fraction":0.25}')
    snapshot = runtime.configuration_snapshot(p)
    assert snapshot["original_json_text"] == '{"appearance_rmse":12.0,"fraction":0.25}'
    encoded = serializer.line(snapshot)
    assert b'12.0' in encoded


def test_array_owner_estimate_deduplicates_shared_buffers_without_native_sampling():
    from types import SimpleNamespace as NS
    runtime = importlib.import_module("tools.a1a_stage_a.m03a.runtime")
    backing = b"synthetic"
    a, b = NS(base=backing), NS(base=backing)
    pipeline = NS(_last_frame=None, _mask=a, _previous=None,
                  _views={"one": NS(patch=b)}, _tracker=NS(_tracks=(NS(patch=b),)))
    result = runtime._ownership(pipeline)
    assert result["array_wrapper_count"] == 2
    assert len(result["backing_allocations"]) == 1
    assert result["backing_allocations"][0]["backing_bytes"] == 9
    assert set(result["backing_allocations"][0]["scopes"]) == {"mask", "candidate_view", "tracker_patch"}
    assert result["total_memory_bytes"] is None


def test_provenance_hash_and_duplicate_json_keys(tmp_path):
    p = importlib.import_module("tools.a1a_stage_a.provenance")
    f = tmp_path / "unit.txt"
    f.write_bytes(b"abc")
    assert p.file_reference(f)["sha256"] == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert p.file_reference(f)["byte_size"] == 3
    f.write_bytes(b'{"x":1,"x":2}')
    with pytest.raises(ValueError):
        p.read_json(f)


def test_direct_runtime_entry_also_requires_approval_before_optional_imports(monkeypatch):
    import builtins
    runtime = importlib.import_module("tools.a1a_stage_a.m03a.runtime")
    original = builtins.__import__
    def guarded(name, *args, **kwargs):
        if name.startswith(("cv2", "numpy", "cr_elixir_tracker")):
            raise AssertionError("runtime attempted optional imports before approval")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded)
    with pytest.raises(ValueError, match="approval"):
        runtime.execute_approved({}, {}, None)
