"""Fail-closed future execution approval, with no numerical experiment defaults."""
from pathlib import Path
import subprocess

from ..models import digest, integer, text
from ..provenance import file_reference, read_json

EXPECTED_HEAD = "f014e927ba47dbab6598917e45b3f5fa745f2494"
EXPECTED_BRANCH = "feature/plan4-vision-baseline"
EXPECTED_WORKTREE = Path("D:/皇室战争/.worktrees/plan4-vision-baseline")
OUTPUT_ROOT = Path("C:/Users/yurui/Videos/Captures/royale-a1a-stage-a")


def validate_approval(value):
    """Pure shape/semantic validation. Does not establish human authenticity."""
    required = {"schema_version", "approval_type", "approved", "owner_approval_ref",
                "source_revision", "worktree", "configuration_path", "configuration_hash",
                "source_hashes", "tool_hashes", "input", "output_directory", "sampling",
                "resources", "gc_policy", "warmup_frames", "repetition_count", "run_id"}
    if type(value) is not dict or set(value) != required:
        raise ValueError("explicit complete approval manifest required; no defaults")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("unsupported approval schema")
    if value["approval_type"] != "M03-A_EXECUTION" or value["approved"] is not True:
        raise ValueError("future M03-A Owner execution approval required")
    text(value["owner_approval_ref"], "owner approval reference")
    if value["source_revision"] != EXPECTED_HEAD:
        raise ValueError("source revision differs from frozen baseline")
    if Path(value["worktree"]).resolve() != EXPECTED_WORKTREE.resolve():
        raise ValueError("unexpected worktree")
    for k in ("configuration_path", "output_directory"):
        text(value[k], k)
        if not Path(value[k]).is_absolute():
            raise ValueError("explicit absolute paths required")
    text(value["run_id"], "run ID")
    if Path(value["output_directory"]).name != value["run_id"]:
        raise ValueError("run ID must equal the approved output directory name")
    digest(value["configuration_hash"])
    for key in ("source_hashes", "tool_hashes"):
        if type(value[key]) is not dict or not value[key]:
            raise ValueError("complete file hash manifest required")
        for p, h in value[key].items():
            text(p, "hashed path")
            digest(h)
    inp = value["input"]
    if type(inp) is not dict or set(inp) != {"video_path", "video_sha256", "timestamps_path",
                                            "timestamps_sha256", "roi_path", "roi_sha256",
                                            "first_frame", "last_frame_exclusive", "history_policy",
                                            "input_kind", "classification_source", "pts_mapping"}:
        raise ValueError("explicit video, PTS index, ROI and frame range required")
    if inp["input_kind"] not in ("REAL_FOOTAGE", "SYNTHETIC"):
        raise ValueError("explicit video input_kind required; STRUCTURED cannot be decoded")
    if inp["classification_source"] != "OWNER_DECLARATION":
        raise ValueError("classification source must distinguish Owner declaration from verification")
    mapping = inp["pts_mapping"]
    if type(mapping) is not dict or set(mapping) != {"status", "verification_path", "verification_sha256"}:
        raise ValueError("explicit PTS verification status/reference required")
    if mapping["status"] not in ("UNVERIFIED", "VERIFIED"):
        raise ValueError("unsupported PTS verification status")
    for name in ("video", "timestamps", "roi"):
        text(inp[name + "_path"], name + " path")
        if not Path(inp[name + "_path"]).is_absolute():
            raise ValueError("absolute input path required")
        digest(inp[name + "_sha256"])
    integer(inp["first_frame"], "first frame")
    integer(inp["last_frame_exclusive"], "exclusive last frame", 1)
    if inp["last_frame_exclusive"] <= inp["first_frame"]:
        raise ValueError("empty input range")
    if inp["history_policy"] != "COLD_START_AT_FIRST_FRAME":
        raise ValueError("explicit cold-start attribution required")
    sampling = value["sampling"]
    if type(sampling) is not dict or set(sampling) != {"every_n_frames", "tracemalloc_nframe", "observer_interval_ms",
                                                    "ready_timeout_ns", "ready_poll_interval_ns"}:
        raise ValueError("explicit scalar sampling only; allocation snapshot configuration is BLOCKED")
    for name in sampling:
        integer(sampling[name], name, 1)
    if sampling["ready_poll_interval_ns"] > sampling["ready_timeout_ns"]:
        raise ValueError("Ready poll interval exceeds explicitly approved timeout")
    resources = value["resources"]
    if type(resources) is not dict or set(resources) != {"runtime_limit_ns", "private_memory_limit_bytes", "output_limit_bytes",
                                                       "observer_output_limit_bytes", "observer_terminal_reserve_bytes",
                                                       "finalization_output_limit_bytes"}:
        raise ValueError("explicit runtime/private-memory/output safety limits required")
    for name, v in resources.items():
        integer(v, name, 1)
    if resources["observer_output_limit_bytes"] + resources["finalization_output_limit_bytes"] >= resources["output_limit_bytes"]:
        raise ValueError("observer/finalizer partitions must leave an explicit driver budget")
    if resources["observer_terminal_reserve_bytes"] >= resources["observer_output_limit_bytes"]:
        raise ValueError("terminal reserve must leave room for observer CSV")
    integer(value["warmup_frames"], "warmup frames")
    if value["warmup_frames"] >= inp["last_frame_exclusive"] - inp["first_frame"]:
        raise ValueError("warmup leaves no measurement frames")
    integer(value["repetition_count"], "repetition count", 1)
    if value["gc_policy"] not in ("PRESERVE", "COLLECT_AT_BOUNDARIES"):
        raise ValueError("explicit supported GC policy required")
    return value


