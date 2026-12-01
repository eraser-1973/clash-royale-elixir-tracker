"""Pass #3: only synthetic files, integer clocks and fake allocation values."""
import ast
import json
from pathlib import Path
import pytest

from test_corrective_2 import approved, mod, put, sha, seed, pts_fixture, rows_for, ready_fixture


def reseal(x):
    put(x.path,x.a)
    x.identity['approval_sha256']=sha(x.path)
    put(x.run/'target_identity.json',x.identity)


def resign_pts(x,p,r):
    """Re-sign synthetic artifacts to test semantics rather than stale hashes."""
    evidence=mod('m03a.pts_evidence');provenance=mod('provenance')
    review_path=Path(r['independent_review_reference']['path'])
    review=json.loads(review_path.read_text(encoding='utf-8'))
    review['verification_core_sha256']=evidence.report_core_hash(r)
    put(review_path,review)
    r['independent_review_reference']=provenance.file_reference(review_path)
    r['verification_report_sha256']=evidence.report_content_hash(r)
    put(p,r)
    x.a['input']['pts_mapping']['verification_sha256']=sha(p)
    x.pts_report=r


@pytest.mark.parametrize('failure',['unverified','missing','tampered','review'])
def test_finalizer_samples_require_reviewed_pts(approved,failure):
    x=approved
    p,r=pts_fixture(x)
    if failure=='unverified': x.a['input']['pts_mapping']['status']='UNVERIFIED'
    elif failure=='missing': x.a['input']['pts_mapping']['verification_path']=str(x.run/'absent.json')
    elif failure=='tampered': p.write_bytes(b'{}')
    else: Path(r['independent_review_reference']['path']).write_bytes(b'{}')
    reseal(x);seed(x)
    before=(x.run/'observer_memory_samples.csv').read_bytes()
    result=mod('m03a.finalizer').finalize_run(x.path)
    assert result['status']=='INCOMPLETE'
    assert 'PTS_MAPPING_UNVERIFIED' in result['reasons']
    assert not (x.run/'raw_memory_samples.csv').exists()
    assert (x.run/'observer_memory_samples.csv').read_bytes()==before


def test_no_samples_unverified_pts_is_explicitly_incomplete(approved):
    approved.a['input']['pts_mapping']['status']='UNVERIFIED';reseal(approved)
    result=mod('m03a.finalizer').finalize_run(approved.path)
    assert result['status']=='INCOMPLETE'
    assert not (approved.run/'raw_memory_samples.csv').exists()


def test_finalizer_damaged_per_frame_evidence_records_pts_blocker(approved):
    seed(approved)
    evidence=Path(approved.pts_report['per_frame_mapping_evidence_reference']['path'])
    evidence.write_bytes(b'damaged synthetic evidence')
    source=(approved.run/'driver_memory_samples.csv').read_bytes()
    result=mod('m03a.finalizer').finalize_run(approved.path)
    assert result['status']=='INCOMPLETE'
    assert 'PTS_MAPPING_UNVERIFIED' in result['reasons']
    assert result['sample_validation']=='NOT_EVALUATED_PTS_BLOCKED'
    assert not (approved.run/'raw_memory_samples.csv').exists()
    assert (approved.run/'driver_memory_samples.csv').read_bytes()==source
    assert evidence.read_bytes()==b'damaged synthetic evidence'


@pytest.mark.parametrize('mutation',['missing','run_id','approval_sha256','target_pid',
    'target_creation_filetime_100ns','observer_version','observer_sha256','sample_configuration_hash',
    'first_sample_sequence','first_sample_timestamp','first_sample'])
def test_finalizer_rechecks_ready_against_actual_observer_row(approved,mutation):
    seed(approved)
    p=approved.run/'observer_ready.json'
    if mutation=='missing':
        # Rename synthetic fixture only; finalizer must preserve both files.
        p.rename(approved.run/'synthetic_ready_not_published.json')
    else:
        value=json.loads(p.read_text(encoding='utf-8'))
        value[mutation]=99 if mutation in ('target_pid','target_creation_filetime_100ns','first_sample_sequence') else {} if mutation=='first_sample' else 'wrong'
        put(p,value)
    result=mod('m03a.finalizer').finalize_run(approved.path)
    assert result['status']=='INCOMPLETE'
    assert 'OBSERVER_READY_INVALID_OR_MISSING' in result['reasons']
    assert not (approved.run/'raw_memory_samples.csv').exists()


