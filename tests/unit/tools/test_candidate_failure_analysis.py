"""Diagnostic contracts, not modifications to detector behavior."""
import pytest

from tools.vision.candidate_failure_analysis import (
    aggregate_candidates, per_second, deterministic_sample, necessary_checks,
    export_ticks, region_labels,
)


def row(cid, state, onset=1.0, end='', reason='local_novelty', box=(800,200,10,10)):
    import json
    return dict(candidate_id=cid,candidate_state=state,first_seen_video_time_s=str(onset),
                finalized_video_time_s=str(end),bounding_box=json.dumps(box),
                event_detection_confidence='1',card_recognition_confidence='0',card_id='UNKNOWN',
                evidence_duration_ms='100',emitted_wall_monotonic_ns='100',
                reason_diagnostics=json.dumps(dict(reason=reason,onset_confirmed=True,
                                                   ambiguity=False,max_sampling_gap_ns=0)))


def test_repeated_rows_are_not_new_candidates_and_capacity_is_not_terminal():
    rows=[row('a','ACCUMULATING'),row('a','ACCUMULATING'),
          row('a','FINALIZED',end=1.1,reason='presence_confirmed'),
          row('a','SUPPRESSED',end='',reason='finalized'),
          row('b','SUPPRESSED',reason='capacity'),
          row('c','CANCELLED',end=1.0,reason='released_region_change'),
          row('c','SUPPRESSED',reason='released_region_change')]
    candidates=aggregate_candidates(rows)
    assert len(candidates)==3
    assert candidates['a']['terminal_state']=='FINALIZED'
    assert candidates['b']['admission']=='CAPACITY_REJECTED'
    assert candidates['c']['admission']=='RELEASED_REGION_UNCERTAINTY'
    assert candidates['c']['terminal_state']=='CANCELLED'


def test_per_second_bins_use_onset_for_birth_and_actual_terminal_time_for_end():
    cs=aggregate_candidates([row('a','ACCUMULATING',.95),
                             row('a','FINALIZED',.95,1.1,'presence_confirmed'),
                             row('b','SUPPRESSED',1.2,reason='capacity')])
    bins=per_second(cs,2)
    assert bins[0]['new_proposals']==1 and bins[0]['finalized']==0
    assert bins[1]['new_proposals']==1 and bins[1]['finalized']==1
    assert bins[1]['capacity_rejected']==1


def test_sampling_is_deterministic_covers_strata_without_duplicate_ids():
    items=[{'candidate_id':str(i)} for i in range(20)]
    a=deterministic_sample({'early':items[:8],'late':items[8:]},quota=3)
    b=deterministic_sample({'early':items[:8],'late':items[8:]},quota=3)
    assert a==b and len(a)==6
    assert len({c['candidate_id'] for _,c in a})==6
    assert {label for label,_ in a}=={'early','late'}


def test_early_finalize_cannot_be_declared_fully_verified_without_stable_counter():
    c=aggregate_candidates([row('a','FINALIZED',1,1.1,'presence_confirmed')])['a']
    assert necessary_checks(c)['necessary_conditions_pass']
    assert necessary_checks(c)['unlogged_stability_branch_required']
    bad=aggregate_candidates([row('b','FINALIZED',1,1.4,'presence_confirmed')])['b']
    assert not necessary_checks(bad)['necessary_conditions_pass']


def test_clip_grid_is_relative_to_original_time_not_recording_frame_index():
    assert export_ticks(135,135.1,30)==pytest.approx([135,135+1/30,135+2/30])


def test_geometry_labels_do_not_claim_unit_ownership():
    labels=region_labels((790,220,10,10))
    assert 'tower' in labels and 'upper_geometric_half' in labels
    assert not any('opponent_unit' in s for s in labels)


def test_exact_onset_frame_is_not_previous_frame_due_to_float_serialization():
    from tools.vision import candidate_failure_analysis as analysis
    assert analysis.evidence_frame_index([31.0663666667,31.099700000000002,31.1330333],
                                         31.0997,exact=True)==1


def test_subnanosecond_serialization_does_not_create_negative_lifetime():
    from tools.vision import candidate_failure_analysis as analysis
    assert analysis.duration_ms(1.000000001,1.0000000006666667)==0


def test_reproposal_is_logical_identity_churn_not_claimed_physical_duplicate():
    from tools.vision import candidate_failure_analysis as analysis
    cs=aggregate_candidates([row('a','SUPPRESSED',1,reason='capacity'),
        row('b','SUPPRESSED',1.033333,reason='capacity'),
        row('c','ACCUMULATING',2),row('c','CANCELLED',2,2.1,'evidence_lost'),
        row('d','ACCUMULATING',2.15)])
    pairs=analysis.reproposals(cs)
    assert [p['kind'] for p in pairs]==['CAPACITY_REPROPOSAL','NEW_ID_AFTER_CANCEL']
    assert all(p['physical_duplicate_status']=='UNVERIFIED' for p in pairs)


@pytest.mark.parametrize('kind',['annotation','review'])
def test_refresh_cannot_overwrite_filled_annotation_or_review(tmp_path,kind):
    from tools.vision.candidate_failure_analysis import analyze
    out=tmp_path/'failure-analysis'
    out.mkdir()
    if kind=='annotation':
        target=out/'gt_annotation_package'/'annotations_blank.csv'
        target.parent.mkdir()
        content='session_id,event_id,video_time_s,card_id,ambiguous,notes\ns,e,136,UNKNOWN,true,reviewed\n'
    else:
        target=out/'finalized_sample_review.csv'
        content='case_id,review_status,reviewer_notes\n01,UNCERTAIN,human note\n'
    target.write_text(content,encoding='utf-8')
    with pytest.raises(ValueError,match='preserve'):
        analyze(tmp_path,out,refresh=True)
    assert target.read_text(encoding='utf-8')==content
