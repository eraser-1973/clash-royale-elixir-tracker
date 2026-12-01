"""Pass #2 synthetic regressions. No child process, decoder, Vision or sampling."""
import ast
import copy
import hashlib
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


def mod(name):
    return importlib.import_module('tools.a1a_stage_a.' + name)


def put(path, value):
    path.write_text(json.dumps(value, sort_keys=True), encoding='utf-8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def approved(tmp_path, monkeypatch):
    """Real temporary manifest file; fake Git only, never real execution authority."""
    from test_m03a_safety import synthetic_approval_shape
    c = mod('m03a.config')
    a = synthetic_approval_shape()
    wt = tmp_path / 'worktree'
    sources = wt / 'src/cr_elixir_tracker/vision'
    sources.mkdir(parents=True)
    (sources / 'unit.py').write_text('# synthetic source\n')
    root = tmp_path / 'outputs'
    root.mkdir()
    run = root / 'unit-run'
    run.mkdir()
    monkeypatch.setattr(c, 'EXPECTED_WORKTREE', wt)
    monkeypatch.setattr(c, 'OUTPUT_ROOT', root)
    monkeypatch.setattr(c.subprocess, 'run', lambda args, **kw: SimpleNamespace(stdout=(
        str(wt) if args[-1] == '--show-toplevel' else c.EXPECTED_BRANCH if args[-1] == '--show-current'
        else c.EXPECTED_HEAD if args[-1] == 'HEAD' else '')))
    a.update(worktree=str(wt), output_directory=str(run), run_id=run.name)
    for key, name in [('video', 'synthetic_input.bin'), ('timestamps', 'synthetic_mapping.csv'), ('roi', 'synthetic_roi.json')]:
        p = tmp_path / name
        p.write_bytes(b'frame_index,video_time_s\n0,0\n1,0.000000001\n2,0.000000002\n' if key=='timestamps' else b'synthetic structural fixture, not media')
        a['input'][key + '_path'], a['input'][key + '_sha256'] = str(p), sha(p)
    p = tmp_path / 'configuration.json'
    config = dict(schema_version=1, recognition_mode='DISABLED_NO_REAL_TEMPLATES',
                  profile={}, pipeline_config={}, candidate_config={})
    put(p, config)
    a.update(configuration_path=str(p), configuration_hash=sha(p),
             source_hashes={str(sources / 'unit.py'): sha(sources / 'unit.py')},
             tool_hashes={str(p.resolve()): sha(p) for p in Path('tools/a1a_stage_a').rglob('*')
                         if p.suffix in ('.py', '.ps1', '.json') and '__pycache__' not in p.parts})
    a['resources'].update(output_limit_bytes=1000000, observer_output_limit_bytes=200000,
                          observer_terminal_reserve_bytes=100000, finalization_output_limit_bytes=400000,
                          private_memory_limit_bytes=1000)
    path = tmp_path / 'SYNTHETIC_TEST_ONLY_approval.json'
    put(path, a)
    ident = dict(pid=7, creation_filetime_100ns=11, run_id=run.name, approval_sha256=sha(path))
    x=SimpleNamespace(path=path, a=a, config=config, run=run, identity=ident)
    pts_fixture(x)
    put(path,a);ident['approval_sha256']=sha(path)
    put(run / 'target_identity.json', ident)
    return x


def rows_for(x):
    contracts = mod('m03a.contracts')
    refs = {}
    for name in contracts.METADATA_FILES:
        p = x.run / name
        put(p, {'synthetic': name})
        refs[name] = mod('provenance').file_reference(p)
    event = dict(run_id=x.identity['run_id'], approval_sha256=x.identity['approval_sha256'],
                 event_sequence=0, phase='PRE_WARMUP', repetition_id=0, monotonic_timestamp_ns=10)
    event['source_timeline']=mod('m03a.virtual_clock').timeline_metadata(10,0,0,x.pts_report,
                                        mod('provenance').file_reference(x.a['input']['timestamps_path']))
    (x.run / 'phase_events.jsonl').write_text(json.dumps(event) + '\n', encoding='utf-8')
    rows = []
    for source in ('DRIVER_PYTHON', 'EXTERNAL_PROCESS'):
        row = contracts.sample_values(x.a, x.config, x.identity, source, 0, event, refs)
        row.update(sample_time='2026-11-17T00:00:00+00:00', observed_at_utc='2026-11-17T00:00:00+00:00',
                   observed_monotonic_ns=20, driver_monotonic_ns=20 if source == 'DRIVER_PYTHON' else None)
        if source == 'EXTERNAL_PROCESS':
            row.update(observer_timestamp_clock='WINDOWS_QPC', observer_timestamp_ticks=20,
                       observer_timestamp_frequency=1000000000, observer_monotonic_timestamp=20,
                       observer_monotonic_ns=20, process_working_set_bytes=30,
                       process_private_memory_bytes=40, process_peak_working_set_bytes=50)
        else:
            row.update(python_current_bytes=0, python_phase_peak_bytes=0,
                       python_repetition_peak_bytes=0, python_whole_run_peak_bytes=0)
        rows.append(mod('csv_evidence').memory_row(row))
    return rows


def seed(x, rows=None):
    rows = rows_for(x) if rows is None else rows
    tables = mod('csv_evidence')
    for row, name in zip(rows, ('driver_memory_samples.csv', 'observer_memory_samples.csv')):
        tables.write_csv(x.run / name, tables.MEMORY_COLUMNS, [row])
    d = dict(status='DRIVER_COMPLETE', terminal_state='DRIVER_COMPLETE', run_id=x.run.name,
             approval_sha256=x.identity['approval_sha256'], target_identity=x.identity,
             sample_count=1, error_reason=None, completion_reference='driver_completion.json')
    put(x.run / 'driver_completion.json', d)
    o = dict(status='NORMAL_TARGET_EXIT', terminal_state='NORMAL_TARGET_EXIT', run_id=x.run.name,
             approval_sha256=x.identity['approval_sha256'], target_identity=x.identity, sample_count=1,
             observer_started_at='2026-11-17T00:00:00+00:00', observer_ended_at='2026-11-17T00:00:01+00:00',
             first_sample_timestamp=rows[-1]['sample_time'], last_sample_timestamp=rows[-1]['sample_time'],
             last_successful_sample={k: str(rows[-1][k]) for k in mod('m03a.contracts').LAST_SAMPLE_FIELDS},
             error_reason=None, completion_reference='observer_completion.json',
             driver_completion_reference=mod('provenance').file_reference(x.run / 'driver_completion.json'))
    put(x.run / 'observer_completion.json', o)
    write_ready(x,rows[-1])
    return rows


def test_finalizer_public_api_rejects_memory_dictionary_bypass(approved):
    with pytest.raises((TypeError, ValueError)):
        mod('m03a.finalizer').finalize_run(approved.run, approved.a, 'a' * 64)
    assert not (approved.run / 'completion.json').exists()


@pytest.mark.parametrize('path', [None, 'missing_manifest.json'])
def test_finalizer_requires_manifest(path):
    with pytest.raises((TypeError, ValueError, OSError)):
        mod('m03a.finalizer').finalize_run(path)


def test_valid_temporary_manifest_authorizes_finalizer_and_never_overwrites(approved):
    seed(approved)
    result = mod('m03a.finalizer').finalize_run(approved.path)
    assert result['status'] == 'INCOMPLETE'
    assert result['sample_counts'] == {'DRIVER_PYTHON': 1, 'EXTERNAL_PROCESS': 1}
    assert 'ALLOCATION_SNAPSHOTS_NOT_EVALUATED_RESOURCE_POLICY_BLOCKED' in result['reasons']
    with pytest.raises(FileExistsError):
        mod('m03a.finalizer').finalize_run(approved.path)


@pytest.mark.parametrize('mutation', ['manifest', 'run', 'root', 'resources', 'input', 'source'])
def test_manifest_identity_scope_and_hashes_are_checked(approved, mutation):
    x = approved
    if mutation == 'manifest':
        x.a['owner_approval_ref'] += '_changed'
    elif mutation == 'run':
        x.a['run_id'] = 'different'
    elif mutation == 'root':
        x.a['output_directory'] = str(x.run.parent.parent)
    elif mutation == 'resources':
        x.a['resources']['output_limit_bytes'] = 1
    elif mutation == 'input':
        Path(x.a['input']['video_path']).write_bytes(b'changed')
    else:
        Path(next(iter(x.a['source_hashes']))).write_bytes(b'changed')
    put(x.path, x.a)
    with pytest.raises((ValueError, OSError)):
        mod('m03a.finalizer').finalize_run(x.path)
    assert not (x.run / 'completion.json').exists()


@pytest.mark.parametrize('field,value', [
    ('measurement_id', 'M03-C'), ('measurement_stage', 'C'), ('record_type', 'DETAIL'),
    ('run_id', 'other-run'), ('approval_sha256', 'b' * 64), ('target_pid', 99),
    ('target_creation_filetime_100ns', 99), ('input_kind', 'REAL_FOOTAGE'),
    ('evidence_kind', 'ACTUAL_MEASUREMENT'), ('recognition_mode', 'ENABLED'),
    ('sample_source', 'OTHER'), ('sample_time', ''), ('repetition_id', 99),
    ('phase', 'UNKNOWN'), ('source_references_json', '[]'), ('sample_sequence', 1),
    ('observer_timestamp_frequency', 0), ('metadata_references_json', '{}')])
def test_every_memory_row_is_identity_and_contract_validated(approved, field, value):
    rows = rows_for(approved)
    rows[-1][field] = value
    seed(approved, rows)
    with pytest.raises(ValueError):
        mod('m03a.finalizer').finalize_run(approved.path)
    assert not (approved.run / 'raw_memory_samples.csv').exists()


def test_duplicate_sample_sequence_is_rejected(approved):
    rows = seed(approved)
    p = approved.run / 'observer_memory_samples.csv'
    # Replace test fixture only, not production evidence.
    p.write_bytes(mod('csv_evidence').csv_line(mod('csv_evidence').MEMORY_COLUMNS) +
                  2 * mod('csv_evidence').csv_line([rows[-1][k] for k in mod('csv_evidence').MEMORY_COLUMNS]))
    with pytest.raises(ValueError, match='sequence'):
        mod('m03a.finalizer').finalize_run(approved.path)


@pytest.mark.parametrize('key,value', [('sample_count', 2), ('first_sample_timestamp', 'wrong'),
                                      ('last_sample_timestamp', 'wrong'), ('last_successful_sample', {})])
def test_observer_terminal_is_compared_to_actual_rows(approved, key, value):
    seed(approved)
    p = approved.run / 'observer_completion.json'
    o = json.loads(p.read_text()); o[key] = value; put(p, o)
    result = mod('m03a.finalizer').finalize_run(approved.path)
    assert 'OBSERVER_TERMINAL_SAMPLE_MISMATCH' in result['reasons']


def test_no_samples_produces_no_empty_memory_csv(approved):
    result = mod('m03a.finalizer').finalize_run(approved.path)
    assert result['status'] == 'INCOMPLETE'
    assert 'OBSERVER_SAMPLES_MISSING' in result['reasons']
    assert not (approved.run / 'raw_memory_samples.csv').exists()


def test_zero_samples_cannot_normal_exit():
    ident = dict(pid=7, creation_filetime_100ns=11, run_id='unit', approval_sha256='a' * 64)
    state = mod('m03a.observer_model').ObserverSession(ident, 'start')
    assert state.finish('TARGET_EXIT', 'end', driver=dict(status='DRIVER_COMPLETE', target_identity=ident))['status'] == 'OBSERVER_INCOMPLETE'


def test_budget_includes_prospective_manifest_before_creation(approved):
    # Existing evidence already exceeds approved total. No final manifest allowed.
    (approved.run / 'existing.bin').write_bytes(b'x' * 1000001)
    result = mod('m03a.finalizer').finalize_run(approved.path)
    assert result['status'] == 'INCOMPLETE'
    assert 'OUTPUT_LIMIT_REACHED' in result['reasons']
    assert not (approved.run / 'output_manifest.json').exists()
    assert (approved.run / 'existing.bin').stat().st_size == 1000001
    assert not (approved.run / 'completion.json').exists()  # Never add bytes past total limit.


def test_manifest_own_exact_bytes_can_be_the_only_budget_overrun(approved):
    seed(approved)
    finalize = mod('m03a.finalizer')
    _, planned = finalize._plan_finalization(approved.run, approved.a, approved.config, sha(approved.path))
    existing = sum(p.stat().st_size for p in approved.run.rglob('*') if p.is_file())
    new_without_manifest = sum(len(v) for k,v in planned.items() if k != 'output_manifest.json')
    # Adding a file adds an inventory entry too. Leave only one byte for a manifest.
    filler_size = approved.a['resources']['output_limit_bytes'] - existing - new_without_manifest - 1
    (approved.run / 'filler.bin').write_bytes(b'x' * filler_size)
    result = finalize.finalize_run(approved.path)
    assert 'OUTPUT_LIMIT_REACHED' in result['reasons']
    assert not (approved.run / 'output_manifest.json').exists()
    assert not (approved.run / 'raw_memory_samples.csv').exists()


def test_caller_supplied_hash_is_compared_to_actual_file(approved):
    with pytest.raises(ValueError, match='hash mismatch'):
        mod('m03a.finalizer').finalize_run(approved.path, expected_approval_sha256='b' * 64)


def test_phase_stream_identity_order_and_clock_are_validated(approved):
    rows_for(approved)
    p=approved.run/'phase_events.jsonl'
    e=json.loads(p.read_text()); e['event_sequence']=1
    p.write_text(json.dumps(e)+'\n')
    with pytest.raises(ValueError, match='sequence'):
        mod('m03a.contracts').read_phase_events(p, approved.identity, 1)


def pts_fixture(x):
    """Structural artifact only; this is not decoder semantic verification."""
    p = x.path.parent
    evidence = p / 'per_frame.csv'; evidence.write_text('frame_index,source_pts_ns,decoded_pts_ns,status\n0,0,0,MATCH\n1,1,1,MATCH\n2,2,2,MATCH\n')
    tool = p / 'verification_tool.txt'; tool.write_text('synthetic tool identity only')
    review = p / 'independent_review.json'
    doc=p/'synthetic_time_base_document.txt';doc.write_text('SYNTHETIC TEST ONLY: source time base 1/1000000000; not real media verification')
    meta=p/'synthetic_mapping_metadata.json'
    put(meta,dict(schema_version=1,video_sha256=x.a['input']['video_sha256'],
        timestamp_mapping_sha256=x.a['input']['timestamps_sha256'],source_time_base=dict(numerator=1,denominator=1000000000),
        documentation_reference=mod('provenance').file_reference(doc)))
    report = dict(schema_version=2, status='VERIFIED',
        video_sha256=x.a['input']['video_sha256'], timestamp_mapping_sha256=x.a['input']['timestamps_sha256'],
        roi_sha256=x.a['input']['roi_sha256'], verification_tool=str(tool), verification_tool_version='synthetic-1',
        verification_tool_sha256=sha(tool), decoder_name='SYNTHETIC_SCHEMA_TEST', decoder_version='synthetic-1',
        decoder_backend='SYNTHETIC_SCHEMA_TEST', decoder_position_semantics='CURRENT_DECODED_FRAME',
        comparison_policy='EXACT_INTEGER_NS', source_time_base=dict(numerator=1, denominator=1000000000),
        verified_frame_start=0, verified_frame_end=3, total_frames_in_scope=3,
        matched_frames=3, mismatched_frames=0, missing_frames=0,
        per_frame_mapping_evidence_reference=mod('provenance').file_reference(evidence), failure_frame_references=[],
        verification_timestamp='2026-11-17T00:00:00+00:00',
        timestamp_mapping_metadata_reference=mod('provenance').file_reference(meta),
        independent_review_status='APPROVED', independent_review_reference=None)
    core = mod('m03a.pts_evidence').report_core_hash(report)
    put(review, dict(status='APPROVED', verification_core_sha256=core, reviewer_reference='synthetic independent test review',
                     reviewed_at='2026-11-17T00:01:00+00:00'))
    report['independent_review_reference'] = mod('provenance').file_reference(review)
    report['verification_report_sha256'] = mod('m03a.pts_evidence').report_content_hash(report)
    out = p / 'synthetic_pts_report.json'; put(out, report)
    x.a['input']['pts_mapping'] = dict(status='VERIFIED', verification_path=str(out), verification_sha256=sha(out))
    x.pts_report=report
    return out, report


@pytest.mark.parametrize('change', ['empty', 'fake', 'review', 'range', 'counts', 'hash', 'evidence'])
def test_invalid_pts_evidence_never_unlocks(approved, change):
    p, r = pts_fixture(approved)
    if change == 'empty': r = {}
    elif change == 'fake': r['decoder_backend'] = 'UNIT_FAKE_NOT_EXECUTED'
    elif change == 'review': r['independent_review_status'] = 'UNREVIEWED'
    elif change == 'range': r['verified_frame_end'] = 4
    elif change == 'counts': r['missing_frames'] = 1
    elif change == 'hash': r['video_sha256'] = '0' * 64
    else: Path(r['per_frame_mapping_evidence_reference']['path']).write_text('empty evidence')
    put(p, r); approved.a['input']['pts_mapping']['verification_sha256'] = sha(p)
    with pytest.raises(ValueError, match='PTS_MAPPING_UNVERIFIED'):
        mod('m03a.config').require_verified_pts(approved.a)


def test_pts_structural_contract_and_separate_review(approved):
    pts_fixture(approved)
    r = mod('m03a.config').require_verified_pts(approved.a)
    assert r['matched_frames'] == 3  # structure only, not semantic truth


def write_ready(x,row):
    r = dict(run_id=x.run.name, approval_sha256=x.identity['approval_sha256'], target_pid=7,
             target_creation_filetime_100ns=11, observer_version='a1a-process-observer-v3',
             observer_sha256=sha(Path('tools/a1a_stage_a/m03a/process_observer.ps1')),
             sample_configuration_hash=mod('m03a.handshake').sampling_hash(x.a),
             first_sample_timestamp=row['sample_time'], first_sample_sequence=0,
             first_sample={k:'' if v is None else str(v) for k,v in row.items()})
    put(x.run / 'observer_ready.json', r)
    return r


def ready_fixture(x):
    row=rows_for(x)[1]
    tables=mod('csv_evidence')
    tables.write_csv(x.run/'observer_memory_samples.csv',tables.MEMORY_COLUMNS,[row])
    return write_ready(x,row)


@pytest.mark.parametrize('field,value', [('run_id', 'wrong'), ('approval_sha256', 'b' * 64),
                                       ('target_pid', 8), ('target_creation_filetime_100ns', 12),
                                       ('sample_configuration_hash', 'b' * 64), ('first_sample_sequence', 1)])
def test_ready_identity_and_first_sample_checked(approved, field, value):
    ready = ready_fixture(approved); ready[field] = value; put(approved.run / 'observer_ready.json', ready)
    with pytest.raises(ValueError):
        mod('m03a.handshake').validate_ready(approved.run, approved.a, approved.config, approved.identity)


def test_ready_requires_actual_first_sample(approved):
    ready_fixture(approved)
    assert mod('m03a.handshake').validate_ready(approved.run, approved.a, approved.config, approved.identity)
    (approved.run / 'observer_memory_samples.csv').write_bytes(b'')
    with pytest.raises(ValueError):
        mod('m03a.handshake').validate_ready(approved.run, approved.a, approved.config, approved.identity)


def test_ready_first_sample_above_owner_memory_limit_cannot_start_driver(approved):
    ready_fixture(approved)
    approved.a['resources']['private_memory_limit_bytes']=39
    with pytest.raises(ValueError, match='READY'):
        mod('m03a.handshake').validate_ready(approved.run, approved.a, approved.config, approved.identity)


def test_missing_ready_uses_explicit_timeout_fake_clock_no_waiting(approved):
    now = iter((0, 0, 10000000000))
    with pytest.raises(ValueError, match='READY'):
        mod('m03a.handshake').wait_for_ready(approved.run, approved.a, approved.config, approved.identity,
                                           now=lambda: next(now), pause=lambda _: None)


@pytest.mark.parametrize('invalid_ready', [False, True])
def test_actual_driver_stops_before_vision_import_or_decoder_without_ready(approved, monkeypatch, invalid_ready):
    """Fake OS identity/approval only, no process launched or memory queried."""
    import builtins
    import ctypes
    import os
    from ctypes import wintypes
    x=approved
    # Runtime creates its own temporary authorized preparation directory.
    x.a['output_directory']=str(x.run.parent/'driver-preparation')
    x.a['run_id']='driver-preparation'
    put(Path(x.a['input']['roi_path']),{})
    x.a['input']['roi_sha256']=sha(Path(x.a['input']['roi_path']))
    put(x.path,x.a)
    c=mod('m03a.config')
    monkeypatch.setattr(c,'authorize',lambda *a,**kw:(x.a,x.config))
    monkeypatch.setattr(c,'require_verified_pts',lambda a:x.pts_report)
    monkeypatch.setattr(os,'getpid',lambda:7)
    class Function:
        def __init__(self,fn): self.fn=fn
        def __call__(self,*a): return self.fn(*a)
    def times(handle,created,*rest):
        created._obj.dwLowDateTime=11
        return True
    def forbidden(*a): raise AssertionError('real memory sampling attempted')
    kernel=SimpleNamespace(GetCurrentProcess=Function(lambda:1),GetProcessTimes=Function(times))
    psapi=SimpleNamespace(GetProcessMemoryInfo=Function(forbidden))
    monkeypatch.setattr(ctypes,'WinDLL',lambda name,**kw:kernel if name=='kernel32' else psapi)
    original=builtins.__import__
    def guarded(name,*a,**kw):
        if name.startswith(('cv2','numpy','cr_elixir_tracker.vision')):
            raise AssertionError('Vision/decoder imported before Ready')
        return original(name,*a,**kw)
    monkeypatch.setattr(builtins,'__import__',guarded)
    def fake_wait(run,a,config,identity,**kw):
        if invalid_ready:
            put(run/'observer_ready.json',dict(run_id='wrong'))
            return mod('m03a.handshake').validate_ready(run,a,config,identity)
        raise ValueError('OBSERVER_READY_TIMEOUT')
    monkeypatch.setattr(mod('m03a.handshake'),'wait_for_ready',fake_wait)
    with pytest.raises(ValueError, match='READY'):
        mod('m03a.runtime').execute_approved(x.a,x.config,x.path)
    p=Path(x.a['output_directory'])
    assert json.loads((p/'driver_completion.json').read_text())['status']=='DRIVER_INCOMPLETE'
    assert not (p/'driver_memory_samples.csv').exists()


def test_observer_ready_is_published_atomically_after_sample_flush():
    text=Path('tools/a1a_stage_a/m03a/process_observer.ps1').read_text(encoding='utf-8')
    assert '[IO.File]::Move($readyStagingPath,$readyPath)' in text
    assert text.index('$file.Flush()') < text.index('[IO.File]::Move($readyStagingPath,$readyPath)')


def test_runtime_handshake_precedes_import_and_decode_and_no_probe():
    text = Path(mod('m03a.runtime').__file__).read_text()
    assert 'compatibility = _pipeline' not in text
    assert text.index('wait_for_ready(') < text.index('import cv2')
    assert text.index('wait_for_ready(') < text.index('from cr_elixir_tracker.vision.models import FramePacket')
    assert 'timestamp, frame_index, image' not in text
    assert 'virtual_capture_monotonic_ns, frame_index, image' in text


def test_generator_inputs_materialized_once_and_missing_stays_missing(tmp_path):
    m = mod('m01_m02')
    visited = []
    def items():
        for item in [('track', 'DETAIL'), ('proposal', 'SUMMARY')]:
            visited.append(item); yield item
    result = m.analyze_frames(iter([dict(frame_id='a', items=items(), components=None),
                                   dict(frame_id='b', items=None, components=None)]),
                              tmp_path / 'counts.csv', input_kind='STRUCTURED', run_id='explicit-unit', schema_version=1)
    assert len(visited) == 2
    assert result['observed_cross_tab']['track']['DETAIL'] == 1
    assert result['cross_tab']['track']['DETAIL'] is None


@pytest.mark.parametrize('bad', [0, False, [], ''])
def test_m01_invalid_component_record_is_not_silently_missing(tmp_path, bad):
    with pytest.raises((TypeError, ValueError)):
        mod('m01_m02').analyze_frames([dict(frame_id='bad',items=[],components=bad)],
                                    tmp_path/'counts.csv',input_kind='STRUCTURED', run_id='explicit-unit', schema_version=1)
    assert not (tmp_path/'counts.csv').exists()


@pytest.mark.parametrize('records', [
    [dict(record_sequence=1, record_type='DETAIL'), dict(record_sequence=1, record_type='SUMMARY')],
    [dict(record_sequence=0, record_type='NOT_A_TYPE')]])
def test_m02_duplicate_and_type_fail_before_output(tmp_path, records):
    rows = [r | dict(evidence_kind='MODEL_ONLY', input_kind='STRUCTURED') for r in records]
    with pytest.raises(ValueError):
        mod('m01_m02').analyze_sizes(iter(rows), tmp_path / 'sizes.csv', run_id='explicit-unit', schema_version=1)
    assert not (tmp_path / 'sizes.csv').exists()


def test_memory_accounting_and_fixture_provenance_contract():
    from test_corrective import new_approval
    metadata = mod('m03a.metadata'); a = new_approval()
    env = metadata.environment_metadata({}, a)
    for field in ('accounting_method','accounting_method_version','dedup_scope','shared_allocation_policy',
                  'ownership_scope','native_coverage','excluded_allocations','serialization_copy_policy',
                  'allocator_status','gc_status','observer_overhead','uncertainty'):
        assert field in env['memory_accounting']
    fixture = metadata.fixture_metadata(a)
    for k in ('fixture_id','fixture_type','source_sha256','source_reference','source_origin','intended_use',
              'excluded_uses','classification_verification_status','verification_reference','review_status','review_reference'):
        assert k in fixture
    assert fixture['classification_verification_status'] == 'OWNER_DECLARED'
    assert fixture['review_status'] == 'UNKNOWN'
    accounting=metadata.accounting_metadata('DRIVER_PYTHON',a['gc_policy'])
    assert accounting['observer_status']=='UNKNOWN'  # Startup Ready is not continuing liveness evidence.
    assert 'RUNTIME_STATE=UNKNOWN' in accounting['gc_status']