def test_ready_without_observer_csv_cannot_finalize(approved):
    seed(approved)
    (approved.run/'observer_memory_samples.csv').rename(approved.run/'synthetic_unpublished.csv')
    result=mod('m03a.finalizer').finalize_run(approved.path)
    assert 'OBSERVER_READY_INVALID_OR_MISSING' in result['reasons']
    assert not (approved.run/'raw_memory_samples.csv').exists()


def test_pts_evidence_must_equal_original_source_csv(approved):
    p,r=pts_fixture(approved)
    mapping=Path(approved.a['input']['timestamps_path'])
    mapping.write_text('frame_index,video_time_s\n0,0\n1,0.000000002\n2,0.000000003\n',encoding='utf-8')
    # Refresh input hashes deliberately: even internally matching evidence hashes
    # must not conceal semantic disagreement with the approved mapping values.
    approved.a['input']['timestamps_sha256']=sha(mapping)
    r['timestamp_mapping_sha256']=sha(mapping)
    meta_path=Path(r['timestamp_mapping_metadata_reference']['path'])
    meta=json.loads(meta_path.read_text(encoding='utf-8'));meta['timestamp_mapping_sha256']=sha(mapping);put(meta_path,meta)
    r['timestamp_mapping_metadata_reference']=mod('provenance').file_reference(meta_path)
    resign_pts(approved,p,r)
    with pytest.raises(ValueError,match='differs from approved original mapping'):
        mod('m03a.config').require_verified_pts(approved.a)


@pytest.mark.parametrize('bad',['rational','missing_metadata','duplicate_frame','missing_frame','regressing_pts','frame_index'])
def test_mapping_semantics_after_rehashing_all_synthetic_artifacts(approved,bad):
    x=approved;p,r=pts_fixture(x)
    if bad=='rational':r['source_time_base']['denominator']=1000
    elif bad=='missing_metadata':r['timestamp_mapping_metadata_reference']=None
    else:
        content={
         'duplicate_frame':'frame_index,video_time_s\n0,0\n0,0.000000001\n2,0.000000002\n',
         'missing_frame':'frame_index,video_time_s\n0,0\n2,0.000000002\n',
         'regressing_pts':'frame_index,video_time_s\n0,0\n1,0.000000002\n2,0.000000001\n',
         'frame_index':'frame_index,video_time_s\n0,0\n7,0.000000001\n2,0.000000002\n'}[bad]
        f=Path(x.a['input']['timestamps_path']);f.write_text(content,encoding='utf-8')
        x.a['input']['timestamps_sha256']=sha(f);r['timestamp_mapping_sha256']=sha(f)
        m=Path(r['timestamp_mapping_metadata_reference']['path']);v=json.loads(m.read_text(encoding='utf-8'))
        v['timestamp_mapping_sha256']=sha(f);put(m,v);r['timestamp_mapping_metadata_reference']=mod('provenance').file_reference(m)
    resign_pts(x,p,r)
    with pytest.raises(ValueError,match='PTS_MAPPING_UNVERIFIED'):
        mod('m03a.config').require_verified_pts(x.a)


def test_mapping_modified_after_approval_fails_hash(approved):
    Path(approved.a['input']['timestamps_path']).write_text('frame_index,video_time_s\n0,1\n',encoding='utf-8')
    with pytest.raises(ValueError,match='hash mismatch'):
        mod('m03a.config').require_verified_pts(approved.a)


@pytest.mark.parametrize('field',['record_sequence','sample_sequence','sample_id','sample_time',
 'observer_monotonic_ns','process_working_set_bytes','process_private_memory_bytes','target_pid'])
def test_ready_snapshot_all_applicable_fields_match_csv(approved,field):
    seed(approved);p=approved.run/'observer_ready.json';ready=json.loads(p.read_text(encoding='utf-8'))
    ready['first_sample'][field]='999';put(p,ready)
    result=mod('m03a.finalizer').finalize_run(approved.path)
    assert 'OBSERVER_READY_INVALID_OR_MISSING' in result['reasons']
    assert not (approved.run/'raw_memory_samples.csv').exists()


