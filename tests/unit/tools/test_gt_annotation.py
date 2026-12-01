"""Independent annotation helpers: malformed GT must never be silently repaired."""
import csv
import importlib
from pathlib import Path

import pytest


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return path


@pytest.fixture
def data(tmp_path):
    index = write_csv(tmp_path / 'pts.csv', ['frame_index', 'video_time_s'], [
        {'frame_index': 0, 'video_time_s': '134.98'},
        {'frame_index': 1, 'video_time_s': '135.0153'},
        {'frame_index': 2, 'video_time_s': '135.04863333333333'},
        {'frame_index': 3, 'video_time_s': '184.98'},
        {'frame_index': 4, 'video_time_s': '185.013333'},
    ])
    row = dict(session_id='real-pilot-20261016', event_id='gt_0001',
               video_time_s='135.015300', card_id='UNKNOWN', ambiguous='false',
               notes='Card identity not established; deployment is clear',
               team='OPPONENT', event_type='CARD_DEPLOYMENT', original_frame_index='1')
    return index, row, tmp_path


def validate(data, rows=None, registry=()):
    index, row, folder = data
    path = write_csv(folder / 'gt.csv', list(row), [row] if rows is None else rows)
    before = path.read_bytes()
    result = importlib.import_module('tools.annotation.gt_validator').validate(path, index, set(registry))
    assert path.read_bytes() == before  # The tool is read-only, even on invalid GT.
    return result


def codes(result):
    return {x['code'] for x in result['errors']}


def test_legacy_six_columns_remain_readable(data):
    for key in ('team', 'event_type', 'original_frame_index'):
        data[1].pop(key)
    result = validate(data)
    assert result['errors'] == []
    assert any(w['code'] == 'LEGACY_TIME_SEMANTICS' for w in result['warnings'])


@pytest.mark.parametrize('patch,expected', [
    ({'deployment_cue_pts_s': 'nan'}, 'TIMESTAMP'),
    ({'first_unit_visible_pts_s': '135.5'}, 'TIMESTAMP'),
    ({'elixir_commit_pts_s': '135.0153'}, 'COMMIT_EVIDENCE'),
    ({'time_uncertainty_ms': '-1'}, 'TIME_UNCERTAINTY'),
    ({'time_notes': '{bad'}, 'TIME_NOTES'),
    ({'time_notes': '{"deployment_cue_pts_s":[135.1,135.0]}'}, 'TIME_INTERVAL'),
])
def test_three_time_validation(data, patch, expected):
    data[1].update(patch)
    assert expected in codes(validate(data))


def test_time_uncertainty_does_not_make_deployment_ambiguous(data):
    data[1].update(deployment_cue_pts_s='', first_unit_visible_pts_s='135.048633',
                   elixir_commit_pts_s='', time_uncertainty_ms='34',
                   time_evidence='cue=VISUAL_DEPLOYMENT;visible=IDENTIFIABLE_UNIT',
                   time_notes='{"deployment_cue_pts_s":[135.0153,135.048633]}')
    assert validate(data)['errors'] == []
    assert data[1]['ambiguous'] == 'false'


def test_direct_commit_is_accepted_independently_of_unit_visibility(data):
    data[1].update(elixir_commit_pts_s='134.98', deployment_cue_pts_s='135.0153',
                   first_unit_visible_pts_s='135.048633',
                   time_evidence='commit=DIRECT_ELIXIR_OBSERVATION')
    assert validate(data)['errors'] == []


def test_unknown_identity_does_not_invalidate_clear_deployment(data):
    result = validate(data)
    assert result['errors'] == []
    assert result['mapped_rows'][0]['original_frame_index'] == 1
    assert result['gt_complete'] is False


@pytest.mark.parametrize('field,value,code', [
    ('video_time_s', '135.5', 'NO_SOURCE_FRAME'),
    ('video_time_s', '185', 'TIME_RANGE'),
    ('video_time_s', 'nan', 'INVALID_TIME'),
    ('video_time_s', '', 'REQUIRED'),
    ('event_id', '', 'REQUIRED'),
    ('ambiguous', 'yes', 'AMBIGUOUS'),
    ('team', 'RED', 'TEAM'),
    ('card_id', 'Knight!', 'CARD_FORMAT'),
    ('card_id', 'card_01', 'UNAPPROVED_CARD'),
    ('original_frame_index', '2', 'FRAME_MISMATCH'),
    ('event_type', 'ATTACK', 'EVENT_TYPE'),
    ('notes', '', 'UNCERTAINTY_REASON'),
])
def test_bad_values_are_reported_without_modifying_gt(data, field, value, code):
    data[1][field] = value
    assert code in codes(validate(data))


