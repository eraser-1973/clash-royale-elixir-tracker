"""Read-only Pilot-log diagnosis and evidence export; never runs the detector.

Counts, geometric review regions and resampled review media are not deployment
Ground Truth. No thresholds, Core classes or original Pilot files are changed.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict
import csv
from hashlib import sha256
import json
import math
from pathlib import Path

import cv2
import numpy as np

from cr_elixir_tracker.vision.candidates import CandidateConfig
from tools.vision.real_footage_pilot import read_frames, write_image


def aggregate_candidates(rows):
    result={}
    for row in rows:
        cid=row['candidate_id']
        if cid not in result:
            reason=json.loads(row['reason_diagnostics'])['reason']
            admission=('CAPACITY_REJECTED' if reason=='capacity' else
                       'RELEASED_REGION_UNCERTAINTY' if reason=='released_region_change'
                       else 'TRACKED_CANDIDATE')
            result[cid]={'candidate_id':cid,'onset':float(row['first_seen_video_time_s']),
                         'admission':admission,'first_box':json.loads(row['bounding_box']),
                         'terminal_state':None,'terminal_time':None,'terminal_row':None,'rows':[]}
        c=result[cid]
        c['rows'].append(row)
        if row['candidate_state'] in ('FINALIZED','CANCELLED'):
            if c['terminal_state'] is not None:
                raise ValueError('more than one terminal notification for candidate')
            c.update(terminal_state=row['candidate_state'],
                     terminal_time=float(row['finalized_video_time_s']),terminal_row=row)
    return result


def per_second(candidates,duration):
    bins=[dict(second=i,new_proposals=0,new_tracked=0,new_uncertainty=0,
               capacity_rejected=0,finalized=0,cancelled=0) for i in range(math.ceil(duration))]
    for c in candidates.values():
        b=bins[int(c['onset'])]
        b['new_proposals']+=1
        key={'TRACKED_CANDIDATE':'new_tracked','RELEASED_REGION_UNCERTAINTY':'new_uncertainty',
             'CAPACITY_REJECTED':'capacity_rejected'}[c['admission']]
        b[key]+=1
        if c['terminal_state']:
            bins[int(c['terminal_time'])][c['terminal_state'].lower()]+=1
    return bins


def deterministic_sample(strata,quota=5):
    chosen=[]
    used=set()
    for label,items in strata.items():
        ordered=sorted(items,key=lambda c:sha256(('20261016/'+c['candidate_id']).encode()).hexdigest())
        count=0
        for c in ordered:
            if c['candidate_id'] not in used:
                chosen.append((label,c)); used.add(c['candidate_id']); count+=1
            if count==quota:
                break
    return chosen


def necessary_checks(c,config=None):
    config=config or CandidateConfig()
    r=c['terminal_row']
    d=json.loads(r['reason_diagnostics'])
    age=(c['terminal_time']-c['onset'])*1000
    tol=.002  # CSV floating serialization, not an algorithm threshold.
    observed_lower_bound=float(r['event_detection_confidence'])>=1-1e-8 and not d['max_sampling_gap_ns']
    return {'necessary_conditions_pass':bool(
        config.minimum_window_ns/1e6-tol<=age<=config.maximum_window_ns/1e6+tol
        and d['reason']=='presence_confirmed' and d['onset_confirmed']
        and not d['ambiguity'] and observed_lower_bound),
        'unlogged_stability_branch_required':age<config.recommended_window_ns/1e6-tol,
        'stable_counter_available':False,'age_ms':age}


def export_ticks(start,end,fps):
    return [start+i/fps for i in range(math.ceil((end-start)*fps-1e-9))]


def duration_ms(start,end):
    return (round(end*1_000_000_000)-round(start*1_000_000_000))/1_000_000


def evidence_frame_index(times,target,exact=False):
    if exact:
        j=bisect_left(times,target)
        j=min(range(max(0,j-1),min(len(times),j+1)),key=lambda k:abs(times[k]-target))
        if abs(times[j]-target)>1e-5:
            raise ValueError('exact event time absent from source frame manifest')
        return j
    return max(0,bisect_left(times,target+1e-9)-1)


TOWERS=[(735,140,845,320),(1080,140,1200,320),(895,90,1040,260),
        (735,630,845,825),(1080,630,1200,825),(885,730,1045,940)]


def region_labels(box):
    x,y,w,h=box; cx,cy=x+w/2,y+h/2
    labels=['upper_geometric_half' if cy<530 else 'lower_geometric_half']
    if any(a<=cx<c and b<=cy<d for a,b,c,d in TOWERS): labels.append('tower')
    if 475<=cy<615: labels.append('river')
    if 475<=cy<615 and (720<=cx<870 or 1070<=cx<1225): labels.append('bridge')
    if cx<688 or cx>=1233 or cy<115 or cy>=945: labels.append('arena_edge')
    return labels


def reproposals(candidates):
    previous={}; pairs=[]
    for c in sorted(candidates.values(),key=lambda c:(c['onset'],c['candidate_id'])):
        box=tuple(c['first_box']); old=previous.get(box)
        if old:
            gap=c['onset']-old['onset']; kind=None
            if 0<gap<=.100001 and c['admission']==old['admission']=='CAPACITY_REJECTED':
                kind='CAPACITY_REPROPOSAL'
            elif old['terminal_time'] is not None and 0<=c['onset']-old['terminal_time']<=.3:
                if old['terminal_state']=='CANCELLED': kind='NEW_ID_AFTER_CANCEL'
                elif old['terminal_state']=='FINALIZED': kind='NEW_ID_AFTER_FINALIZE'
            if kind:
                pairs.append({'kind':kind,'previous_id':old['candidate_id'],'new_id':c['candidate_id'],
                              'previous_onset_s':old['onset'],'new_onset_s':c['onset'],
                              'box_xywh':json.dumps(box),'physical_duplicate_status':'UNVERIFIED'})
        previous[box]=c
    return pairs


def stats(values):
    return ({'n':len(values),'median':float(np.median(values)),
             'p95':float(np.percentile(values,95)),'max':float(max(values)),
             'min':float(min(values))} if len(values) else {'n':0})


def write_csv(path,rows,fields=None):
    rows=list(rows)
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields or list(rows[0]))
        writer.writeheader(); writer.writerows(rows)


def write_json(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')


def load_csv(path):
    with path.open(encoding='utf-8-sig',newline='') as stream:
        return list(csv.DictReader(stream))


def corr(a,b):
    if np.std(a)==0 or np.std(b)==0: return None
    return float(np.corrcoef(a,b)[0,1])


def analyze(pilot,out,refresh=False):
    if refresh and (out.name!='failure-analysis' or out.parent.resolve()!=pilot.resolve()):
        raise ValueError('refresh restricted to the requested generated analysis directory')
    if refresh:
        annotations=out/'gt_annotation_package'/'annotations_blank.csv'
        review=out/'finalized_sample_review.csv'
        if annotations.exists() and load_csv(annotations):
            raise ValueError('preserve filled independent annotations; refresh refused')
        if review.exists() and any(r.get('reviewer_notes') or r.get('review_status')!='UNCERTAIN'
                                   for r in load_csv(review)):
            raise ValueError('preserve filled review notes; refresh refused')
    if out.exists() and any(out.iterdir()) and not refresh:
        raise ValueError('refuse to overwrite existing analysis')
    out.mkdir(parents=True,exist_ok=True)
    rows=load_csv(pilot/'candidate_events.csv')
    frames=load_csv(pilot/'frame_manifest.csv')
    metadata=json.loads((pilot/'video_metadata.json').read_text(encoding='utf-8'))
    full=json.loads((pilot/'full_results.json').read_text(encoding='utf-8'))
    roi=json.loads((pilot/'roi_config.json').read_text(encoding='utf-8'))
    candidates=aggregate_candidates(rows)
    finals=[c for c in candidates.values() if c['terminal_state']=='FINALIZED']
    terminal=[c for c in candidates.values() if c['terminal_state']]
    timeline=per_second(candidates,metadata['container_duration_s'])
    write_csv(out/'candidate_timeline.csv',timeline)
    cancel=Counter(json.loads(c['terminal_row']['reason_diagnostics'])['reason']
                   for c in terminal if c['terminal_state']=='CANCELLED')
    admission=Counter(c['admission'] for c in candidates.values())
    checks=[necessary_checks(c) for c in finals]
    source_hashes={name:sha256((pilot/name).read_bytes()).hexdigest() for name in
                   ('candidate_events.csv','frame_manifest.csv','roi_config.json','report.md',
                    'logs/pilot_run.log','full_results.json','video_metadata.json')}
    durations={s:stats([duration_ms(c['onset'],c['terminal_time']) for c in terminal
                       if c['terminal_state']==s]) for s in ('FINALIZED','CANCELLED')}
    spatial={}
    for name,group in [('all_proposals',list(candidates.values())),('terminal',terminal),('finalized',finals)]:
        spatial[name]=dict(Counter(label for c in group for label in region_labels(
            json.loads(c['terminal_row']['bounding_box']) if c['terminal_row'] else c['first_box'])))
    frame_times=np.array([float(f['video_time_s']) for f in frames])
    frame_features=[dict(frame_index=int(f['frame_index']),video_time_s=float(f['video_time_s']),
                         process_ms=float(f['process_ms']),active_tracks=int(f['active_tracks']),
                         components=int(f['component_count']),new_proposals=0,capacity_rejected=0,
                         finalized=0,cancelled=0) for f in frames]
    def frame_at(t):
        j=int(np.searchsorted(frame_times,t))
        j=min(range(max(0,j-1),min(len(frames),j+1)),key=lambda k:abs(frame_times[k]-t))
        if abs(frame_times[j]-t)>1e-5: raise ValueError('event time not present in original frame log')
        return j
    for c in candidates.values():
        features=frame_features[frame_at(c['onset'])]; features['new_proposals']+=1
        if c['admission']=='CAPACITY_REJECTED': features['capacity_rejected']+=1
        if c['terminal_state']:
            frame_features[frame_at(c['terminal_time'])][c['terminal_state'].lower()]+=1
    write_csv(out/'per_frame_diagnostics.csv',frame_features)
    costs=np.array([f['process_ms'] for f in frame_features])
    performance={
        'original_processing_ms':stats(costs),'process_fps':len(costs)/(sum(costs)/1000),
        'whole_offline_wall_s':full['offline_decode_and_process_wall_s'],
        'other_work_residual_s':full['offline_decode_and_process_wall_s']-sum(costs)/1000,
        'real_time_e2e_latency':None,'separate_decode_ms':None,'separate_write_ms':None,
        'separate_association_ms':None,
        'pearson':{key:corr(costs,[f[key] for f in frame_features]) for key in
                   ('active_tracks','components','new_proposals','capacity_rejected','finalized')},
        'full_capacity_cost_ms':stats([f['process_ms'] for f in frame_features if f['active_tracks']==16]),
        'below_capacity_cost_ms':stats([f['process_ms'] for f in frame_features if f['active_tracks']<16]),
        'real_card_template_match_calls':0,'null_recognizer_calls':len(finals),
        'warning':'Correlation is not causal attribution. Residual includes decode/CSV/PNG/control overhead.'}
    write_json(out/'performance_metrics.json',performance)
    summary={'input_source_hashes':source_hashes,'original_video_sha256':metadata['sha256'],
             'rows':len(rows),'unique_proposals':len(candidates),'terminal_candidates':len(terminal),
             'admission_counts':dict(admission),'terminal_counts':dict(Counter(c['terminal_state'] for c in terminal)),
             'cancel_reasons':dict(cancel),'pending_count':sum(c['terminal_state'] is None and c['admission']!='CAPACITY_REJECTED' for c in candidates.values()),
             'all_frame_count':len(frames),'frames_at_capacity':sum(f['active_tracks']==16 for f in frame_features),
             'capacity_frame_count':sum(f['capacity_rejected']>0 for f in frame_features),
             'durations_ms':durations,'spatial_overlapping_region_counts':spatial,
             'finalized_necessary_checks_pass':sum(c['necessary_conditions_pass'] for c in checks),
             'finalized_stable_counter_unlogged':sum(c['unlogged_stability_branch_required'] for c in checks),
             'unknown_finalized':sum(c['terminal_row']['card_id']=='UNKNOWN' for c in finals),
             'full_retained_track_lifetimes':None,'note':'lifecycle CSV lacks capture time on nonterminal-only groups; stable and observed counters absent'}
    write_json(out/'candidate_lifecycle_summary.json',summary)
    # Bind lifecycle rows to video time ONLY through a terminal row sharing the
    # adapter's exact emitted-wall group key. Never pretend onset is update time.
    wall_to_video={r['emitted_wall_monotonic_ns']:float(r['finalized_video_time_s'])
                   for r in rows if r['candidate_state'] in ('FINALIZED','CANCELLED')}
    summary['lifecycle_rows_time_aligned']=sum(r['emitted_wall_monotonic_ns'] in wall_to_video for r in rows)
    write_json(out/'candidate_lifecycle_summary.json',summary)
    overlap_pairs=load_csv(pilot/'diagnostics/duplicate_candidates/suspected_pairs.csv')
    overlap_ids={p[k] for p in overlap_pairs for k in ('candidate_a','candidate_b')}
    dense_seconds={b['second'] for b in sorted(timeline,key=lambda b:(-b['new_tracked'],b['second']))[:10]}
    sparse_seconds={b['second'] for b in sorted((b for b in timeline if b['finalized']),
                                               key=lambda b:(b['finalized'],b['second']))[:30]}
    strata={
        'start':[c for c in finals if c['terminal_time']<33],
        'middle':[c for c in finals if 90<=c['terminal_time']<120],
        'late':[c for c in finals if c['terminal_time']>=160],
        'bridge':[c for c in finals if 'bridge' in region_labels(json.loads(c['terminal_row']['bounding_box'])) and 33<c['terminal_time']<200],
        'tower':[c for c in finals if 'tower' in region_labels(json.loads(c['terminal_row']['bounding_box'])) and 33<c['terminal_time']<200],
        'dense':[c for c in finals if int(c['terminal_time']) in dense_seconds],
        'sparse':[c for c in finals if int(c['terminal_time']) in sparse_seconds],
        'overlap':[c for c in finals if c['candidate_id'] in overlap_ids],
    }
    selected=deterministic_sample(strata)
    if len(selected)!=40: raise ValueError('strata cannot supply 40 unique cases')
    write_json(out/'sampling_protocol.json',{'seed':'20261016','ranking':'SHA256(seed/id)',
        'strata_order':list(strata),'quota_per_stratum':5,'pool_sizes':{k:len(v) for k,v in strata.items()},
        'dense_seconds':sorted(dense_seconds),'sparse_seconds':sorted(sparse_seconds),
        'selected_ids':[c['candidate_id'] for _,c in selected],
        'GT':'none; no reviewed classification automatically assigned'})
    review=[]; requests=defaultdict(list)
    for i,(stratum,c) in enumerate(selected):
        onset,end=c['onset'],c['terminal_time']
        mapped=[(wall_to_video[r['emitted_wall_monotonic_ns']],r) for r in c['rows']
                if r['emitted_wall_monotonic_ns'] in wall_to_video]
        during=[(t,r) for t,r in mapped if onset<t<end]
        middle=min(during,key=lambda p:abs(p[0]-(onset+end)/2)) if during else None
        phases=[('before',max(0,onset-.2),c['first_box'],'first_box_reference_before_birth'),
                ('onset',onset,c['first_box'],'first_logged_box'),
                ('during',middle[0] if middle else (onset+end)/2,
                 json.loads(middle[1]['bounding_box']) if middle else c['first_box'],
                 'time_aligned_tracker_box' if middle else 'first_box_reference_not_actual_midtrack'),
                ('finalized',end,json.loads(c['terminal_row']['bounding_box']),'terminal_box')]
        case_dir=out/'review_cases'/f'{i+1:02d}'
        case_dir.mkdir(parents=True,exist_ok=refresh)
        record=dict(case_id=f'{i+1:02d}',stratum=stratum,candidate_id=c['candidate_id'],
                    onset_video_s=onset,finalized_video_s=end,
                    event_confidence=c['terminal_row']['event_detection_confidence'],
                    card_confidence=c['terminal_row']['card_recognition_confidence'],
                    bbox_original_xywh=c['terminal_row']['bounding_box'],review_status='UNCERTAIN',
                    reviewer_notes='',during_box_source=phases[2][3])
        for phase,target,box,source in phases:
            j=evidence_frame_index(frame_times,target,
                                   exact=phase in ('onset','finalized') or
                                   (phase=='during' and middle is not None))
            actual=frame_times[j]
            filename=f'review_cases/{i+1:02d}/{phase}.png'
            record[f'{phase}_source_frame_index']=j
            record[f'{phase}_actual_video_s']=actual
            record[f'{phase}_image']=filename
            requests[j].append((i,phase,box,source,actual))
        review.append(record)
    write_csv(out/'finalized_sample_review.csv',review)
    # Geometric heatmaps: count each proposal once, not its repeated lifecycle rows.
    background=cv2.imdecode(np.frombuffer((pilot/'sample-033.033.png').read_bytes(),np.uint8),cv2.IMREAD_COLOR)
    game=roi['game_original_xyxy']; panels=[]
    for title,group in [('ALL PROPOSALS',list(candidates.values())),('TERMINAL',terminal),('FINALIZED',finals)]:
        hist=np.zeros((1200,1920),np.float32)
        for c in group:
            x,y,w,h=json.loads(c['terminal_row']['bounding_box']) if c['terminal_row'] else c['first_box']
            hist[min(1199,int(y+h/2)),min(1919,int(x+w/2))]+=1
        heat=cv2.GaussianBlur(hist,(0,0),12)
        heat=np.log1p(heat*100)
        normalized=(255*heat/max(float(heat.max()),1e-8)).astype(np.uint8)
        colors=cv2.applyColorMap(normalized,cv2.COLORMAP_TURBO)
        merged=cv2.addWeighted(background,.42,colors,.58,0)
        for a,b,c,d in TOWERS: cv2.rectangle(merged,(a,b),(c,d),(255,255,255),1)
        cv2.line(merged,(668,530),(1253,530),(255,255,255),2)
        panel=merged[game[1]:game[3],game[0]:game[2]].copy()
        cv2.rectangle(panel,(0,0),(675,65),(0,0,0),-1)
        cv2.putText(panel,f'{title} n={len(group)}',(10,26),cv2.FONT_HERSHEY_SIMPLEX,.65,(255,255,255),2)
        cv2.putText(panel,'original x=623..1298; y=0..1200',(10,53),cv2.FONT_HERSHEY_SIMPLEX,.48,(255,255,255),1)
        panels.append(panel)
    write_image(out/'candidate_spatial_heatmap.png',np.concatenate(panels,axis=1))
    return {'review':review,'requests':requests,'summary':summary,'performance':performance,
            'game':game,'frames':frames,'roi':roi,'sampled':selected}


def export_evidence(video,out,bundle):
    package=out/'gt_annotation_package'; package.mkdir(exist_ok=True)
    start,end,fps=135.,185.,30
    ticks=export_ticks(start,end,fps); tick_index=0
    writer=cv2.VideoWriter(str(package/'review_135_185_cfr30.mp4'),
                          cv2.VideoWriter_fourcc(*'mp4v'),fps,(1920,1200))
    if not writer.isOpened(): raise ValueError('existing OpenCV cannot encode requested MP4')
    clip_rows=[]; gt_thumbs=[]; next_key=start
    case_thumbs=defaultdict(dict)
    game=bundle['game']; previous=None
    wanted=bundle['requests']; pending=set(wanted)
    try:
        for index,ms,frame,_ in read_frames(video):
            second=ms/1000
            while tick_index<len(ticks) and ticks[tick_index]<second:
                if previous is None: raise ValueError('no previous source image')
                prev_index,prev_time,prev_frame=previous
                writer.write(prev_frame)
                clip_rows.append({'clip_frame_index':tick_index,'clip_time_s':tick_index/fps,
                                  'grid_original_time_s':ticks[tick_index],
                                  'source_frame_index':prev_index,'source_video_time_s':prev_time,
                                  'resampled':True})
                tick_index+=1
            if index in wanted:
                for case_i,phase,box,source,actual in wanted[index]:
                    canvas=frame[game[1]:game[3],game[0]:game[2]].copy()
                    x,y,w,h=box
                    cv2.rectangle(canvas,(x-game[0],y-game[1]),(x+w-game[0],y+h-game[1]),(0,0,255),3)
                    label=f'{case_i+1:02d} {phase} PTS={actual:.6f}s'
                    cv2.rectangle(canvas,(0,0),(675,68),(0,0,0),-1)
                    cv2.putText(canvas,label,(5,25),cv2.FONT_HERSHEY_SIMPLEX,.58,(255,255,255),2)
                    cv2.putText(canvas,source,(5,52),cv2.FONT_HERSHEY_SIMPLEX,.4,(255,255,255),1)
                    write_image(out/f'review_cases/{case_i+1:02d}/{phase}.png',canvas)
                    case_thumbs[case_i][phase]=cv2.resize(canvas,(270,480))
                pending.discard(index)
            if start<=second<end and second>=next_key:
                thumb=cv2.resize(frame[0:1200,623:1298],(225,400))
                cv2.putText(thumb,f'{second:.3f}s',(3,390),cv2.FONT_HERSHEY_SIMPLEX,.5,(255,255,255),2)
                gt_thumbs.append(thumb); next_key+=2
            previous=(index,second,frame)
            if index%1000==0: print(f'EVIDENCE decode frame={index} PTS={second:.3f}s',flush=True)
            if not pending and tick_index==len(ticks): break
    finally:
        writer.release()
    if pending or tick_index!=len(ticks): raise ValueError('evidence export incomplete')
    write_csv(package/'clip_frame_time_mapping.csv',clip_rows)
    (package/'annotations_blank.csv').write_text('session_id,event_id,video_time_s,card_id,ambiguous,notes\n',encoding='utf-8')
    write_json(package/'clip_metadata.json',{'original_range_s':[start,end],
               'export_fps':fps,'export_frame_count':len(ticks),'resampled':True,
               'policy':'CFR30 hold-last source image; original PTS in CSV is annotation authority',
               'source_resolution':[1920,1200],'clip_time_is_not_original_time':True,
               'session_id':'real-pilot-20261016','GT_event_count':None})
    (package/'annotation_instructions.md').write_text('''# 人工标注说明

原视频范围 [135,185) 秒，50秒连续片段。上方红方Ray为对手，下方蓝方Fede为本方。
包含双方运动、塔/特效和约160秒群体/重叠场景。精确对手部署个数尚未独立标注。
只标记对手新单位/建筑首次可见，不把移动、跨桥、攻击、血条变化或本方出牌当部署。
对手单位可在下半场出现，不能仅凭半场决定阵营。
video_time_s必须使用原录屏时间；本片CFR30 hold-last展示，查看clip_frame_time_mapping.csv对应source_video_time_s。
若不能确定首次可见时刻/阵营/卡牌，ambiguous=true并写notes；不能猜card_id。
先独立观察视频，不看候选预测再填表。空CSV没有从模型复制任何事件。
本片为了通用MP4播放做了显示重采样，不改变原录像。显示采样不能支持亚帧精度。
正式准确率评估前需独立人工核验，并保留遮挡/不可评估原因。
''',encoding='utf-8')
    gt_sheet=np.zeros((math.ceil(len(gt_thumbs)/5)*400,5*225,3),np.uint8)
    for i,t in enumerate(gt_thumbs): gt_sheet[i//5*400:(i//5+1)*400,i%5*225:(i%5+1)*225]=t
    write_image(package/'keyframe_contact_sheet.png',gt_sheet)
    overview=np.zeros((10*260,4*540,3),np.uint8)
    for i,record in enumerate(bundle['review']):
        sheet=np.concatenate([case_thumbs[i][phase] for phase in ('before','onset','during','finalized')],axis=1)
        header=np.zeros((40,1080,3),np.uint8)
        text=f"{i+1:02d} {record['stratum']} {record['candidate_id']} event={record['event_confidence']} card=0 UNKNOWN"
        cv2.putText(header,text,(5,25),cv2.FONT_HERSHEY_SIMPLEX,.47,(255,255,255),1)
        sheet=np.concatenate([header,sheet])
        write_image(out/f'review_cases/{i+1:02d}/contact_sheet.png',sheet)
        overview[i//4*260:(i//4+1)*260,i%4*540:(i%4+1)*540]=cv2.resize(sheet,(540,260))
    write_image(out/'finalized_contact_sheet.png',overview)
    print('EVIDENCE_COMPLETE 40 cases x 4 frames; GT 1500 display frames',flush=True)


def augment(pilot,out):
    """Add ledger-churn tables and readable zoom pages; no video/CV re-run."""
    cs=aggregate_candidates(load_csv(pilot/'candidate_events.csv'))
    pairs=reproposals(cs)
    write_csv(out/'proposal_recreation_cases.csv',pairs)
    summary=json.loads((out/'candidate_lifecycle_summary.json').read_text(encoding='utf-8'))
    summary['logical_reproposal_pairs']=dict(Counter(p['kind'] for p in pairs))
    summary['logical_reproposal_is_not_physical_duplicate_rate']=True
    frame_info=load_csv(out/'per_frame_diagnostics.csv')
    component_cutoff=float(np.percentile([int(f['components']) for f in frame_info],75))
    high={int(f['frame_index']) for f in frame_info if int(f['components'])>=component_cutoff}
    summary['high_complexity_proxy']={'rule':'components >= original 75th percentile; not semantic FX labels',
                                     'component_cutoff':component_cutoff,'frame_count':len(high)}
    write_json(out/'candidate_lifecycle_summary.json',summary)
    records=[]
    for group,counts in summary['spatial_overlapping_region_counts'].items():
        for label,count in counts.items():
            records.append({'population':group,'region':label,'count':count,
                            'regions_overlap':True,'unit_ownership_inferred':False})
    write_csv(out/'spatial_region_counts.csv',records)
    reviews=load_csv(out/'finalized_sample_review.csv')
    pages=out/'review_zoom_pages'; pages.mkdir(exist_ok=True)
    for page in range(4):
        canvas=np.zeros((5*230,2*720,3),np.uint8)
        for k,r in enumerate(reviews[page*10:(page+1)*10]):
            x,y,w,h=json.loads(r['bbox_original_xywh'])
            cx,cy=x-623+w/2,y+h/2
            radius=max(55,w/2+20,h/2+20)
            tiles=[]
            for phase in ('before','onset','during','finalized'):
                img=cv2.imdecode(np.frombuffer((out/r[f'{phase}_image']).read_bytes(),np.uint8),cv2.IMREAD_COLOR)
                left,top=max(0,int(cx-radius)),max(0,int(cy-radius))
                right,bottom=min(675,int(cx+radius)),min(1200,int(cy+radius))
                patch=cv2.resize(img[top:bottom,left:right],(180,180),interpolation=cv2.INTER_NEAREST)
                cv2.putText(patch,phase,(2,174),cv2.FONT_HERSHEY_SIMPLEX,.4,(255,255,255),1)
                tiles.append(patch)
            strip=np.zeros((230,720,3),np.uint8)
            cv2.putText(strip,f"{r['case_id']} {r['stratum']} {r['finalized_video_s']}s",(5,18),
                        cv2.FONT_HERSHEY_SIMPLEX,.46,(255,255,255),1)
            cv2.putText(strip,'fixed final-box context | red box = logged track | UNKNOWN card',
                        (5,40),cv2.FONT_HERSHEY_SIMPLEX,.37,(255,255,255),1)
            strip[50:230]=np.concatenate(tiles,axis=1)
            canvas[k//2*230:(k//2+1)*230,k%2*720:(k%2+1)*720]=strip
        write_image(pages/f'page-{page+1}.png',canvas)
    print('LOGICAL_REPROPOSALS',summary['logical_reproposal_pairs'],flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pilot',required=True,type=Path)
    parser.add_argument('--video',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--refresh-generated',action='store_true',
                        help='refresh own generated failure-analysis after a diagnostic-script fix')
    parser.add_argument('--augment-only',action='store_true')
    args=parser.parse_args()
    if args.augment_only:
        augment(args.pilot,args.output)
        return
    bundle=analyze(args.pilot,args.output,args.refresh_generated)
    print(json.dumps(bundle['summary']),flush=True)
    print(json.dumps(bundle['performance']),flush=True)
    export_evidence(args.video,args.output,bundle)


if __name__=='__main__': main()