def test_virtual_clock_exact_formula_and_repetition_anchor():
    cls=mod('m03a.virtual_clock').SourcePtsVirtualClock
    one,two=cls(anchor_monotonic_ns=100,source_pts_origin_ns=500),cls(anchor_monotonic_ns=999,source_pts_origin_ns=500)
    with pytest.raises(ValueError):one()
    for t,want in [(500,100),(507,107),(1000000000500,1000000000100)]:
        assert one.set_frame(t)==want
        assert one()==want
        assert two.set_frame(t)-one()==899
    assert one.source_pts_origin_ns==two.source_pts_origin_ns==500


def test_virtual_clock_injected_callback_and_packet_argument_with_fakes():
    clock=mod('m03a.virtual_clock').SourcePtsVirtualClock(anchor_monotonic_ns=100,source_pts_origin_ns=1000)
    class FakePipeline:
        def __init__(self,*,monotonic_ns):self.clock=monotonic_ns
        def receive(self,packet_capture):return self.clock(),packet_capture
    pipeline=FakePipeline(monotonic_ns=clock)
    for pts in (1000,1010,900000):
        mapped=clock.set_frame(pts)
        assert pipeline.receive(mapped)==(mapped,mapped)
    # Local observations can precede a future virtual timestamp. Never compare
    # these domains to infer latency or block an otherwise valid sample.
    assert clock()>123  # A separate synthetic local observer time.


def test_first_pts_must_equal_explicit_source_origin():
    clock=mod('m03a.virtual_clock').SourcePtsVirtualClock(anchor_monotonic_ns=100,source_pts_origin_ns=500)
    with pytest.raises(ValueError):clock.set_frame(501)


@pytest.mark.parametrize('bad',[-1,True,1.2,None,'500'])
def test_virtual_clock_rejects_invalid_pts(bad):
    c=mod('m03a.virtual_clock').SourcePtsVirtualClock(anchor_monotonic_ns=10,source_pts_origin_ns=500)
    with pytest.raises((TypeError,ValueError)):c.set_frame(bad)


@pytest.mark.parametrize('bad',[500,499])
def test_virtual_clock_duplicate_or_regression_fails(bad):
    c=mod('m03a.virtual_clock').SourcePtsVirtualClock(anchor_monotonic_ns=10,source_pts_origin_ns=500)
    c.set_frame(500)
    with pytest.raises(ValueError):c.set_frame(bad)


def event(phase,rep,seq):
    return dict(run_id='s',approval_sha256='a'*64,event_sequence=seq,phase=phase,
                repetition_id=rep,monotonic_timestamp_ns=100+seq)


def test_legal_phase_state_machine_and_terminal():
    State=mod('m03a.phases').PhaseState
    state=State(2)
    phases=['PRE_WARMUP','WARMUP_COMPLETED','STABLE_SAMPLING','STABLE_SAMPLING','REPETITION_RELEASED','POST_RELEASE_RETAINED']
    for rep in range(2):
        for p in phases:state.add(event(p,rep,state.event_count))
    state.add(event('WHOLE_RUN',1,state.event_count))
    assert state.completeness_reasons()==[]
    with pytest.raises(ValueError):state.add(event('WHOLE_RUN',1,state.event_count))


@pytest.mark.parametrize('phases',[
 ['STABLE_SAMPLING'],['PRE_WARMUP','PRE_WARMUP'],['PRE_WARMUP','STABLE_SAMPLING'],
 ['PRE_WARMUP','WARMUP_COMPLETED','POST_RELEASE_RETAINED'],['PRE_WARMUP','WHOLE_RUN']])
def test_illegal_phase_transitions_fail(phases):
    state=mod('m03a.phases').PhaseState(1)
    with pytest.raises(ValueError):
        for p in phases:state.add(event(p,0,state.event_count))


def test_phase_without_stable_samples_explicitly_incomplete():
    state=mod('m03a.phases').PhaseState(1)
    for p in ('PRE_WARMUP','WARMUP_COMPLETED','REPETITION_RELEASED','POST_RELEASE_RETAINED','WHOLE_RUN'):
        state.add(event(p,0,state.event_count))
    assert 'PHASE_NO_STABLE_SAMPLING:0' in state.completeness_reasons()


