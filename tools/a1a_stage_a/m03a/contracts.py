"""Pure sample/phase contracts and read-only evidence validation (no sampling)."""
import json
from datetime import datetime

from ..csv_evidence import json_text, validate_missing_reasons
from ..models import integer
from .metadata import fixture_metadata, accounting_metadata
from .phases import PHASES, PhaseState
from .pts_evidence import checked_reference

METADATA_FILES = ('environment_metadata.json', 'source_revision.json', 'configuration_snapshot.json', 'fixture_manifest.json')
LAST_SAMPLE_FIELDS = ('record_sequence', 'sample_id', 'sample_time', 'observer_monotonic_ns',
                      'process_working_set_bytes', 'process_private_memory_bytes', 'process_peak_working_set_bytes')
ACCOUNTING_FIELDS = ('accounting_method', 'accounting_method_version', 'dedup_scope', 'shared_allocation_policy',
    'ownership_scope', 'native_coverage', 'excluded_allocations', 'serialization_copy_policy',
    'allocator_status', 'gc_status', 'observer_status', 'uncertainty')


def sample_values(a, config, identity, source, sequence, event, metadata_refs):
    if source not in ('DRIVER_PYTHON', 'EXTERNAL_PROCESS'):
        raise ValueError('unknown sample source')
    result = dict(record_sequence=sequence, sample_sequence=sequence,
        sample_id=f'{identity["run_id"]}:{source}:{sequence}', measurement_id='M03-A', measurement_stage='A',
        implementation_revision=a['source_revision'], record_type='MEMORY_SAMPLE', evidence_kind='BASELINE_ONLY',
        input_kind=a['input']['input_kind'], recognition_mode=config['recognition_mode'],
        run_id=identity['run_id'], approval_sha256=identity['approval_sha256'], sample_source=source,
        target_pid=identity['pid'], target_creation_filetime_100ns=identity['creation_filetime_100ns'],
        phase=event['phase'], repetition=event['repetition_id'], repetition_id=event['repetition_id'],
        phase_event_sequence=event['event_sequence'], phase_event_monotonic_ns=event['monotonic_timestamp_ns'],
        source_references_json=json_text(fixture_metadata(a)['references']),
        metadata_references_json=json_text(metadata_refs))
    result.update({k: v for k, v in accounting_metadata(source, a['gc_policy']).items() if k in ACCOUNTING_FIELDS})
    return result


def read_phase_events(path, identity, repetition_count):
    events = []
    state = PhaseState(repetition_count)
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            event = json.loads(line)
            required = {'run_id', 'approval_sha256', 'event_sequence', 'phase', 'repetition_id', 'monotonic_timestamp_ns'}
            if event.get('phase') == 'PRE_WARMUP': required.add('source_timeline')
            if set(event) != required:
                raise ValueError('phase event schema mismatch')
            if (event['run_id'] != identity['run_id'] or event['approval_sha256'] != identity['approval_sha256']
                    or event['phase'] not in PHASES):
                raise ValueError('phase event identity/phase mismatch')
            for k in ('event_sequence', 'repetition_id', 'monotonic_timestamp_ns'): integer(event[k], k)
            state.add(event)
            if event['phase'] == 'PRE_WARMUP':
                from .virtual_clock import TIME_SEMANTICS, VIRTUAL_CLOCK_POLICY, FORMULA
                timeline = event['source_timeline']
                expected_keys = {'time_semantics','virtual_clock_policy','source_time_base','source_pts_origin_ns',
                    'virtual_clock_anchor_monotonic_ns','mapping_formula','mapping_version','repetition_id',
                    'timestamp_mapping_reference','per_frame_evidence_reference'}
                if (type(timeline) is not dict or set(timeline) != expected_keys or
                        timeline['time_semantics'] != TIME_SEMANTICS or timeline['virtual_clock_policy'] != VIRTUAL_CLOCK_POLICY
                        or timeline['mapping_formula'] != FORMULA or type(timeline['mapping_version']) is not int
                        or timeline['mapping_version'] != 1 or timeline['repetition_id'] != event['repetition_id']
                        or timeline['virtual_clock_anchor_monotonic_ns'] != event['monotonic_timestamp_ns']):
                    raise ValueError('source timeline metadata mismatch')
                integer(timeline['source_pts_origin_ns'],'source origin')
                checked_reference(timeline['timestamp_mapping_reference'])
                checked_reference(timeline['per_frame_evidence_reference'])
            events.append(event)
    return events


