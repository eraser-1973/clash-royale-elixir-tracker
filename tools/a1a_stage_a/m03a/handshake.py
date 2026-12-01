"""Read-only Ready validation. No native process access or implicit timeout."""
import hashlib
from pathlib import Path

from ..csv_evidence import json_text, read_memory_rows
from ..provenance import read_json, file_reference
from .contracts import METADATA_FILES, read_phase_events, validate_sample

OBSERVER_VERSION = 'a1a-process-observer-v3'


def sampling_hash(approval):
    return hashlib.sha256(json_text(approval['sampling']).encode('utf-8')).hexdigest()


def validate_ready(run, a, config, identity):
    run = Path(run)
    ready = read_json(run / 'observer_ready.json')
    observer = Path(__file__).with_name('process_observer.ps1')
    expected = dict(run_id=identity['run_id'], approval_sha256=identity['approval_sha256'],
        target_pid=identity['pid'], target_creation_filetime_100ns=identity['creation_filetime_100ns'],
        observer_version=OBSERVER_VERSION, observer_sha256=file_reference(observer)['sha256'],
        sample_configuration_hash=sampling_hash(a))
    if type(ready) is not dict or set(ready) != set(expected) | {'first_sample_timestamp', 'first_sample_sequence', 'first_sample'}:
        raise ValueError('READY schema mismatch')
    if any(ready[k] != v for k, v in expected.items()) or type(ready['first_sample_sequence']) is not int:
        raise ValueError('READY identity/hash mismatch')
    rows = read_memory_rows(run / 'observer_memory_samples.csv')
    try:
        first = next(rows, None)
    finally:
        rows.close()
    if first is None: raise ValueError('READY requires first valid process sample')
    refs = {n: file_reference(run / n) for n in METADATA_FILES}
    events = read_phase_events(run / 'phase_events.jsonl', identity, a['repetition_count'])
    validate_sample(first, a, config, identity, 'EXTERNAL_PROCESS', events=events, metadata_refs=refs)
    if int(first['process_private_memory_bytes']) > a['resources']['private_memory_limit_bytes']:
        raise ValueError('READY first process sample exceeds approved private memory safety limit')
    if (first['record_sequence'] != '0' or ready['first_sample_sequence'] != 0
            or ready['first_sample_timestamp'] != first['sample_time'] or ready['first_sample'] != first):
        raise ValueError('READY first sample mismatch')
    return ready


def wait_for_ready(run, a, config, identity, *, now, pause):
    # Explicitly injected clock/wait in tests. Real runtime passes monotonic_ns/sleep.
    started = now()
    timeout, interval = a['sampling']['ready_timeout_ns'], a['sampling']['ready_poll_interval_ns']
    while now() - started < timeout:
        if (Path(run) / 'observer_ready.json').exists():
            return validate_ready(run, a, config, identity)  # Invalid Ready fails immediately.
        pause(interval / 1000000000)
    raise ValueError('OBSERVER_READY_TIMEOUT: preparation incomplete; no Vision/decode permitted')