@pytest.mark.parametrize('mutate',['same_time','next_rep','event_sequence','after_whole'])
def test_phase_order_and_time_boundaries(mutate):
    state=mod('m03a.phases').PhaseState(1)
    state.add(event('PRE_WARMUP',0,0))
    if mutate=='after_whole':
        for p in ('WARMUP_COMPLETED','STABLE_SAMPLING','REPETITION_RELEASED','POST_RELEASE_RETAINED','WHOLE_RUN'):
            state.add(event(p,0,state.event_count))
        bad=event('PRE_WARMUP',0,state.event_count)
    else:
        bad=event('WARMUP_COMPLETED',0,1)
        bad[{'same_time':'monotonic_timestamp_ns','next_rep':'repetition_id','event_sequence':'event_sequence'}[mutate]]=100 if mutate=='same_time' else 7
    with pytest.raises(ValueError):state.add(bad)


def test_peak_preservation_and_post_release_reset():
    book=mod('m03a.phases').PeakBook()
    saved=book.before_reset('PRE_WARMUP',0,10,70)
    assert saved['current_before_reset']==10 and saved['peak_before_reset']==70
    pre=book.boundary('PRE_WARMUP',0,12,20)
    assert pre['python_phase_peak_bytes']==20
    assert pre['before_reset'] is False
    book.boundary('WARMUP_COMPLETED',0,15,100)
    book.before_reset('WARMUP_COMPLETED',0,15,100)
    book.boundary('STABLE_SAMPLING',0,20,40)
    book.boundary('STABLE_SAMPLING',0,30,80)
    assert book.boundary('REPETITION_RELEASED',0,8,80)['python_repetition_peak_bytes']==100
    book.before_reset('POST_RELEASE_RETAINED',0,6,80)
    post=book.boundary('POST_RELEASE_RETAINED',0,6,6)
    assert post['python_phase_peak_bytes']==6
    assert post['python_whole_run_peak_bytes']==100
    assert book.boundary('WHOLE_RUN',0,7,7)['python_whole_run_peak_bytes']==100


def test_runtime_virtual_injection_and_no_config_probe():
    t=Path(mod('m03a.runtime').__file__).read_text(encoding='utf-8')
    tree=ast.parse(t)
    calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name)]
    assert not any(n.func.id=='PipelineConfig' and not n.args and not n.keywords for n in calls)
    assert 'monotonic_ns=source_pts_virtual_clock' in t
    assert 'virtual_capture_monotonic_ns, frame_index, image' in t
    assert 'source_pts_virtual_clock.set_frame(timestamp)' in t
    assert t.index('source_pts_virtual_clock.set_frame(timestamp)')<t.index('outputs = pipeline.process(packet)')
    clock_text=Path(mod('m03a.virtual_clock').__file__).read_text(encoding='utf-8')
    assert 'sleep(' not in clock_text and 'fps' not in clock_text.lower()


@pytest.mark.parametrize('source,field', [('DRIVER_PYTHON','process_working_set_bytes'),
    ('EXTERNAL_PROCESS','python_current_bytes')])
def test_source_specific_not_applicable_fields_reject_data(approved,source,field):
    row=rows_for(approved)[0 if source=='DRIVER_PYTHON' else 1]
    row[field]=0
    with pytest.raises(ValueError):mod('csv_evidence').memory_row(row)


@pytest.mark.parametrize('source,field', [('DRIVER_PYTHON','python_current_bytes'),
    ('EXTERNAL_PROCESS','process_private_memory_bytes')])
def test_required_memory_fields_cannot_be_hidden_as_missing(approved,source,field):
    row=rows_for(approved)[0 if source=='DRIVER_PYTHON' else 1]
    row[field]=None
    with pytest.raises(ValueError):mod('csv_evidence').memory_row(row)


def test_missing_reason_on_nonempty_field_fails(approved):
    row=rows_for(approved)[0]
    reasons=json.loads(row['missing_reasons_json']);reasons['python_current_bytes']='UNKNOWN'
    row['missing_reasons_json']=json.dumps(reasons)
    with pytest.raises(ValueError):mod('csv_evidence').memory_row(row)


@pytest.mark.parametrize('source_index',[0,1])
def test_finalizer_rejects_missing_or_wrong_reason_before_writes(approved,source_index):
    rows=rows_for(approved)
    row=rows[source_index];reasons=json.loads(row['missing_reasons_json'])
    reasons.pop(next(iter(reasons)))
    row['missing_reasons_json']=json.dumps(reasons)
    seed(approved,rows)
    with pytest.raises(ValueError):mod('m03a.finalizer').finalize_run(approved.path)
    assert not (approved.run/'raw_memory_samples.csv').exists()


