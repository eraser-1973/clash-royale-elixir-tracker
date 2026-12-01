"""Read-only observer authorization; never samples or imports Vision."""
import argparse
import json
import sys
from pathlib import Path

from .config import authorize
from ..provenance import file_reference, read_json
from .metadata import fixture_metadata
from ..csv_evidence import MEMORY_COLUMNS, json_text, missing_contract
from .observer_model import validate_identity
from .contracts import METADATA_FILES, sample_values, read_phase_events
from .handshake import sampling_hash, OBSERVER_VERSION


def check_identity(identity, pid, start, approval_hash, run_id):
    validate_identity(identity)
    if (identity.get("pid") != pid or identity.get("creation_filetime_100ns") != start
            or identity.get("approval_sha256") != approval_hash or identity.get("run_id") != run_id):
        raise ValueError("target PID/start/approval identity mismatch")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approval", required=True, type=Path)
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--start", required=True, type=int)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    try:
        a, configuration = authorize(args.approval, observer=True)
        identity = read_json(Path(a["output_directory"]) / "target_identity.json")
        check_identity(identity, args.pid, args.start, file_reference(args.approval)["sha256"], args.run_id)
        run = Path(a["output_directory"])
        refs = {n: file_reference(run / n) for n in METADATA_FILES}
        event = read_phase_events(run / "phase_events.jsonl", identity, a["repetition_count"])[-1]
        base = sample_values(a, configuration, identity, "EXTERNAL_PROCESS", 0, event, refs)
        print(json.dumps(dict(output_directory=a["output_directory"], **a["resources"],
                              observer_interval_ms=a["sampling"]["observer_interval_ms"],
                              target_identity=identity, memory_columns=MEMORY_COLUMNS,
                              input_kind=a["input"]["input_kind"], recognition_mode=configuration["recognition_mode"],
                              source_references_json=json_text(fixture_metadata(a)["references"]),
                              base_sample=base, repetition_count=a["repetition_count"],
                              missing_reason_policy=missing_contract(base)[1],
                              observer_version=OBSERVER_VERSION,
                              observer_sha256=file_reference(Path(__file__).with_name("process_observer.ps1"))["sha256"],
                              sample_configuration_hash=sampling_hash(a))))
    except (ValueError, TypeError, OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