def validate_source_timelines(events, approval, pts_report):
    from .pts_evidence import read_source_mapping
    from ..provenance import file_reference
    origin = read_source_mapping(approval['input'])[approval['input']['first_frame']][1]
    reference = file_reference(approval['input']['timestamps_path'])
    for event in events:
        if event['phase'] != 'PRE_WARMUP': continue
        meta = event['source_timeline']
        if (meta['source_pts_origin_ns'] != origin or meta['source_time_base'] != pts_report['source_time_base']
                or meta['timestamp_mapping_reference'] != reference
                or meta['per_frame_evidence_reference'] != pts_report['per_frame_mapping_evidence_reference']):
            raise ValueError('source timeline is not bound to approved PTS evidence')


def validate_sample(row, a, config, identity, source, *, previous_sequence=-1, previous_time=-1,
                    events, metadata_refs):
    """Every row validated before finalizer writes; do not relabel or drop evidence."""
    validate_missing_reasons(row)
    def number(k, minimum=0):
        v = row.get(k)
        if type(v) is not str or not v.isascii() or not v.isdigit() or str(int(v)) != v or int(v) < minimum:
            raise ValueError('invalid integer sample field: ' + k)
        return int(v)
    seq = number('record_sequence')
    if seq <= previous_sequence or number('sample_sequence') != seq:
        raise ValueError('sample sequence duplicate/nonincreasing/mismatched')
    phase_seq = number('phase_event_sequence')
    if phase_seq >= len(events): raise ValueError('sample phase event absent')
    event = events[phase_seq]
    expected = sample_values(a, config, identity, source, seq, event, metadata_refs)
    for k, v in expected.items():
        # Compare parsed references, not incidental whitespace/key order.
        if k in ('source_references_json', 'metadata_references_json'):
            if json.loads(row[k]) != json.loads(v): raise ValueError('sample reference mismatch: ' + k)
        elif row.get(k) != str(v):
            raise ValueError('sample identity/contract mismatch: ' + k)
    if number('repetition_id') >= a['repetition_count']:
        raise ValueError('sample repetition outside approved run')
    for ref in metadata_refs.values(): checked_reference(ref)
    if set(metadata_refs) != set(METADATA_FILES): raise ValueError('canonical metadata references required')
    stamp = datetime.fromisoformat(row['sample_time'])
    if stamp.tzinfo is None or row['sample_time'] != row['observed_at_utc']:
        raise ValueError('sample timestamp missing/timezone/alias mismatch')
    mono = number('observed_monotonic_ns')
    if mono < previous_time: raise ValueError('sample observation clock regressed')
    if mono < event['monotonic_timestamp_ns']:
        raise ValueError('sample refers to a later local phase event')
    if source == 'EXTERNAL_PROCESS':
        ticks, frequency = number('observer_timestamp_ticks'), number('observer_timestamp_frequency', 1)
        observer = number('observer_monotonic_ns')
        if (row['observer_timestamp_clock'] != 'WINDOWS_QPC' or observer != ticks * 1000000000 // frequency
                or number('observer_monotonic_timestamp') != observer or mono != observer
                or row['driver_monotonic_ns'] != ''):
            raise ValueError('observer clock metadata inconsistent')
        for k in ('process_working_set_bytes', 'process_private_memory_bytes', 'process_peak_working_set_bytes'): number(k)
    else:
        if number('driver_monotonic_ns') != mono: raise ValueError('driver clock metadata inconsistent')
        for k in ('python_current_bytes', 'python_phase_peak_bytes', 'python_repetition_peak_bytes', 'python_whole_run_peak_bytes'): number(k)
    if row['source_frame_index']:
        index = number('source_frame_index')
        if not a['input']['first_frame'] <= index < a['input']['last_frame_exclusive']:
            raise ValueError('source frame outside approved scope')
        from .runtime import source_ns
        if number('source_pts_ns') != source_ns(row['source_pts_text']):
            raise ValueError('source PTS mismatch')
        from .pts_evidence import read_source_mapping
        original_source_pts = read_source_mapping(a['input'])[index][1]
        if number('source_pts_ns') != original_source_pts:
            raise ValueError('sample source PTS differs from original mapping')
        pre = next(e for e in events if e['phase']=='PRE_WARMUP' and e['repetition_id']==number('repetition_id'))
        timeline = pre['source_timeline']
        expected_virtual = timeline['virtual_clock_anchor_monotonic_ns'] + original_source_pts - timeline['source_pts_origin_ns']
        if number('pipeline_capture_virtual_ns') != expected_virtual:
            raise ValueError('sample source/virtual time mapping mismatch')
    elif row['source_pts_ns'] or row['source_pts_text']:
        raise ValueError('source PTS requires frame index')
    if source == 'DRIVER_PYTHON' and event['phase'] == 'STABLE_SAMPLING' and not row['source_frame_index']:
        raise ValueError('stable driver sample requires explicit source frame context')
    if type(json.loads(row['missing_reasons_json'])) is not dict:
        raise ValueError('explicit missing-reason mapping required')
    return seq, mono
