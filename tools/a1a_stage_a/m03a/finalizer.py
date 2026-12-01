"""Authorized two-phase finalization. Only finalize_run(path) is a public writer.

This is an operational accidental-bypass gate, not a Python-code security sandbox.
Planning is pure/read-only; all exclusive writes occur after file authorization.
"""
import argparse
import hashlib
from pathlib import Path
import sys

from .config import authorize, require_verified_pts
from .observer_model import validate_identity
from .contracts import METADATA_FILES, LAST_SAMPLE_FIELDS, read_phase_events, validate_sample
from ..csv_evidence import MEMORY_COLUMNS, read_memory_rows, csv_line, json_text
from ..provenance import read_json, file_reference


def _json_bytes(value):
    return (json_text(value) + '\n').encode('utf-8')


def _plan_finalization(run, approval, configuration, approval_hash):
    """Read-only plan; no writer, mkdir, sampling, Vision or callbacks."""
    reasons = ['ALLOCATION_SNAPSHOTS_NOT_EVALUATED_RESOURCE_POLICY_BLOCKED']
    target_path = run / 'target_identity.json'
    if not target_path.is_file():
        raise ValueError('target identity evidence required')
    target = validate_identity(read_json(target_path))
    if target['run_id'] != approval['run_id'] or target['approval_sha256'] != approval_hash:
        raise ValueError('target run/approval manifest hash mismatch')
    terminals = {}
    for source, name in [('DRIVER_PYTHON', 'driver_completion.json'), ('EXTERNAL_PROCESS', 'observer_completion.json')]:
        if (run / name).is_file():
            item = read_json(run / name)
            if type(item) is not dict:
                raise ValueError('terminal must be an object')
            if item.get('target_identity') != target:
                raise ValueError('terminal process/run/approval identity mismatch')
            terminals[source] = item
        else:
            reasons.append(('DRIVER' if source == 'DRIVER_PYTHON' else 'OBSERVER') + '_COMPLETION_MISSING')
    raw_rows = {source: list(read_memory_rows(run / name)) if (run / name).is_file() else []
        for source,name in (('DRIVER_PYTHON','driver_memory_samples.csv'),('EXTERNAL_PROCESS','observer_memory_samples.csv'))}
    sample_rows = {}
    has_samples = any(raw_rows.values())
    canonical_allowed = True
    pts_report = None
    if has_samples:
        try:
            pts_report = require_verified_pts(approval)
        except (OSError,ValueError,TypeError,KeyError):
            reasons.append('PTS_MAPPING_UNVERIFIED')
            canonical_allowed = False
    # Blocked PTS means no sample is accepted. Preserve/count original rows,
    # explicitly defer dependent validation, and still audit Ready/terminals.
    validate_rows = has_samples and pts_report is not None
    refs = {n: file_reference(run / n) for n in METADATA_FILES} if validate_rows else {}
    events = read_phase_events(run / 'phase_events.jsonl', target, approval['repetition_count']) if validate_rows else []
    if validate_rows:
        from .contracts import validate_source_timelines
        validate_source_timelines(events,approval,pts_report)
    for source, name in [('DRIVER_PYTHON', 'driver_memory_samples.csv'), ('EXTERNAL_PROCESS', 'observer_memory_samples.csv')]:
        rows = raw_rows[source]
        sequence, timestamp = -1, -1
        for row in rows if validate_rows else []:
            sequence, timestamp = validate_sample(row, approval, configuration, target, source,
                previous_sequence=sequence, previous_time=timestamp, events=events, metadata_refs=refs)
        if not rows:
            reasons.append(('DRIVER' if source == 'DRIVER_PYTHON' else 'OBSERVER') + '_SAMPLES_MISSING')
        sample_rows[source] = rows
        terminal = terminals.get(source)
        if terminal is None:
            continue
        wanted = 'DRIVER_COMPLETE' if source == 'DRIVER_PYTHON' else 'NORMAL_TARGET_EXIT'
        prefix = 'DRIVER' if source == 'DRIVER_PYTHON' else 'OBSERVER'
        count = terminal.get('sample_count')
        if (type(count) is not int or count < 0 or terminal.get('run_id') != target['run_id']
                or terminal.get('approval_sha256') != approval_hash
                or terminal.get('completion_reference') != ('driver_completion.json' if prefix == 'DRIVER' else 'observer_completion.json')
                or terminal.get('terminal_state') != terminal.get('status')):
            reasons.append(prefix + '_TERMINAL_INVALID')
        if terminal.get('status') != wanted or terminal.get('error_reason') is not None or not rows:
            reasons.append(prefix + '_INCOMPLETE')
        mismatch = type(count) is not int or count != len(rows)
        if source == 'EXTERNAL_PROCESS':
            first = rows[0]['sample_time'] if rows else None
            last = rows[-1]['sample_time'] if rows else None
            last_sample = {k: rows[-1][k] for k in LAST_SAMPLE_FIELDS} if rows else None
            mismatch |= (terminal.get('first_sample_timestamp') != first or terminal.get('last_sample_timestamp') != last
                         or terminal.get('last_successful_sample') != last_sample)
            if not all(type(terminal.get(k)) is str and terminal[k] for k in ('observer_started_at', 'observer_ended_at')):
                reasons.append('OBSERVER_TERMINAL_INVALID')
            driver_path = run / 'driver_completion.json'
            if (not driver_path.is_file() or terminal.get('driver_completion_reference') != file_reference(driver_path)):
                reasons.append('OBSERVER_DRIVER_COMPLETION_REFERENCE_MISMATCH')
        if mismatch:
            reasons.append(prefix + '_TERMINAL_SAMPLE_MISMATCH')
    claims_success = any(t.get('status') in ('DRIVER_COMPLETE','NORMAL_TARGET_EXIT') for t in terminals.values())
    if has_samples or claims_success:
        from .handshake import validate_ready
        try:
            validate_ready(run,approval,configuration,target)
        except (ValueError,TypeError,OSError,KeyError):
            reasons.append('OBSERVER_READY_INVALID_OR_MISSING')
            canonical_allowed = False
    if validate_rows:
        from .phases import PhaseState
        state = PhaseState(approval['repetition_count'])
        for event in events: state.add(event)
        reasons.extend(state.completeness_reasons())
    result = dict(status='INCOMPLETE', run_id=target['run_id'], approval_sha256=approval_hash,
        reasons=sorted(set(reasons)), target_identity=target,
        sample_counts={k: len(v) for k, v in sample_rows.items()},
        sample_validation=('VALIDATED' if validate_rows else 'NOT_EVALUATED_PTS_BLOCKED' if has_samples else 'NO_SAMPLES'),
        merge_order='DRIVER_THEN_OBSERVER; sequence scope=(run_id,sample_source), strictly increasing',
        allocation_snapshots=dict(status='NOT_EVALUATED', reason='Reviewed bounded snapshot resource policy absent'))
    planned = {}
    rows = sample_rows['DRIVER_PYTHON'] + sample_rows['EXTERNAL_PROCESS']
    if rows and canonical_allowed:  # Never canonicalize unverified PTS/Ready evidence.
        planned['raw_memory_samples.csv'] = csv_line(MEMORY_COLUMNS) + b''.join(
            csv_line([r[k] for k in MEMORY_COLUMNS]) for r in rows)
    planned['completion.json'] = _json_bytes(result)
    inventory = []
    existing_bytes = 0
    for p in sorted(run.rglob('*')):
        if p.is_file():
            ref = file_reference(p)
            inventory.append(dict(relative_path=p.relative_to(run).as_posix(), sha256=ref['sha256'], byte_size=ref['byte_size']))
            existing_bytes += ref['byte_size']
    for name, data in planned.items():
        inventory.append(dict(relative_path=name, sha256=hashlib.sha256(data).hexdigest(), byte_size=len(data)))
    manifest = _json_bytes(dict(run_id=target['run_id'], approval_sha256=approval_hash,
        files=sorted(inventory, key=lambda r: r['relative_path']),
        self_exclusion='output_manifest.json only; written last'))
    # Include the exact future manifest bytes BEFORE writing it (no estimate).
    new_bytes = sum(map(len, planned.values())) + len(manifest)
    if (existing_bytes + new_bytes > approval['resources']['output_limit_bytes']
            or new_bytes > approval['resources']['finalization_output_limit_bytes']):
        result['reasons'] = sorted(set(result['reasons'] + ['OUTPUT_LIMIT_REACHED']))
        # No canonical merge or final manifest is emitted on budget failure.
        planned = {'completion.json': _json_bytes(result)}
        completion_bytes = len(planned['completion.json'])
        if (completion_bytes > approval['resources']['finalization_output_limit_bytes']
                or existing_bytes + completion_bytes > approval['resources']['output_limit_bytes']):
            # Return explicit INCOMPLETE without adding any bytes beyond an approved
            # limit. Missing persisted completion is never evidence of success.
            result['completion_persistence'] = 'NOT_WRITTEN_OUTPUT_LIMIT'
            planned = {}
    else:
        planned['output_manifest.json'] = manifest
    return result, planned