def test_approved_external_card_is_not_limited_to_eight_fixtures(data):
    data[1]['card_id'] = 'external_card'
    assert not validate(data, registry=['external_card'])['errors']


def test_duplicates_and_unsorted_times_are_reported_not_deleted(data):
    row = data[1]
    later = {**row, 'video_time_s': '135.048633', 'original_frame_index': '2'}
    result = validate(data, [later, row])
    assert 'DUPLICATE_ID' in codes(result)
    assert 'TIME_ORDER' in codes(result)
    assert any(w['code'] == 'POSSIBLE_DUPLICATE' for w in result['warnings'])
    assert result['row_count'] == 2


def test_empty_file_is_not_completed_gt(data):
    result = validate(data, [])
    assert result['errors'] == []
    assert any(w['code'] == 'EMPTY_GT' for w in result['warnings'])
    assert result['gt_complete'] is False


def test_broken_csv_and_duplicate_headers_are_rejected(data):
    index, row, folder = data
    path = folder / 'broken.csv'
    path.write_text('session_id,session_id\na,b\n', encoding='utf-8')
    result = importlib.import_module('tools.annotation.gt_validator').validate(path, index, set())
    assert 'HEADER' in codes(result)


def test_source_index_must_be_strictly_increasing(data):
    index, row, folder = data
    index.write_text('frame_index,video_time_s\n0,135.1\n1,135.0\n', encoding='utf-8')
    assert 'SOURCE_INDEX' in codes(validate(data))


def test_viewer_reads_original_exact_frames_in_both_directions(tmp_path):
    import cv2
    import numpy as np
    module = importlib.import_module('tools.annotation.annotation_viewer')
    video = tmp_path / 'short.avi'
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'MJPG'), 10, (64, 48))
    assert writer.isOpened()
    for value in [20, 70, 120, 170, 220]:
        writer.write(np.full((48, 64, 3), value, dtype=np.uint8))
    writer.release()
    with module.FrameReader(video, cache_size=2) as reader:
        for index, value in [(0, 20), (4, 220), (3, 170), (1, 70)]:
            pts, frame = reader.get(index)
            assert abs(pts - index / 10) < .001
            assert abs(float(frame.mean()) - value) < 3
            assert len(reader.cache) <= 2


def test_bookmark_never_adds_a_gt_card_label_and_refuses_existing_output(tmp_path):
    module = importlib.import_module('tools.annotation.annotation_viewer')
    path = tmp_path / 'bookmarks.csv'
    module.save_bookmarks(path, [(4020, 135.1153)])
    rows = list(csv.DictReader(path.open(encoding='utf-8-sig')))
    assert rows == [{'original_frame_index': '4020', 'original_pts_s': '135.115300000'}]
    with pytest.raises(FileExistsError):
        module.save_bookmarks(path, [])


def test_packaging_refuses_existing_directory_without_touching_human_files(tmp_path):
    module = importlib.import_module('tools.annotation.package_workflow')
    destination = tmp_path / 'existing'
    destination.mkdir()
    (destination / 'ground_truth.csv').write_text('human work', encoding='utf-8')
    with pytest.raises(FileExistsError):
        module.publish(destination, tmp_path / 'unused.csv')
    assert (destination / 'ground_truth.csv').read_text() == 'human work'
    assert list(destination.iterdir()) == [destination / 'ground_truth.csv']


def test_package_contains_only_blank_gt_and_prediction_free_pts_index(data):
    module = importlib.import_module('tools.annotation.package_workflow')
    index, _, folder = data
    destination = folder / 'new'
    module.publish(destination, index)
    with (destination / 'source_timestamps.csv').open(encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == ['frame_index', 'video_time_s']
        assert len(list(reader)) == 5
    assert list(csv.DictReader((destination / 'ground_truth_blank.csv').open())) == []
    assert not (destination / 'ground_truth.csv').exists()