def require_verified_pts(approval):
    """Evidence-file gate, not an assumption about CAP_PROP_POS_MSEC semantics."""
    mapping = approval["input"]["pts_mapping"]
    if mapping["status"] != "VERIFIED" or not mapping["verification_path"] or not mapping["verification_sha256"]:
        raise ValueError("PTS_MAPPING_UNVERIFIED")
    try:
        digest(mapping["verification_sha256"])
        if file_reference(mapping["verification_path"])["sha256"] != mapping["verification_sha256"]:
            raise ValueError("verification hash mismatch")
        report = read_json(mapping["verification_path"])
        from .pts_evidence import validate_evidence
        return validate_evidence(report, approval["input"])
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise ValueError("PTS_MAPPING_UNVERIFIED: " + str(exc)) from exc


def authorize(path, *, observer=False, finalization=False):
    """Read-only gate; no decoder, Vision constructor, sampling or mkdir."""
    if path is None:
        raise ValueError("approval manifest absent")
    before_hash = file_reference(path)["sha256"]
    approval = validate_approval(read_json(path))
    if not finalization:
        require_verified_pts(approval)
    # Finalizer revalidates PTS after inspecting actual source row presence.
    # No-sample interrupted preparation may produce INCOMPLETE without PTS;
    # finalization=True is never authority to canonicalize unverified samples.
    worktree = Path(approval["worktree"])
    def git(*args):
        return subprocess.run(["git", "-C", str(worktree), *args], check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout.strip()
    if (Path(git("rev-parse", "--show-toplevel")).resolve() != worktree.resolve()
            or git("branch", "--show-current") != EXPECTED_BRANCH
            or git("rev-parse", "HEAD") != approval["source_revision"]):
        raise ValueError("worktree/branch/HEAD mismatch")
    if git("diff", "--name-only") or git("diff", "--cached", "--name-only"):
        raise ValueError("tracked changes must be separately reviewed")
    source_files = set((worktree / "src/cr_elixir_tracker/vision").glob("*.py"))
    tool_files = {p for p in Path(__file__).resolve().parents[1].rglob("*")
                  if p.suffix in (".py", ".ps1", ".json") and "__pycache__" not in p.parts}
    for key, required in (("source_hashes", source_files), ("tool_hashes", tool_files)):
        declared = {Path(p).resolve(): h for p, h in approval[key].items()}
        if set(declared) != {p.resolve() for p in required}:
            raise ValueError("incomplete or extra source/tool hash manifest")
        for p, h in declared.items():
            if file_reference(p)["sha256"] != h:
                raise ValueError("source/tool hash mismatch")
    for name in ("video", "timestamps", "roi"):
        if file_reference(approval["input"][name + "_path"])["sha256"] != approval["input"][name + "_sha256"]:
            raise ValueError("input hash mismatch")
    if file_reference(approval["configuration_path"])["sha256"] != approval["configuration_hash"]:
        raise ValueError("configuration hash mismatch")
    configuration = read_json(approval["configuration_path"])
    if (type(configuration) is not dict or set(configuration) != {"schema_version", "recognition_mode", "profile", "pipeline_config", "candidate_config"}
            or type(configuration["schema_version"]) is not int or configuration["schema_version"] != 1
            or configuration["recognition_mode"] != "DISABLED_NO_REAL_TEMPLATES"):
        raise ValueError("only explicit unchanged recognition-disabled real-input baseline supported")
    output = Path(approval["output_directory"])
    resolved = output.resolve()
    if not resolved.is_relative_to(OUTPUT_ROOT.resolve()) or resolved == OUTPUT_ROOT.resolve():
        raise ValueError("output outside isolated approved root")
    if output.is_symlink() or (output.exists() and not observer and not finalization):
        raise FileExistsError(str(output))
    if (observer or finalization) and not output.is_dir():
        raise ValueError("observer requires an already authorized active run directory")
    if not output.parent.is_dir():
        raise ValueError("output parent needs separate Owner-approved creation")
    if file_reference(path)["sha256"] != before_hash:
        raise ValueError("approval manifest changed during authorization")
    return approval, configuration
