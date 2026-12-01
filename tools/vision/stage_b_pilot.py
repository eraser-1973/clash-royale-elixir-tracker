"""Locked-GT Pilot Diagnostic, offline only. No detector/decision/core mutation."""
from __future__ import annotations
from collections import Counter
import csv
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path
import statistics

START, END, TOL = 135000000, 185000000, 300000  # Protocol v2, microseconds.
ROOT = Path(r'C:\Users\yurui\Videos\Captures\royale-pilot-20261016')
GT = ROOT/'failure-analysis'/'gt_annotation_workflow'


def us(value):
    return int((Decimal(str(value))*1000000).to_integral_value(rounding=ROUND_HALF_UP))


def match(gt, predictions):
    """Exact max cardinality -> min L1 -> lexicographic pair-list objective."""
    gt = sorted(gt)
    states = {0: (0, ())}
    for pid, pt in sorted(predictions):
        edges = [(i, gid, abs(pt-t)) for i, (gid, t) in enumerate(gt) if abs(pt-t) <= TOL]
        if not edges:
            continue
        updated = dict(states)
        for mask, (cost, pairs) in states.items():
            for i, gid, delta in edges:
                if mask & (1 << i):
                    continue
                new_mask = mask | (1 << i)
                value = (cost+delta, tuple(sorted(pairs+((gid, pid),))))
                if new_mask not in updated or value < updated[new_mask]:
                    updated[new_mask] = value
        states = updated
    _, best = min(states.items(), key=lambda item: (-item[0].bit_count(), item[1]))
    return dict(best[1])


def aggregate(rows):
    candidates = {}
    for row in rows:
        cid = row['candidate_id']
        reason = json.loads(row['reason_diagnostics'])['reason']
        if cid not in candidates:
            admission = ('CAPACITY_REJECTED' if reason == 'capacity' else
                         'TRACKED' if row['candidate_state'] == 'ACCUMULATING' else 'DIRECT_UNCERTAINTY')
            candidates[cid] = dict(candidate_id=cid, onset_us=us(row['first_seen_video_time_s']),
                                   onset_s=row['first_seen_video_time_s'], admission=admission,
                                   initial_box=json.loads(row['bounding_box']), terminal=None,
                                   terminal_row=None, notification_count=0)
        c = candidates[cid]
        assert c['onset_us'] == us(row['first_seen_video_time_s'])
        c['notification_count'] += 1
        if row['candidate_state'] in ('FINALIZED', 'CANCELLED'):
            assert c['terminal'] is None, 'Repeated terminal record is not a new event'
            c['terminal'] = row['candidate_state']
            c['terminal_row'] = row
    return candidates


def prediction_class(t, temporal_excess):
    if t <= START+TOL or t >= END-TOL:
        return 'BOUNDARY_UNRESOLVED'
    return 'TEMPORAL_EXCESS_PER_PROTOCOL' if temporal_excess else 'UNMATCHED_FP'


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f, strict=True))


