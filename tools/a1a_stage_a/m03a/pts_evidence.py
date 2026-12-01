"""PTS artifact contract validation only. Hashes cannot prove decoder semantics.

verification_report_sha256 hashes canonical JSON without that field. The approval
pins the complete report's raw-file SHA256. A separate review pins the core hash
(excluding review fields and self digest), avoiding circular/self-file hashes.
verified_frame_end is EXCLUSIVE. No decoder or tolerance is supplied here.
"""
import csv
import hashlib
from datetime import datetime
from pathlib import Path

from ..csv_evidence import json_text
from ..models import integer, text, digest
from ..provenance import file_reference, read_json

FIELDS = frozenset(('schema_version status video_sha256 timestamp_mapping_sha256 roi_sha256 '
    'verification_tool verification_tool_version verification_tool_sha256 decoder_name decoder_version '
    'decoder_backend decoder_position_semantics comparison_policy source_time_base verified_frame_start '
    'verified_frame_end total_frames_in_scope matched_frames mismatched_frames missing_frames '
    'per_frame_mapping_evidence_reference failure_frame_references verification_timestamp '
    'verification_report_sha256 independent_review_status independent_review_reference '
    'timestamp_mapping_metadata_reference').split())


def read_source_mapping(inp):
    """Inspected original schema: frame_index,video_time_s. No invented columns."""
    from .runtime import source_ns
    result = {}
    previous = -1
    with Path(inp['timestamps_path']).open(encoding='utf-8-sig',newline='') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != ['frame_index','video_time_s']:
            raise ValueError('original timestamp mapping schema mismatch')
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError('malformed original timestamp row')
            raw = row['frame_index']
            if not raw.isascii() or not raw.isdigit() or str(int(raw)) != raw:
                raise ValueError('invalid original frame index')
            i = int(raw)
            if i in result: raise ValueError('duplicate original frame index')
            pts = source_ns(row['video_time_s'])
            if pts <= previous: raise ValueError('original source PTS must strictly increase')
            previous = pts
            result[i] = (row['video_time_s'],pts)
    if not all(i in result for i in range(inp['first_frame'],inp['last_frame_exclusive'])):
        raise ValueError('missing approved source frame')
    return result


def report_content_hash(report):
    return hashlib.sha256(json_text({k: v for k, v in report.items() if k != 'verification_report_sha256'}).encode('utf-8')).hexdigest()


def report_core_hash(report):
    return hashlib.sha256(json_text({k: v for k, v in report.items()
        if k not in ('verification_report_sha256', 'independent_review_status', 'independent_review_reference')}).encode('utf-8')).hexdigest()


def checked_reference(ref):
    if type(ref) is not dict or set(ref) != {'path', 'sha256', 'byte_size'}:
        raise ValueError('complete artifact reference required')
    if not Path(ref['path']).is_absolute():
        raise ValueError('absolute artifact path required')
    digest(ref['sha256']); integer(ref['byte_size'], 'artifact bytes', 1)
    actual = file_reference(ref['path'])
    if actual != ref:
        raise ValueError('artifact reference mismatch')
    return actual