def finalize_run(approval_manifest_path, *, expected_approval_sha256=None):
    """The single supported public finalizer writer; actual manifest file required.

    It never creates a run. A caller hash is only an additional check; actual bytes
    are rehashed and must equal the existing target identity's approved hash.
    """
    if approval_manifest_path is None:
        raise ValueError('approval manifest absent')
    actual = file_reference(approval_manifest_path)['sha256']
    if expected_approval_sha256 is not None and expected_approval_sha256 != actual:
        raise ValueError('approval manifest hash mismatch')
    approval, configuration = authorize(approval_manifest_path, finalization=True)
    run = Path(approval['output_directory'])
    if not run.is_dir() or run.is_symlink():
        raise ValueError('existing approved run required')
    if any(p.is_symlink() for p in run.rglob('*')):
        raise ValueError('symlink run evidence forbidden')
    for n in ('raw_memory_samples.csv', 'completion.json', 'output_manifest.json'):
        if (run / n).exists():
            raise FileExistsError(n)
    result, planned = _plan_finalization(run, approval, configuration, actual)
    if file_reference(approval_manifest_path)['sha256'] != actual:
        raise ValueError('approval manifest changed before finalization')
    # Serialized planning has completed and passed validation; manifest is LAST.
    for name, data in planned.items():
        with (run / name).open('xb') as stream:
            stream.write(data)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--approval', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = finalize_run(args.approval)
    except (ValueError, TypeError, OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0 if result['status'] == 'COMPLETE' else 2


if __name__ == '__main__':
    raise SystemExit(main())