def write_csv(path, rows, fields):
    with Path(path).open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    with Path(path).open('x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)


def run():
    out = ROOT/'stage-b-pilot'
    if out.exists():
        raise FileExistsError('Never overwrite an evaluation run: '+str(out))
    manifest = json.loads((GT/'lock_manifest_v1.json').read_text(encoding='utf-8'))
    checks = [dict(path=e['path'], expected=e['sha256'], actual=digest(e['path'])) for e in manifest['files']]
    assert all(c['actual'] == c['expected'] for c in checks), 'Locked input changed; STOP'
    assert digest(GT/'ground_truth_locked_v1.csv') == manifest['locked_gt_sha256']
    frames = read_csv(ROOT/'frame_manifest.csv')
    source = read_csv(GT/'source_timestamps.csv')
    assert [(r['frame_index'],r['video_time_s']) for r in frames] == [(r['frame_index'],r['video_time_s']) for r in source]
    by_time = {us(r['video_time_s']): r for r in source}
    gt = read_csv(GT/'ground_truth_locked_v1.csv')
    catalog = read_csv(GT/'canonical_cards.csv')
    assert len(gt) == 9 and all(r['card_id'] in {c['card_id'] for c in catalog} for r in gt)
    assert all(r['team']=='OPPONENT' and r['ambiguous']=='false' and r['elixir_commit_pts_s']=='' for r in gt)
    gt_times = [(g['event_id'], us(g['deployment_cue_pts_s'])) for g in gt]
    # User restricts analysis to [135,185). No GT is within 300ms of either boundary,
    # so protocol context predictions outside this range cannot match any of these GT.
    assert all(START+TOL < t < END-TOL for _, t in gt_times)
    predictions = read_csv(ROOT/'candidate_events.csv')
    selected = [r for r in predictions if START <= us(r['first_seen_video_time_s']) < END]
    assert all(r['run']=='full' for r in selected)
    candidates = aggregate(selected)
    for c in candidates.values():
        assert c['onset_us'] in by_time, 'Prediction onset is not a source PTS'
        c['onset_frame'] = int(by_time[c['onset_us']]['frame_index'])
        if c['terminal_row']:
            assert us(c['terminal_row']['finalized_video_time_s']) in by_time
            c['terminal_frame'] = int(by_time[us(c['terminal_row']['finalized_video_time_s'])]['frame_index'])
    finals = [c for c in candidates.values() if c['terminal']=='FINALIZED']
    cancelled = [c for c in candidates.values() if c['terminal']=='CANCELLED']
    capacity = [c for c in candidates.values() if c['admission']=='CAPACITY_REJECTED']
    tracked = [c for c in candidates.values() if c['admission']=='TRACKED']
    layers = dict(RAW_ALL=list(candidates.values()), RAW_ADMITTED=tracked, FINALIZED=finals,
                  CANCELLED=cancelled, UNKNOWN_FINALIZED=[c for c in finals if c['terminal_row']['card_id']=='UNKNOWN'],
                  CAPACITY_REJECTED=capacity)
    mappings = {name: match(gt_times, [(c['candidate_id'], c['onset_us']) for c in group]) for name,group in layers.items()}
    matched = mappings['FINALIZED']
    inverse = {pid: gid for gid,pid in matched.items()}
    gt_by_id = {g['event_id']:g for g in gt}
    edges = []
    for name, group in layers.items():
        for gid,t in gt_times:
            for c in group:
                if abs(c['onset_us']-t) <= TOL:
                    edges.append(dict(layer=name, event_id=gid, candidate_id=c['candidate_id'],
                                      delta_us=c['onset_us']-t, selected=mappings[name].get(gid)==c['candidate_id']))
    classifications = {}
    duplicates, unmatched_predictions = [], []
    for c in finals:
        pid, t = c['candidate_id'], c['onset_us']
        if pid in inverse:
            classifications[pid] = 'TEMPORALLY_MATCHED'
            continue
        near = sorted([(abs(t-v),gid) for gid,v in gt_times if gid in matched and abs(t-v)<=TOL])
        kind = prediction_class(t, bool(near))
        classifications[pid] = kind
        row = dict(candidate_id=pid, onset_pts_s=c['onset_s'], onset_frame=c['onset_frame'],
                   classification=kind, associated_gt=near[0][1] if near else '',
                   bounding_box=json.dumps(c['initial_box']), physical_duplicate='UNVERIFIED',
                   reason='Protocol temporal excess is not proof of same unit/object')
        unmatched_predictions.append(row)
        if kind == 'TEMPORAL_EXCESS_PER_PROTOCOL':
            duplicates.append(row)
    rows, times, recognition = [], [], []
    for g in gt:
        gid = g['event_id']
        pid = matched.get(gid, '')
        c = candidates.get(pid)
        row = dict(event_id=gid, card_id=g['card_id'], deployment_cue_pts_s=g['deployment_cue_pts_s'],
                   first_unit_visible_pts_s=g['first_unit_visible_pts_s'], matched_finalized_id=pid,
                   prediction_onset_pts_s=c['onset_s'] if c else '',
                   prediction_frame=c['onset_frame'] if c else '',
                   cue_delta_ms=(c['onset_us']-us(g['deployment_cue_pts_s']))/1000 if c else '',
                   spatial_semantic_confirmation='UNCERTAIN_NOT_ESTABLISHED_BY_TIME_MATCH')
        for layer in layers:
            row[layer+'_near_count'] = sum(e['event_id']==gid and e['layer']==layer for e in edges)
            row[layer+'_assigned_id'] = mappings[layer].get(gid, '')
        rows.append(row)
        timing = dict(event_id=gid, candidate_id=pid, cue_pts_s=g['deployment_cue_pts_s'],
                      first_unit_visible_pts_s=g['first_unit_visible_pts_s'],
                      onset_minus_cue_ms=row['cue_delta_ms'],
                      onset_minus_visible_ms=(c['onset_us']-us(g['first_unit_visible_pts_s']))/1000 if c else '',
                      finalized_minus_cue_ms=(us(c['terminal_row']['finalized_video_time_s'])-us(g['deployment_cue_pts_s']))/1000 if c else '',
                      first_visible_recognition_timing='NOT_EVALUATED_NO_REAL_RECOGNITION',
                      elixir_commit_timing='NOT_EVALUATED_NO_INDEPENDENT_GT',
                      interpretation='Onset-vs-visible is descriptive; NOT recognition latency')
        times.append(timing)
        recognition.append(dict(event_id=gid, gt_card_id=g['card_id'], candidate_id=pid,
                                prediction_card_id=c['terminal_row']['card_id'] if c else '',
                                status='RECOGNITION_NOT_EVALUATED',
                                reason='Pilot UnavailableRealRecognizer: DISABLED_NO_REAL_TEMPLATES; no real classifier output'))
    scored = [c for c in finals if classifications[c['candidate_id']]!='BOUNDARY_UNRESOLVED']
    def metric(n,d,method):
        return dict(numerator=n,denominator=d,value=n/d if d else None,method=method)
    def unavailable(reason):
        return dict(numerator=None, denominator=None, value=None, status='NOT_EVALUATED',reason=reason)
    abs_cue = [abs(float(r['onset_minus_cue_ms'])) for r in times if r['candidate_id']]
    metrics = dict(title='Locked-GT Pilot Diagnostic; unverified-ownership candidates vs opponent deployment GT',
                   prediction_exposure='NOT_DECLARED; independent blind evaluation NOT established',
                   data_scope='135 <= prediction onset source PTS < 185; not held-out',
                   protocol_version='v2', time_tolerance_us=TOL, gt_count=9,
                   layer_counts={k:len(v) for k,v in layers.items()},
                   diagnostic_temporal_coverage={k:dict(covered_gt=len(mappings[k]),gt=9,formal_metric=False if k!='FINALIZED' else True) for k in layers},
                   finalized_temporal_event_recall=metric(len(matched),9,'Protocol one-to-one temporal match, not semantic identity proof'),
                   finalized_raw_diagnostic_precision=metric(len(matched),len(scored),'Matched scored FINALIZED / scored FINALIZED; ownership UNVERIFIED; not auto-effective precision'),
                   protocol_temporal_excess_rate=metric(len(duplicates),len(scored),'Time-window excess per frozen protocol; NOT confirmed physical duplicate rate'),
                   physical_duplicate_rate=unavailable('Temporal/spatial proximity alone cannot prove same physical deployment'),
                   boundary_unresolved=len(finals)-len(scored),
                   auto_effective_precision=unavailable('No historical Decision auto-accept layer in Pilot'),
                   card_recognition_accuracy=unavailable('No real template recognition was executed; UNKNOWN is disabled-recognizer output, not classifier score 0'),
                   first_visible_recognition_accuracy=unavailable('No real recognition outputs/timestamps'),
                   first_visible_timing_error=unavailable('No independent predicted first-identifiable timestamp; onset-vs-visible is descriptive only'),
                   elixir_commit_timing_accuracy=unavailable('No independent actual elixir deduction GT'),
                   deployment_cue_timing=dict(matched_pairs=len(abs_cue),mean_absolute_ms=statistics.mean(abs_cue) if abs_cue else None,
                                              p95_absolute_ms=sorted(abs_cue)[max(0,__import__('math').ceil(.95*len(abs_cue))-1)] if abs_cue else None,
                                              method='Signed onset-cue and absolute errors on temporal matched pairs; nearest-rank P95'),
                   grouped_cancel_reasons=dict(Counter(json.loads(c['terminal_row']['reason_diagnostics'])['reason'] for c in cancelled)),
                   unknown_finalized_count=len(layers['UNKNOWN_FINALIZED']))
    window_frames = [f for f in frames if START <= us(f['video_time_s']) < END]
    metrics['capacity_diagnostics'] = dict(window_frames=len(window_frames),
                                         frames_at_track_cap_16=sum(int(f['active_tracks'])==16 for f in window_frames),
                                         capacity_rejections=len(capacity),
                                         interpretation='Temporal co-occurrence only; which deployment was suppressed is not causally identifiable without ablation/semantic association')
    geometric = []
    by_box = {}
    for c in sorted(candidates.values(), key=lambda c:(c['onset_us'],c['candidate_id'])):
        box = tuple(c['initial_box'])
        previous = by_box.get(box)
        if previous and c['onset_us']-previous['onset_us'] <= 1000000:
            geometric.append(dict(previous_id=previous['candidate_id'], previous_terminal=previous['terminal'],
                                  next_id=c['candidate_id'], next_admission=c['admission'],
                                  same_box=json.dumps(box), onset_gap_ms=(c['onset_us']-previous['onset_us'])/1000,
                                  interpretation='GEOMETRIC_ID_RECURRENCE_ONLY; same unit/deployment NOT proven'))
        by_box[box]=c
    # This is a supplemental 1-second geometric search, NOT a matching/duplicate metric threshold.
    input_files = [ROOT/'candidate_events.csv', ROOT/'frame_manifest.csv', ROOT/'full_results.json',ROOT/'roi_config.json',
                   Path(__file__),Path('tools/vision/real_footage_pilot.py')]
    integrity = dict(status='PASS',locked_file_checks=checks,locked_gt_sha256=manifest['locked_gt_sha256'],
                     lock_manifest_sha256=digest(GT/'lock_manifest_v1.json'),
                     identical_source_and_frame_manifest_entries=len(source),
                     prediction_onsets_mapped_to_original_source_frames=len(candidates),
                     prediction_schema=list(predictions[0]), run_ids=sorted({r['run'] for r in selected}),
                     states=dict(Counter(r['candidate_state'] for r in selected)),
                     timestamp_basis='Sequential source CAP_PROP_POS_MSEC, NOT frame/fps, wall-clock or raw_backend_pts',
                     scope_note='Protocol outer context cannot match any of 9 interior GT; user limits analysis to [135,185)',
                     inputs={str(p.resolve()):digest(p) for p in input_files})
    out.mkdir()
    write_json(out/'data_integrity_report.json',integrity)
    write_json(out/'stage_b_metrics.json',metrics)
    write_csv(out/'gt_prediction_matches.csv',rows,list(rows[0]))
    write_csv(out/'unmatched_ground_truth.csv',[g for g in gt if g['event_id'] not in matched],list(gt[0]))
    fields=['candidate_id','onset_pts_s','onset_frame','classification','associated_gt','bounding_box','physical_duplicate','reason']
    write_csv(out/'unmatched_predictions.csv',unmatched_predictions,fields)
    write_csv(out/'duplicate_detection_analysis.csv',duplicates,fields)
    write_csv(out/'card_recognition_analysis.csv',recognition,list(recognition[0]))
    write_csv(out/'timing_error_analysis.csv',times,list(times[0]))
    write_csv(out/'eligible_match_edges.csv',edges,['layer','event_id','candidate_id','delta_us','selected'])
    write_csv(out/'geometric_id_recurrence.csv',geometric,['previous_id','previous_terminal','next_id','next_admission','same_box','onset_gap_ms','interpretation'])
    outcome_rows = [dict(candidate_id=c['candidate_id'],onset_pts_s=c['onset_s'],onset_frame=c['onset_frame'],
                         admission=c['admission'],terminal=c['terminal'],first_box=json.dumps(c['initial_box']),
                         classification=classifications.get(c['candidate_id'],'DIAGNOSTIC_ONLY_NOT_FINALIZED')) for c in candidates.values()]
    write_csv(out/'all_candidate_outcomes.csv',outcome_rows,list(outcome_rows[0]))
    # Reproducible review sample selected without using guessed semantic labels.
    sample = sorted(unmatched_predictions,key=lambda r: hashlib.sha256(('stage-b-v1/'+r['candidate_id']).encode()).hexdigest())[:16]
    review = [dict(**r,visual_verdict='UNCERTAIN',visual_notes='Pending original-video review; unmatched means no GT time match, not automatic root-cause label') for r in sample]
    write_csv(out/'false_positive_sample_review.csv',review,fields+['visual_verdict','visual_notes'])
    # Evidence extraction uses ORIGINAL sequential decode and exact source frames, no rerun of Vision.
    export_evidence(out, gt, candidates, matched, review, by_time)
    assert all(digest(c['path'])==c['expected'] for c in checks)
    assert all(digest(path)==value for path,value in integrity['inputs'].items())
    print(json.dumps(metrics,ensure_ascii=False,indent=2))


def export_evidence(out, gt, candidates, matched, reviews, by_time):
    import cv2
    import numpy as np
    requested = {}
    def request(key,index,box=None):
        requested[key] = (int(index),box)
    for g in gt:
        gid = g['event_id']
        cue = int(g['original_frame_index'])
        request(gid+'_before',cue-1)
        request(gid+'_cue',cue)
        if gid in matched:
            c = candidates[matched[gid]]
            request(gid+'_prediction',c['onset_frame'],c['initial_box'])
            request(gid+'_finalized',c['terminal_frame'],json.loads(c['terminal_row']['bounding_box']))
    for j,r in enumerate(reviews):
        c = candidates[r['candidate_id']]
        request(f'fp{j:02d}_before',c['onset_frame']-1)
        request(f'fp{j:02d}_onset',c['onset_frame'],c['initial_box'])
        request(f'fp{j:02d}_final',c['terminal_frame'],json.loads(c['terminal_row']['bounding_box']))
    indices = {v[0] for v in requested.values()}
    captured = {}
    video = ROOT.parent/'部落冲突：皇室战争 2026-10-16 21-04-10.mp4'
    cap = cv2.VideoCapture(str(video))
    for index in range(max(indices)+1):
        ok, frame = cap.read()
        if not ok:
            raise RuntimeError('Original video decode failed')
        if index in indices:
            captured[index] = (frame,cap.get(cv2.CAP_PROP_POS_MSEC)/1000)
    cap.release()
    directory = out/'evidence'
    directory.mkdir()
    for key,(idx,box) in requested.items():
        frame,pts = captured[idx]
        assert by_time[us(pts)]['frame_index'] == str(idx)
        image = frame.copy()
        if box:
            x,y,w,h = box
            cv2.rectangle(image,(x,y),(x+w,y+h),(0,0,255),3)
        image = image[:,623:1298]
        image = cv2.resize(image,(450,800))
        canvas = np.zeros((850,450,3),np.uint8)
        canvas[:800] = image
        cv2.putText(canvas,key,(5,820),cv2.FONT_HERSHEY_SIMPLEX,.45,(255,255,255),1)
        cv2.putText(canvas,f'frame={idx} sourcePTS={pts:.6f}',(5,842),cv2.FONT_HERSHEY_SIMPLEX,.4,(255,255,255),1)
        cv2.imencode('.png',canvas)[1].tofile(str(directory/(key+'.png')))
    for g in gt:
        gid = g['event_id']
        keys = [gid+s for s in ('_before','_cue','_prediction','_finalized') if gid+s in requested]
        images = [cv2.imdecode(np.fromfile(str(directory/(k+'.png')),np.uint8),cv2.IMREAD_COLOR) for k in keys]
        cv2.imencode('.png',np.hstack(images))[1].tofile(str(directory/(gid+'_contact.png')))
    for j in range(len(reviews)):
        images = [cv2.imdecode(np.fromfile(str(directory/f'fp{j:02d}_{s}.png'),np.uint8),cv2.IMREAD_COLOR) for s in ('before','onset','final')]
        cv2.imencode('.png',np.hstack(images))[1].tofile(str(directory/f'fp{j:02d}_contact.png'))


if __name__ == '__main__':
    run()