def test_frame_context_virtual_mapping_does_not_compare_to_local_time(approved):
    x=approved;rows=rows_for(x)
    # First frame source 0 -> virtual anchor 10, although local sample is 20.
    row=rows[0]
    row.update(source_frame_index=0,source_pts_text='0',source_pts_ns=0,pipeline_capture_virtual_ns=10)
    missing=json.loads(row['missing_reasons_json'])
    for k in mod('csv_evidence').FRAME_CONTEXT:missing.pop(k,None)
    row['missing_reasons_json']=json.dumps(missing)
    rows[0]=mod('csv_evidence').memory_row(row)
    seed(x,rows)
    assert mod('m03a.finalizer').finalize_run(x.path)['sample_counts']['DRIVER_PYTHON']==1


def test_finalizer_rejects_wrong_virtual_mapping(approved):
    x=approved;rows=rows_for(x);row=rows[0]
    row.update(source_frame_index=0,source_pts_text='0',source_pts_ns=0,pipeline_capture_virtual_ns=11)
    missing=json.loads(row['missing_reasons_json'])
    for k in mod('csv_evidence').FRAME_CONTEXT:missing.pop(k,None)
    row['missing_reasons_json']=json.dumps(missing);seed(x,rows)
    with pytest.raises(ValueError,match='virtual time mapping'):
        mod('m03a.finalizer').finalize_run(x.path)


@pytest.mark.parametrize('mutation',['future_local_phase','absent_phase','wrong_repetition'])
def test_sample_cannot_reference_future_absent_or_different_phase(approved,mutation):
    rows=rows_for(approved);row=rows[0]
    if mutation=='future_local_phase':
        row['observed_monotonic_ns']=row['driver_monotonic_ns']=9
    elif mutation=='absent_phase':row['phase_event_sequence']=1
    else:row['repetition_id']=1
    seed(approved,rows)
    with pytest.raises(ValueError):mod('m03a.finalizer').finalize_run(approved.path)
    assert not (approved.run/'raw_memory_samples.csv').exists()


def test_bootstrap_pre_warmup_reused_and_new_clock_per_repetition():
    tree=ast.parse(Path(mod('m03a.runtime').__file__).read_text(encoding='utf-8'))
    pre_calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
               and n.func.id=='emit_phase' and n.args and isinstance(n.args[0],ast.Constant)
               and n.args[0].value=='PRE_WARMUP']
    assert len(pre_calls)==2  # Bootstrap plus guarded later repetitions.
    loops=[n for n in ast.walk(tree) if isinstance(n,ast.For) and isinstance(n.target,ast.Name)
           and n.target.id=='repetition']
    assert len(loops)==1
    loop=loops[0]
    assert isinstance(loop.body[0],ast.If) and isinstance(loop.body[0].test,ast.Name)
    assert loop.body[0].test.id=='repetition'
    assert any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
               and n.func.id=='SourcePtsVirtualClock' for n in ast.walk(loop))


def test_m01_identity_is_not_implicit(tmp_path):
    with pytest.raises(TypeError):
        mod('m01_m02').analyze_frames([],tmp_path/'counts.csv',input_kind='STRUCTURED')


def test_m01_m02_identity_and_independent_source_fields(tmp_path):
    m=mod('m01_m02')
    m.analyze_frames([dict(frame_id='f',items=[],components=None,source_sequence=91,source_pts_ns=123)],
                     tmp_path/'count.csv',input_kind='STRUCTURED',run_id='explicit-unit',schema_version=1)
    r=dict(record_sequence=4,record_type='LEDGER_MODEL',evidence_kind='MODEL_ONLY',input_kind='STRUCTURED',
           run_id='explicit-unit',schema_version=1,source_sequence=99,source_pts_ns=456)
    rows,_=m.analyze_sizes([r],tmp_path/'size.csv')
    assert rows[0]['record_sequence']==4 and rows[0]['source_sequence']==99
    assert rows[0]['source_pts_ns']==456 and rows[0]['run_id']=='explicit-unit'


def test_m02_missing_explicit_identity_fails(tmp_path):
    r=dict(record_sequence=0,record_type='DETAIL',evidence_kind='MODEL_ONLY',input_kind='STRUCTURED')
    with pytest.raises(ValueError):mod('m01_m02').analyze_sizes([r],tmp_path/'bad.csv')
