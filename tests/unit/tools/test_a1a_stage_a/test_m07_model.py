import importlib

import pytest


def test_exact_noncontiguous_and_covering_are_explicit_alternatives():
    m = importlib.import_module("tools.a1a_stage_a.m07_model")
    a = m.Gap("DETAIL", "evicted", ((1, 2), (5, 5)), 3, "shared")
    b = m.Gap("SUMMARY", "oversized", ((8, 10),), 3, "shared")
    exact = m.representation((a, b), "EXACT")
    cover = m.representation((a, b), "COVERING")
    assert exact["evidence_kind"] == cover["evidence_kind"] == "MODEL_ONLY"
    assert exact["gaps"][0]["ranges"] == [[1, 2], [5, 5]]
    assert cover["gaps"][0]["ranges"] == [[1, 5]]
    assert cover["gaps"][0]["dropped_record_count"] == 3
    assert cover["gaps"][0]["exact_ranges_unavailable"] is True
    assert exact["gaps"][1]["stream"] == "SUMMARY"
    assert exact["gaps"][1]["reason"] == "oversized"
    assert exact["policies"] == dict(merge=None, overflow=None, eviction=None, capacity=None)
    assert exact["counter_representation"] == "PYTHON_INT_UNBOUNDED_MODEL_NOT_FIXED_BYTES"


def test_ledger_model_rejects_claiming_actual_measurement_or_malformed_ranges():
    m = importlib.import_module("tools.a1a_stage_a.m07_model")
    with pytest.raises(ValueError):
        m.representation((), "EXACT", evidence_kind="BASELINE_ONLY")
    for ranges, count in [(((2, 1),), 1), (((1, 2), (2, 3)), 4), (((1, 2),), 1)]:
        with pytest.raises((ValueError, TypeError)):
            m.Gap("DETAIL", "reason", ranges, count, "ref")
