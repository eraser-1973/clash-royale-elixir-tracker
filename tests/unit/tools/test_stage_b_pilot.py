"""Offline matching must obey the frozen protocol, not candidate density."""
import importlib


def module():
    return importlib.import_module('tools.vision.stage_b_pilot')


def test_decimal_microsecond_rounding_is_half_up():
    assert module().us('1.0000005') == 1000001
    assert module().us('-0.0000005') == -1


def test_matching_maximizes_cardinality_before_minimizing_error():
    gt = [('a', 0), ('b', 400000)]
    predictions = [('x', 200000), ('y', -250000)]
    assert module().match(gt, predictions) == {'a': 'y', 'b': 'x'}


def test_matching_cost_then_lexicographic_tie_and_closed_boundary():
    assert module().match([('a', 0)], [('z', -300000), ('b', 300000)]) == {'a': 'b'}
    assert module().match([('a', 0)], [('x', 300001)]) == {}
    assert module().match([('a', 0)], [('z', 299999), ('b', 300000)]) == {'a': 'z'}


def test_one_prediction_cannot_cover_two_gt():
    assert module().match([('a', 0), ('b', 100000)], [('x', 50000)]) == {'a': 'x'}


def test_lifecycle_deduplicates_notifications_not_physical_objects():
    rows = [dict(candidate_id='x', first_seen_video_time_s='140', candidate_state=s,
                 reason_diagnostics='{"reason":"presence"}', bounding_box='[1,2,3,4]',
                 finalized_video_time_s='140.1' if s=='FINALIZED' else '', card_id='UNKNOWN')
            for s in ('ACCUMULATING', 'ACCUMULATING', 'FINALIZED', 'SUPPRESSED')]
    result = module().aggregate(rows)
    assert len(result) == 1
    assert result['x']['terminal'] == 'FINALIZED'
    assert result['x']['admission'] == 'TRACKED'


def test_capacity_rejection_is_not_a_cancelled_event():
    row = dict(candidate_id='c', first_seen_video_time_s='140', candidate_state='SUPPRESSED',
               reason_diagnostics='{"reason":"capacity"}', bounding_box='[1,2,3,4]',
               finalized_video_time_s='', card_id='UNKNOWN')
    result = module().aggregate([row])['c']
    assert result['admission'] == 'CAPACITY_REJECTED'
    assert result['terminal'] is None


def test_protocol_boundary_unresolved_is_not_false_positive():
    assert module().prediction_class(135300000, False) == 'BOUNDARY_UNRESOLVED'
    assert module().prediction_class(184700000, False) == 'BOUNDARY_UNRESOLVED'
    assert module().prediction_class(140000000, False) == 'UNMATCHED_FP'
    assert module().prediction_class(140000000, True) == 'TEMPORAL_EXCESS_PER_PROTOCOL'
