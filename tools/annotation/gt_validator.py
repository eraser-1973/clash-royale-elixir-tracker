"""Read-only human-GT validation. No Vision, Timeline, predictions or core imports."""
from __future__ import annotations

import argparse
from bisect import bisect_left
import csv
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re

CORE = ('session_id', 'event_id', 'video_time_s', 'card_id', 'ambiguous', 'notes')
SESSION = 'real-pilot-20261016'
START, END = Decimal('135'), Decimal('185')
PTS_ROUNDING = Decimal('0.001')  # CSV rounding allowance, NOT onset uncertainty.


def load_source_index(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f, strict=True))
    result = [(int(r['frame_index']), Decimal(r['video_time_s'])) for r in rows]
    if not result or any(i < 0 or not t.is_finite() for i, t in result):
        raise ValueError('empty/nonfinite source index')
    if any(bi <= ai or bt <= at for (ai, at), (bi, bt) in zip(result, result[1:])):
        raise ValueError('source frames and PTS must strictly increase')
    if result[0][1] > START or result[-1][1] < END:
        raise ValueError('source index does not cover both annotation boundaries')
    return result


def load_registry(path):
    """Separate human-approved catalog, not the eight synthetic fixture IDs."""
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f, strict=True))
    ids = set()
    for row in rows:
        card = row['card_id']
        if (not re.fullmatch(r'[a-z][a-z0-9_]*', card)
                or re.fullmatch(r'card_0[1-8]', card) or card in ids
                or not row['name'].strip() or not row['approved_by'].strip()):
            raise ValueError('registry requires unique real canonical IDs, names, approved_by')
        ids.add(card)
    return ids


