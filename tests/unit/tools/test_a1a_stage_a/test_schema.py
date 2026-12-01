import importlib
import json
from pathlib import Path

import pytest


def record_data(**changes):
    value = dict(schema_version=1, schema_ref="a1a-structural-v1",
                 measurement_id="M01", measurement_stage="A",
                 evidence_kind="SYNTHETIC_STRUCTURAL_TEST", input_kind="STRUCTURED",
                 execution_status="PREPARATION", missing_reason=None,
                 run_id="unit-synthetic", source_revision="a" * 40,
                 configuration_hash="b" * 64, fixture_hash="c" * 64,
                 record_sequence=0, record_type="SUMMARY", source_references=[],
                 memory_ownership=None, payload={"text": "亡灵\n\"quoted\""})
    return value | changes


def test_schema_accepts_explicit_metadata_and_detaches_payload():
    models = importlib.import_module("tools.a1a_stage_a.models")
    value = record_data()
    record = models.Record.from_mapping(value)
    value["payload"]["text"] = "changed"
    assert record.payload["text"] == '亡灵\n"quoted"'
    assert record.evidence_kind.value == "SYNTHETIC_STRUCTURAL_TEST"


@pytest.mark.parametrize("change", [
    {"schema_version": 2}, {"schema_version": True}, {"schema_ref": "production"},
    {"measurement_stage": "C"}, {"record_sequence": 0.0},
    {"evidence_kind": "ACTUAL_IMPLEMENTATION_MEASUREMENT"},
    {"configuration_hash": "bad"}, {"source_revision": "short"},
    {"run_id": ""}, {"record_type": "PLAY"},
    {"measurement_id": "M07", "record_type": "LEDGER_MODEL"},
    {"evidence_kind": "BLOCKED", "missing_reason": None},
    {"payload": {"timestamp_ns": 1.2}},
])
def test_schema_rejects_invalid_values(change):
    models = importlib.import_module("tools.a1a_stage_a.models")
    with pytest.raises((ValueError, TypeError)):
        models.Record.from_mapping(record_data(**change))


def test_missing_and_unknown_fields_rejected():
    models = importlib.import_module("tools.a1a_stage_a.models")
    for value in [record_data() | {"extra": 1}, {k: v for k, v in record_data().items()
                                               if k != "fixture_hash"}]:
        with pytest.raises((ValueError, TypeError)):
            models.Record.from_mapping(value)


def test_json_schema_declares_required_fields_and_evidence_kinds():
    p = Path("tools/a1a_stage_a/schema/a1a-structural-v1.schema.json")
    assert p.is_file(), "independent schema is not implemented"
    schema = json.loads(p.read_text(encoding="utf-8"))
    assert set(schema["required"]) == set(record_data())
    assert schema["additionalProperties"] is False
    assert "BASELINE_ONLY" in schema["properties"]["evidence_kind"]["enum"]
    assert "ACTUAL_IMPLEMENTATION_MEASUREMENT" not in schema["properties"]["evidence_kind"]["enum"]