def validate_evidence(report, inp):
    if (type(report) is not dict or set(report) != FIELDS or type(report.get('schema_version')) is not int
            or report['schema_version'] != 2):
        raise ValueError('complete PTS evidence schema v2 required')
    if report['status'] != 'VERIFIED' or report['independent_review_status'] != 'APPROVED':
        raise ValueError('separate independent PTS review required')
    for field in ('verification_tool', 'verification_tool_version', 'decoder_name', 'decoder_version', 'decoder_backend'):
        text(report[field], field)
        if 'UNIT_FAKE_NOT_EXECUTED' in report[field] or report[field] == 'UNKNOWN':
            raise ValueError('unexecuted/unknown decoder evidence')
    if (report['decoder_position_semantics'] != 'CURRENT_DECODED_FRAME'
            or report['comparison_policy'] != 'EXACT_INTEGER_NS'):
        raise ValueError('only exact verified current-frame semantics supported; no tolerance assumed')
    for name, target in [('video', 'video_sha256'), ('timestamps', 'timestamp_mapping_sha256'), ('roi', 'roi_sha256')]:
        if report[target] != inp[name + '_sha256'] or file_reference(inp[name + '_path'])['sha256'] != report[target]:
            raise ValueError('PTS input scope hash mismatch')
    if file_reference(report['verification_tool'])['sha256'] != report['verification_tool_sha256']:
        raise ValueError('PTS verification tool hash mismatch')
    tb = report['source_time_base']
    if type(tb) is not dict or set(tb) != {'numerator', 'denominator'}:
        raise ValueError('explicit rational source time base required')
    for v in tb.values(): integer(v, 'source time base', 1)
    # Decimal seconds alone do not establish the container time base. A separate
    # documented metadata artifact must bind BOTH approved input hashes and cite
    # its original documentary evidence. Independent review binds this reference.
    checked_reference(report['timestamp_mapping_metadata_reference'])
    metadata = read_json(report['timestamp_mapping_metadata_reference']['path'])
    required = {'schema_version','video_sha256','timestamp_mapping_sha256','source_time_base','documentation_reference'}
    if (type(metadata) is not dict or set(metadata) != required or type(metadata['schema_version']) is not int
            or metadata['schema_version'] != 1 or metadata['video_sha256'] != report['video_sha256']
            or metadata['timestamp_mapping_sha256'] != report['timestamp_mapping_sha256']):
        raise ValueError('original time-base metadata binding absent/mismatched')
    checked_reference(metadata['documentation_reference'])
    documented = metadata['source_time_base']
    if type(documented) is not dict or set(documented) != {'numerator','denominator'}:
        raise ValueError('documented rational time base required')
    for v in documented.values(): integer(v,'documented time base',1)
    if tb['numerator'] * documented['denominator'] != documented['numerator'] * tb['denominator']:
        raise ValueError('original rational time base mismatch')
    original = read_source_mapping(inp)
    for k in ('verified_frame_start', 'verified_frame_end', 'total_frames_in_scope', 'matched_frames', 'mismatched_frames', 'missing_frames'):
        integer(report[k], k)
    n = inp['last_frame_exclusive'] - inp['first_frame']
    if (report['verified_frame_start'] != inp['first_frame'] or report['verified_frame_end'] != inp['last_frame_exclusive']
            or report['total_frames_in_scope'] != n or report['matched_frames'] != n
            or report['mismatched_frames'] != 0 or report['missing_frames'] != 0
            or report['failure_frame_references'] != []):
        raise ValueError('PTS range/count/mismatch evidence inconsistent')
    stamp = datetime.fromisoformat(report['verification_timestamp'])
    if stamp.tzinfo is None: raise ValueError('timezone required')
    checked_reference(report['per_frame_mapping_evidence_reference'])
    with Path(report['per_frame_mapping_evidence_reference']['path']).open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != n:
        raise ValueError('per-frame evidence count mismatch')
    previous = -1
    for i, row in enumerate(rows, inp['first_frame']):
        if set(row) != {'frame_index', 'source_pts_ns', 'decoded_pts_ns', 'status'}:
            raise ValueError('per-frame evidence schema mismatch')
        if (row['frame_index'] != str(i) or row['status'] != 'MATCH' or
                not row['source_pts_ns'].isdigit() or row['decoded_pts_ns'] != row['source_pts_ns']
                or int(row['source_pts_ns']) <= previous):
            raise ValueError('per-frame exact mapping mismatch')
        previous = int(row['source_pts_ns'])
        if original[i][1] != previous:
            raise ValueError('per-frame source PTS differs from approved original mapping')
    checked_reference(report['independent_review_reference'])
    review = read_json(report['independent_review_reference']['path'])
    if (type(review) is not dict or set(review) != {'status', 'verification_core_sha256', 'reviewer_reference', 'reviewed_at'}
            or review['status'] != 'APPROVED' or review['verification_core_sha256'] != report_core_hash(report)):
        raise ValueError('independent review artifact does not bind verification core')
    text(review['reviewer_reference'], 'separate reviewer reference')
    if datetime.fromisoformat(review['reviewed_at']).tzinfo is None:
        raise ValueError('review timestamp timezone required')
    if report['verification_report_sha256'] != report_content_hash(report):
        raise ValueError('verification canonical content hash mismatch')
    return report