def validate(path, source_index, registry=()):
    result = dict(row_count=0, errors=[], warnings=[], mapped_rows=[], gt_complete=False)

    def issue(kind, code, row=0, detail=''):
        result[kind].append(dict(code=code, csv_line=row, detail=detail))

    try:
        index = load_source_index(source_index)
    except (OSError, ValueError, KeyError, csv.Error, InvalidOperation) as exc:
        issue('errors', 'SOURCE_INDEX', detail=str(exc))
        return result
    times = [t for _, t in index]
    try:
        with Path(path).open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f, strict=True)
            fields = reader.fieldnames or []
            if len(set(fields)) != len(fields) or not set(CORE).issubset(fields):
                issue('errors', 'HEADER', detail='Missing core fields or duplicate headers')
                return result
            rows = list(reader)
    except (OSError, UnicodeError, csv.Error) as exc:
        issue('errors', 'CSV', detail=str(exc))
        return result
    result['row_count'] = len(rows)
    if not rows:
        issue('warnings', 'EMPTY_GT', detail='Header only; not evidence of zero events or completed review')
    if 'team' not in fields:
        issue('warnings', 'MISSING_TEAM', detail='Cannot lock opponent GT until ownership is explicit')
    if 'deployment_cue_pts_s' not in fields:
        issue('warnings', 'LEGACY_TIME_SEMANTICS', detail='Legacy video_time_s is not cue/visible/commit GT; manual review required')
    seen, previous, parsed = set(), None, []
    for line, row in enumerate(rows, 2):
        if None in row or any(v is None for v in row.values()):
            issue('errors', 'CSV_WIDTH', line, 'Extra/missing cells; quote commas in notes')
            continue
        if any(not row[k].strip() for k in CORE if k != 'notes'):
            issue('errors', 'REQUIRED', line, 'Empty required field')
        if row['session_id'] != SESSION:
            issue('errors', 'SESSION', line, 'Wrong session (fictional examples are not GT)')
        eid = row['event_id']
        if eid in seen:
            issue('errors', 'DUPLICATE_ID', line, eid)
        seen.add(eid)
        if row['ambiguous'] not in ('true', 'false'):
            issue('errors', 'AMBIGUOUS', line, 'Use lowercase true/false')
        team = row.get('team', '')
        if 'team' in fields and team not in ('OPPONENT', 'SELF', 'UNKNOWN'):
            issue('errors', 'TEAM', line, team)
        if row.get('event_type', 'CARD_DEPLOYMENT') not in ('CARD_DEPLOYMENT', 'UNRESOLVED'):
            issue('errors', 'EVENT_TYPE', line, 'Put exclusions in a separate review log, not deployment GT')
        if (team == 'UNKNOWN' or row.get('event_type') == 'UNRESOLVED') and row['ambiguous'] != 'true':
            issue('errors', 'UNCERTAIN_EVENT', line, 'Unresolved ownership/deployment must be ambiguous')
        card = row['card_id']
        if card != 'UNKNOWN':
            if not re.fullmatch(r'[a-z][a-z0-9_]*', card):
                issue('errors', 'CARD_FORMAT', line, card)
            elif card not in registry:
                issue('errors', 'UNAPPROVED_CARD', line, 'Register an approved canonical ID or use UNKNOWN with notes')
        if (card == 'UNKNOWN' or row['ambiguous'] == 'true') and not row['notes'].strip():
            issue('errors', 'UNCERTAINTY_REASON', line, 'Explain identity/onset/ownership uncertainty')
        try:
            t = Decimal(row['video_time_s'])
            if not t.is_finite():
                raise InvalidOperation
        except InvalidOperation:
            issue('errors', 'INVALID_TIME', line, row['video_time_s'])
            continue
        if not START <= t < END:
            issue('errors', 'TIME_RANGE', line, '[135,185) original seconds required')
        if previous is not None and t < previous:
            issue('errors', 'TIME_ORDER', line, 'Reorder manually after reviewing; equal times allowed')
        previous = t
        timing = {}
        for field in ('deployment_cue_pts_s', 'first_unit_visible_pts_s', 'elixir_commit_pts_s'):
            if row.get(field, '').strip():
                try:
                    value = Decimal(row[field])
                    if not value.is_finite() or min(abs(value-v) for v in times) > PTS_ROUNDING:
                        raise InvalidOperation
                    timing[field] = value
                except InvalidOperation:
                    issue('errors', 'TIMESTAMP', line, field + ': finite original source PTS required')
        uncertainty = None
        if row.get('time_uncertainty_ms', '').strip():
            try:
                uncertainty = Decimal(row['time_uncertainty_ms'])
                if not uncertainty.is_finite() or uncertainty < 0:
                    raise InvalidOperation
            except InvalidOperation:
                issue('errors', 'TIME_UNCERTAINTY', line, 'Nonnegative finite milliseconds required')
                uncertainty = None
        time_notes = {}
        if row.get('time_notes', '').strip():
            try:
                time_notes = json.loads(row['time_notes'], parse_float=Decimal, parse_int=Decimal)
                if not isinstance(time_notes, dict):
                    raise ValueError
            except (ValueError, TypeError):
                issue('errors', 'TIME_NOTES', line, 'JSON object required')
                time_notes = {}
        for field in ('deployment_cue_pts_s', 'first_unit_visible_pts_s', 'elixir_commit_pts_s'):
            if field in time_notes:
                try:
                    interval = time_notes[field]
                    if not isinstance(interval, list) or len(interval) != 2:
                        raise ValueError
                    lo, hi = map(lambda v: Decimal(str(v)), interval)
                    if (not lo.is_finite() or not hi.is_finite() or lo > hi
                            or lo < times[0] or hi > times[-1]
                            or (field in timing and not lo <= timing[field] <= hi)
                            or uncertainty is None or uncertainty < (hi-lo)*1000):
                        raise ValueError
                except (ValueError, TypeError, InvalidOperation):
                    issue('errors', 'TIME_INTERVAL', line, field + ': ordered bounds, coverage and uncertainty width required')
        if (row.get('elixir_commit_pts_s', '').strip() or 'elixir_commit_pts_s' in time_notes):
            if 'commit=DIRECT_ELIXIR_OBSERVATION' not in row.get('time_evidence', '').split(';'):
                issue('errors', 'COMMIT_EVIDENCE', line, 'Direct deduction evidence required; no fixed-delay inference')
        if (row.get('deployment_cue_pts_s', '').strip() or row.get('first_unit_visible_pts_s', '').strip()) and not row.get('time_evidence', '').strip():
            issue('warnings', 'MISSING_TIME_EVIDENCE', line, 'Describe independently observed visual evidence')
        if 'deployment_cue_pts_s' in fields and not row.get('deployment_cue_pts_s', '').strip() and 'deployment_cue_pts_s' not in time_notes:
            issue('warnings', 'MISSING_CUE_TIME', line, 'Event may be clear; timing unavailable, not a detection-time sample')
        j = bisect_left(times, t)
        nearest = min((k for k in (j-1, j) if 0 <= k < len(times)), key=lambda k: abs(times[k]-t))
        frame_id, pts = index[nearest]
        if abs(pts-t) > PTS_ROUNDING:
            issue('errors', 'NO_SOURCE_FRAME', line, 'Copy original PTS; do not add 135 to clip display time')
        else:
            result['mapped_rows'].append(dict(csv_line=line, original_frame_index=frame_id,
                                               original_pts_s=str(pts)))
        for field, expected in (('original_frame_index', Decimal(frame_id)), ('original_pts_s', pts)):
            if row.get(field, '').strip():
                try:
                    value = Decimal(row[field])
                    if not value.is_finite() or abs(value-expected) > (0 if field.endswith('index') else PTS_ROUNDING):
                        raise InvalidOperation
                except InvalidOperation:
                    issue('errors', 'FRAME_MISMATCH', line, field)
        for old_t, old_team, old_card, old_line in parsed:
            if abs(t-old_t) <= Decimal('0.100') and team == old_team and card == old_card:
                issue('warnings', 'POSSIBLE_DUPLICATE', line, f'Review with line {old_line}; never auto-delete')
        parsed.append((t, team, card, line))
    result['format_valid'] = not result['errors']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    parser.add_argument('--source-index', type=Path, default=Path(__file__).with_name('source_timestamps.csv'))
    parser.add_argument('--registry', type=Path, default=Path(__file__).with_name('canonical_cards.csv'))
    args = parser.parse_args()
    try:
        registry = load_registry(args.registry)
        result = validate(args.csv, args.source_index, registry)
        result['csv_sha256'] = sha256(args.csv.read_bytes()).hexdigest()
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        result = dict(errors=[dict(code='INPUT', detail=str(exc))], gt_complete=False)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
