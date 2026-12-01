import importlib

import pytest


def buckets():
    return dict(raw_components=10, occupied_filtered=1, prequalification_rejected=2,
                qualified_components=6, explicit_unclassified_prequalification=1,
                prior_presence_filtered=1, released_region_suppressed=1,
                capacity_rejected=1, admitted_new=1, other_qualified_rejected=1,
                explicit_unclassified_qualified=1)


def test_both_equations_and_explicit_unclassified_are_checked():
    m = importlib.import_module("tools.a1a_stage_a.m01_m02")
    assert m.check_components(buckets())["status"] == "COMPLETE"
    for key in ["occupied_filtered", "capacity_rejected"]:
        assert m.check_components(buckets() | {key: 9})["status"] == "INCONSISTENT"


def test_missing_counts_remain_unknown_not_zero():
    m = importlib.import_module("tools.a1a_stage_a.m01_m02")
    data = buckets()
    del data["occupied_filtered"]
    result = m.check_components(data)
    assert result["status"] == "INCOMPLETE"
    assert result["counts"]["occupied_filtered"] is None
    with pytest.raises((TypeError, ValueError)):
        m.check_components(buckets() | {"raw_components": True})


def test_structural_entities_and_record_streams_are_separate():
    m = importlib.import_module("tools.a1a_stage_a.m01_m02")
    result = m.count_items([("component", "SUMMARY"), ("proposal", "DETAIL"),
                            ("track", "DETAIL"), ("notification", "DETAIL")])
    assert result["evidence_kind"] == "SYNTHETIC_STRUCTURAL_TEST"
    assert result["entity_counts"] == dict(component=1, proposal=1, track=1, notification=1)
    assert result["stream_counts"] == dict(SUMMARY=1, DETAIL=3)
    with pytest.raises(ValueError):
        m.count_items([("actual_play", "SUMMARY")])


def test_m02_sizes_multiple_typed_records_and_shared_refs(tmp_path):
    m = importlib.import_module("tools.a1a_stage_a.m01_m02")
    records = [{"record_sequence": 1, "record_type": "SUMMARY", "ref": "same", "text": "亡灵",
                "evidence_kind": "SYNTHETIC_STRUCTURAL_TEST", "input_kind": "STRUCTURED"},
               {"record_sequence": 2, "record_type": "DETAIL", "ref": "same", "optional": None,
                "evidence_kind": "SYNTHETIC_STRUCTURAL_TEST", "input_kind": "STRUCTURED"}]
    p = tmp_path / "raw_record_sizes.csv"
    rows, total = m.analyze_sizes(records, p, run_id='explicit-unit', schema_version=1)
    assert [r["record_type"] for r in rows] == ["SUMMARY", "DETAIL"]
    assert all(r["framing_bytes"] == 1 for r in rows)
    assert all(r["serializer_version"] == "a1a-jsonl-v1" for r in rows)
    assert total["csv_evidence_file_bytes"] == p.stat().st_size
    assert total["serialized_bytes"] == sum(r["serialized_bytes"] for r in rows)
    assert total["evidence_kind"] == "SYNTHETIC_STRUCTURAL_TEST"


def test_generator_emits_only_explicit_synthetic_records():
    m = importlib.import_module("tools.a1a_stage_a.m01_m02")
    records = list(m.structural_inputs([("component", "SUMMARY"), ("notification", "DETAIL")]))
    assert records == [dict(entity_kind="component", record_type="SUMMARY", record_sequence=0,
                            evidence_kind="SYNTHETIC_STRUCTURAL_TEST"),
                       dict(entity_kind="notification", record_type="DETAIL", record_sequence=1,
                            evidence_kind="SYNTHETIC_STRUCTURAL_TEST")]
    with pytest.raises(ValueError):
        list(m.structural_inputs([("physical_play", "DETAIL")]))
