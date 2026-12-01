"""Bounded offline MP4 pilot adapter; no production Vision algorithm changes.

Native video geometry and decoder POS_MSEC are retained. Identity recognition
is explicitly unavailable, never replaced with synthetic card textures. This
is not a live worker, an evaluator, or an opponent-ownership classifier.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
import time

import cv2
import numpy as np

from cr_elixir_tracker.vision.candidates import CandidateTracker
from cr_elixir_tracker.vision.models import FramePacket, RecognitionResult
from cr_elixir_tracker.vision.pipeline import PipelineConfig, VisionPipeline
from cr_elixir_tracker.vision.profiles import Rect, VisionProfile
from cr_elixir_tracker.vision.recognition import TemplateRecognizer

GAME = (623, 0, 1298, 1200)
ARENA = (668, 95, 1253, 965)
OPPONENT = (668, 105, 1253, 530)
TIMER = (1181, 0, 1297, 74)
SAMPLE_SECONDS = (12, 29, 33, 38, 50, 100, 160, 190, 205)


def plain(value):
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [plain(v) for v in value]
    return value


def local_box(box, crop):
    x1, y1, x2, y2 = box
    a, b, c, d = crop
    if not (a <= x1 < x2 <= c and b <= y1 < y2 <= d):
        raise ValueError('ROI outside crop')
    return x1 - a, y1 - b, x2 - x1, y2 - y1


def checked_video_ns(pos_ms, previous_ns=None):
    if not math.isfinite(pos_ms) or pos_ms < 0:
        raise ValueError('invalid decoder timestamp')
    ns = round(pos_ms * 1_000_000)
    if previous_ns is not None and ns <= previous_ns:
        raise ValueError('non-increasing decoder timestamp')
    return ns


def read_frames(path):
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        capture.release()
        raise ValueError('video cannot be opened')
    try:
        index = 0
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            yield index, capture.get(cv2.CAP_PROP_POS_MSEC), frame, capture.get(cv2.CAP_PROP_PTS)
            index += 1
    finally:
        capture.release()


class UnavailableRealRecognizer(TemplateRecognizer):
    """Test-adapter null recognizer; deliberately does NOT load fake assets.

    Subclass required by existing Pipeline's nominal type check. Only the
    documented recognize boundary and provenance attributes are supplied;
    there is no template matching or known-card success claim in this pilot.
    """
    def __init__(self):
        self.minimum_score, self.minimum_margin = .70, .08
        self.size, self.method_name = (24, 24), 'DISABLED_NO_REAL_TEMPLATES'

    def recognize(self, candidate_patch):
        return RecognitionResult(None, 0.0, (), 0.0,
                                 {'reason': 'real_templates_unavailable'})


class ObservedTracker(CandidateTracker):
    """Read-only observation of the real lifecycle return values, not a detector."""
    def update(self, captured_at_ns, evidence):
        self.outcomes = super().update(captured_at_ns, evidence)
        self.component_count = len(evidence.components)
        return self.outcomes


class PilotRunner:
    def __init__(self, crop=GAME, arena=ARENA):
        self.crop = crop
        roi = local_box(arena, crop)
        profile = VisionProfile('real-pilot-native-v1', crop[2] - crop[0],
                                crop[3] - crop[1], {'arena_event': Rect(*roi)},
                                'real-templates-unavailable')
        self.config = PipelineConfig(config_ref='unchanged-default-candidate-parameters',
                                     profile_ref='native-pilot-crop-no-rescale')
        self.now_ns = self.started_ns = 0
        self.pipeline = VisionPipeline(profile, UnavailableRealRecognizer(), self.config,
                                       monotonic_ns=self.availability_clock)
        self.tracker = ObservedTracker(self.config.candidates)
        # Instrument this test instance only. Core source and algorithm unchanged.
        self.pipeline._tracker = self.tracker

    def availability_clock(self):
        # A DEFINED offline availability model, not real live output/capture time.
        return self.now_ns + time.perf_counter_ns() - self.started_ns

    def process(self, frame, index, timestamp_ns):
        a, b, c, d = self.crop
        self.now_ns, self.started_ns = timestamp_ns, time.perf_counter_ns()
        packet = FramePacket.create(f'video-{index}', 'real-pilot-20261016', 0,
                                    timestamp_ns, index, frame[b:d, a:c],
                                    'real-pilot-native-v1')
        outputs = self.pipeline.process(packet)
        elapsed = (time.perf_counter_ns() - self.started_ns) / 1e6
        return outputs, elapsed


def summary(values):
    if not values:
        return {'count': 0}
    return {'count': len(values), 'median': float(np.median(values)),
            'p95': float(np.percentile(values, 95)), 'max': float(max(values)),
            'min': float(min(values))}


def write_json(path, value):
    path.write_text(json.dumps(plain(value), ensure_ascii=False, indent=2), encoding='utf-8')


def write_image(path, image):
    ok, encoded = cv2.imencode('.png', image)
    if not ok:
        raise ValueError('PNG encoding failed')
    path.write_bytes(encoded.tobytes())


def inspect_video(video, output):
    if output.exists() and any(output.iterdir()):
        raise ValueError('inspection output must be empty; refuse to overwrite')
    output.mkdir(parents=True, exist_ok=True)
    (output / 'logs').mkdir()
    capture = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise ValueError('cannot open video')
    metadata = {'input': str(video), 'file_bytes': video.stat().st_size,
                'reported_width': capture.get(3), 'reported_height': capture.get(4),
                'opencv_reported_fps': capture.get(5), 'reported_frame_count': capture.get(7),
                'codec': ''.join(chr((int(capture.get(6)) >> (8*i)) & 255) for i in range(4)),
                'backend': capture.getBackendName(), 'opencv_version': cv2.__version__,
                'numpy_version': np.__version__, 'python': platform.python_version(),
                'timing_source': 'sequential decoder CAP_PROP_POS_MSEC; NOT index/fps',
                'raw_CAP_PROP_PTS': 'backend rounded FPS units, recorded but not used for clock',
                'container_timebase': 'not independently probed; ffprobe unavailable on PATH'}
    capture.release()
    digest = sha256()
    with video.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            digest.update(chunk)
    metadata['sha256'] = digest.hexdigest()
    intervals, samples, bounds, duplicates, invalid = [], [], [], 0, 0
    previous_ns = previous_small = None
    targets = iter(SAMPLE_SECONDS)
    target = next(targets, None)
    times = []
    with (output / 'decode_manifest.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['frame_index','video_time_s','decoder_pos_ms','raw_backend_pts',
                         'interval_ms','exact_adjacent_duplicate','status'])
        for index, ms, frame, pts in read_frames(video):
            try:
                ns = checked_video_ns(ms, previous_ns)
            except ValueError:
                invalid += 1
                writer.writerow([index, '', ms, pts, '', '', 'REJECTED_TIMESTAMP'])
                continue
            interval = None if previous_ns is None else (ns - previous_ns) / 1e6
            if interval is not None:
                intervals.append(interval)
            # Compare ALL original pixels, not a small thumbnail approximation.
            duplicate = previous_small is not None and np.array_equal(frame, previous_small)
            duplicates += int(duplicate)
            previous_small, previous_ns = frame, ns
            times.append(ms / 1000)
            writer.writerow([index, ms/1000, ms, pts, interval, int(duplicate), 'DECODED'])
            if target is not None and ms / 1000 >= target:
                # Candidate black-border geometry: robust against isolated edge pixels.
                columns = np.mean(np.max(frame, axis=2) > 20, axis=0)
                active = np.flatnonzero(columns > .15)
                bounds.append({'video_time_s': ms/1000, 'active_x':
                               [int(active[0]), int(active[-1])+1] if active.size else None})
                samples.append((index, ms/1000, frame.copy()))
                target = next(targets, None)
            if index % 1000 == 0:
                print(f'DECODE index={index} video_s={ms/1000:.3f}', flush=True)
    metadata.update(decoded_frame_count=len(times)+invalid, invalid_timestamp_count=invalid,
                    first_video_time_s=times[0] if times else None,
                    last_video_time_s=times[-1] if times else None,
                    adjacent_interval_ms=summary(intervals),
                    interval_counts_ms=dict(Counter(round(t, 3) for t in intervals)),
                    exact_adjacent_duplicate_count=duplicates, sample_active_columns=bounds,
                    complete_frame_count_matches=(len(times)+invalid == metadata['reported_frame_count']))
    metadata['observed_average_fps'] = ((len(times)-1)/(times[-1]-times[0])) if len(times)>1 else None
    write_json(output / 'video_metadata.json', metadata)
    roi = {'coordinate_convention': 'xyxy half-open; no resize/auto detection',
           'video_dimensions': [int(metadata['reported_width']),int(metadata['reported_height'])],
           'game_original_xyxy': GAME, 'arena_original_xyxy': ARENA,
           'opponent_half_original_xyxy': OPPONENT, 'timer_original_xyxy': TIMER,
           'arena_local_xywh': local_box(ARENA,GAME),
           'opponent_half_local_xywh': local_box(OPPONENT,GAME),
           'timer_local_xywh': local_box(TIMER,GAME),
           'transform': 'local_x=original_x-623; local_y=original_y; scale=1',
           'validation': 'initial references, inspect actual PNG before run',
           'opponent_ownership': 'NOT inferred from hemisphere; full arena candidates unlabeled'}
    write_json(output / 'roi_config.json', roi)
    sheet = np.zeros((3*440,3*704,3),np.uint8)
    for j, (index, second, frame) in enumerate(samples):
        marked = frame.copy()
        for box, color, label in ((GAME,(0,255,0),'game'),(ARENA,(0,255,255),'arena'),
                                   (OPPONENT,(255,200,0),'opponent half'),(TIMER,(255,0,255),'timer')):
            x1,y1,x2,y2 = box
            cv2.rectangle(marked,(x1,y1),(x2-1,y2-1),color,3)
            cv2.putText(marked,label,(x1+4,y1+24),cv2.FONT_HERSHEY_SIMPLEX,.6,color,2)
        if j == 2:
            write_image(output / 'roi_preview.png', marked)
        thumbnail = cv2.resize(marked,(704,440))  # Presentation only, never algorithm input.
        cv2.putText(thumbnail,f'PTS {second:.3f}s frame {index}',(8,430),
                    cv2.FONT_HERSHEY_SIMPLEX,.6,(255,255,255),2)
        sheet[j//3*440:(j//3+1)*440,j%3*704:(j%3+1)*704] = thumbnail
        write_image(output / f'sample-{second:07.3f}.png', frame)
    write_image(output / 'contact_sheet.png',sheet)
    (output/'annotations_template.csv').write_text(
        'session_id,event_id,video_time_s,card_id,ambiguous,notes\n',encoding='utf-8')
    print(json.dumps(metadata,ensure_ascii=False),flush=True)


def run_video(video, output, segments):
    """Decode sequentially, process all valid frames in explicit segments."""
    tag = 'full' if not segments else 'clips'
    paths = [output/f'{tag}_frame_manifest.csv',output/f'{tag}_candidate_events.csv',
             output/f'{tag}_results.json']
    if any(p.exists() for p in paths):
        raise ValueError('refuse to overwrite an existing pilot run')
    runner, previous_ns, elapsed_values = None, None, []
    counts, lifecycle, reasons = Counter(), Counter(), Counter()
    onset_spans, availability, evidence_spans, finals = [], [], [], []
    active_candidates = {}
    max_tracks, max_components = 0, 0
    started = time.perf_counter()
    diagnostics = output/'diagnostics'/'unknown_cards'
    diagnostics.mkdir(parents=True,exist_ok=True)
    saved = 0
    with paths[0].open('w',newline='',encoding='utf-8') as fs, paths[1].open('w',newline='',encoding='utf-8') as es:
        fw, ew = csv.writer(fs), csv.writer(es)
        fw.writerow(['frame_index','video_time_s','raw_backend_pts','status','process_ms',
                     'active_tracks','component_count','outputs','reason'])
        ew.writerow(['candidate_id','first_seen_video_time_s','finalized_video_time_s',
                     'candidate_state','card_id','event_detection_confidence',
                     'card_recognition_confidence','bounding_box','reason_diagnostics',
                     'evidence_duration_ms','offline_available_video_model_s',
                     'emitted_wall_monotonic_ns','run','ownership'])
        for index, ms, frame, pts in read_frames(video):
            second=ms/1000
            try:
                ns=checked_video_ns(ms,previous_ns)
                previous_ns=ns
            except ValueError as exc:
                counts['REJECTED']+=1
                fw.writerow([index,second,pts,'REJECTED','','','','',str(exc)])
                continue
            segment = 0 if not segments else next((j for j,(a,b) in enumerate(segments) if a<=second<b),None)
            if segment is None:
                counts['SKIPPED']+=1
                fw.writerow([index,second,pts,'SKIPPED','','','','','outside explicit clips'])
                continue
            if runner is None or segment != current_segment:
                runner, current_segment = PilotRunner(), segment
            outputs,elapsed = runner.process(frame,index,ns)
            wall_emitted=time.perf_counter_ns()
            elapsed_values.append(elapsed)
            counts['PROCESSED']+=1
            max_tracks=max(max_tracks,runner.tracker.track_count)
            max_components=max(max_components,runner.tracker.component_count)
            fw.writerow([index,second,pts,'PROCESSED',elapsed,runner.tracker.track_count,
                         runner.tracker.component_count,len(outputs),''])
            public={o.candidate_id:o for o in outputs}
            for outcome in runner.tracker.outcomes:
                lifecycle[outcome.kind]+=1
                reason=str(outcome.diagnostics.get('reason',''))
                reasons[reason]+=1
                key=f'{tag}-segment{segment}-{outcome.candidate_id}'
                active_candidates[key]=outcome.kind
                x,y,w,h=asdict(outcome.bounds).values()
                original_box=[x+GAME[0]+ARENA[0]-GAME[0],y+ARENA[1],w,h]
                emitted=public.get(outcome.candidate_id)
                modeled=None if emitted is None else emitted.emitted_at_monotonic_ns/1e9
                ew.writerow([key,outcome.candidate_onset_monotonic_ns/1e9,
                             second if outcome.kind in ('FINALIZED','CANCELLED') else '',
                             outcome.kind,'UNKNOWN',outcome.event_confidence,0,
                             json.dumps(original_box),json.dumps(plain(outcome.diagnostics)),
                             outcome.evidence_duration_ns/1e6,modeled,wall_emitted,tag,'UNVERIFIED'])
                if outcome.kind=='FINALIZED':
                    onset_spans.append((ns-outcome.candidate_onset_monotonic_ns)/1e6)
                    evidence_spans.append(outcome.evidence_duration_ns/1e6)
                    availability.append((emitted.emitted_at_monotonic_ns-outcome.candidate_onset_monotonic_ns)/1e6)
                    finals.append({'candidate_id':key,'video_time_s':second,'box_xywh':original_box})
                    if saved<12 and (not saved or second > last_saved+8):
                        marked=frame.copy()
                        xx,yy,ww,hh=original_box
                        cv2.rectangle(marked,(xx,yy),(xx+ww,yy+hh),(0,0,255),3)
                        cv2.putText(marked,f'{key} UNKNOWN {second:.3f}s',(650,1000),
                                    cv2.FONT_HERSHEY_SIMPLEX,.6,(0,0,255),2)
                        write_image(diagnostics/f'{tag}-{saved:02d}-{second:.3f}.png',marked)
                        saved+=1
                        last_saved=second
            if counts['PROCESSED']%300==0:
                print(f'{tag} PROCESSED={counts["PROCESSED"]} video_s={second:.3f} elapsed_s={time.perf_counter()-started:.1f}',flush=True)
    result={'coverage':'all valid decoded frames' if not segments else segments,
            'frame_status_counts':{k:counts[k] for k in ('PROCESSED','SKIPPED','DROPPED','REJECTED')},
            'lifecycle_outcome_counts':dict(lifecycle),'reason_counts':dict(reasons),
            'unique_candidate_count':len(active_candidates),
            'unresolved_candidates_at_end':sum(v=='ACCUMULATING' for v in active_candidates.values()),
            'processing_ms':summary(elapsed_values),
            'processing_fps':len(elapsed_values)/(sum(elapsed_values)/1000) if elapsed_values else None,
            'offline_decode_and_process_wall_s':time.perf_counter()-started,
            'onset_to_terminal_video_span_ms':summary(onset_spans),
            'evidence_duration_ms':summary(evidence_spans),
            'offline_availability_model_ms':summary(availability),
            'timing_caveat':'PTS span and PTS+current-call cost are NOT measured live or overlay latency',
            'max_active_tracks':max_tracks,'max_components':max_components,
            'unknown_finalized_count':lifecycle['FINALIZED'],
            'recognition':'UNVERIFIABLE: real templates absent; no fake matching performed',
            'ownership':'UNVERIFIED: full arena includes both players; candidates are NOT opponent plays',
            'metrics':{'recall':None,'precision':None,'duplicate_rate':None,'card_accuracy':None,'elixir_mae':None},
            'finalized_candidates':finals,
            'default_pipeline_config':plain(asdict(runner.config.candidates)) if runner else None}
    write_json(paths[2],result)
    print(json.dumps({k:v for k,v in result.items() if k!='finalized_candidates'},ensure_ascii=False),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['inspect','clips','full'])
    parser.add_argument('--video',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.mode=='inspect':
        inspect_video(args.video,args.output)
    else:
        run_video(args.video,args.output,[(28,40),(98,103),(158,163)] if args.mode=='clips' else [])


if __name__=='__main__':
    main()
