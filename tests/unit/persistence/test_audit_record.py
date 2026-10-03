from dataclasses import FrozenInstanceError, replace
from uuid import UUID

import pytest

from cr_elixir_tracker.domain.ids import SessionId
from cr_elixir_tracker.persistence.audit import AuditRecord, canonical_json_bytes


SESSION_ID = SessionId.parse("2f1d8bb7-6fc1-44f5-a438-f6d3078f6818")
RECORD_ID = UUID("aa111111-1111-4111-8111-111111111111")
CAUSATION_ID = UUID("bb222222-2222-4222-8222-222222222222")
CORRELATION_ID = UUID("cc333333-3333-4333-8333-333333333333")


def make_record(**changes):
    values = {
        "record_type": "ManualEventAddedFact",
        "session_id": SESSION_ID,
        "generation": 2,
        "runtime_sequence": 7,
        "occurred_monotonic_ns": 100,
        "payload_schema_version": 1,
        "payload": {"card_id": "骑士", "evidence": [True, None, {"count": 2}]},
        "config_refs": {"rules": "sha256:abc", "cards": "sha256:def"},
        "source_command_id": "command-7",
        "causation_record_id": CAUSATION_ID,
        "correlation_id": CORRELATION_ID,
        "producer": "runtime-coordinator",
        "record_id": RECORD_ID,
        "recorded_at_monotonic_ns": 120,
        "recorded_at_utc": "2026-09-17T12:00:00Z",
    }
    values.update(changes)
    return AuditRecord.create(**values)


def test_checksum_detects_payload_and_result_affecting_metadata_tampering():
    original = make_record()
    assert original.verify_checksum()

    for change in (
        {"payload": {"card_id": "弓箭手"}},
        {"config_refs": {"rules": "sha256:changed"}},
        {"payload_schema_version": 2},
        {"runtime_sequence": 8},
        {"source_command_id": "another-command"},
        {"causation_record_id": RECORD_ID},
        {"correlation_id": RECORD_ID},
        {"producer": "another-producer"},
    ):
        assert not replace(original, **change).verify_checksum(), change


def test_checksum_is_deterministic_across_mapping_order_and_recording_metadata():
    first = make_record(payload={"é": [1, {"b": 2, "a": 3}], "a": 0})
    second = make_record(
        payload={"a": 0, "é": [1, {"a": 3, "b": 2}]},
        config_refs={"cards": "sha256:def", "rules": "sha256:abc"},
        record_id=UUID("dd444444-4444-4444-8444-444444444444"),
        recorded_at_monotonic_ns=999,
        recorded_at_utc="2026-09-18T01:00:00+00:00",
    )
    assert first.checksum == second.checksum
    assert first.verify_checksum() and second.verify_checksum()
    assert canonical_json_bytes({"é": [1, {"b": 2, "a": 3}], "a": 0}) == (
        '{"a":0,"é":[1,{"a":3,"b":2}]}'.encode("utf-8")
    )


def test_payload_is_an_immutable_snapshot_even_when_input_is_mutated():
    payload = {"nested": [{"ids": [1, 2]}]}
    refs = {"rules": "sha256:abc"}
    record = make_record(payload=payload, config_refs=refs)
    checksum = record.checksum
    payload["nested"][0]["ids"].append(3)
    refs["rules"] = "sha256:changed"

    assert record.payload["nested"][0]["ids"] == (1, 2)
    assert record.config_refs["rules"] == "sha256:abc"
    assert record.verify_checksum() and record.checksum == checksum
    with pytest.raises(TypeError):
        record.payload["nested"][0]["ids"][0] = 9
    with pytest.raises(TypeError):
        record.config_refs["rules"] = "changed"
    with pytest.raises(FrozenInstanceError):
        record.runtime_sequence = 8


@pytest.mark.parametrize("value", [1.0, float("nan"), float("inf")])
def test_nested_float_is_rejected(value):
    with pytest.raises(TypeError, match="float"):
        make_record(payload={"nested": [{"confidence": value}]})


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"session_id": "2f1d8bb7-6fc1-44f5-a438-f6d3078f6818"}, "SessionId"),
        ({"session_id": SessionId("wrong")}, "UUID"),
        ({"record_id": str(RECORD_ID)}, "UUID"),
        ({"causation_record_id": str(CAUSATION_ID)}, "UUID"),
        ({"correlation_id": str(CORRELATION_ID)}, "UUID"),
        ({"generation": True}, "integer"),
        ({"runtime_sequence": 0}, "positive"),
        ({"occurred_monotonic_ns": -1}, "non-negative"),
        ({"recorded_at_monotonic_ns": 1.5}, "integer"),
        ({"payload_schema_version": 0}, "positive"),
        ({"source_command_id": " "}, "non-empty"),
        ({"config_refs": {"rules": 1}}, "string"),
        ({"recorded_at_utc": "2026-09-17T12:00:00+02:00"}, "UTC"),
    ],
)
def test_invalid_envelope_is_rejected(change, message):
    with pytest.raises((TypeError, ValueError), match=message):
        make_record(**change)


def test_create_supplies_recording_metadata_at_boundary():
    record = make_record(
        record_id=None,
        recorded_at_monotonic_ns=None,
        recorded_at_utc=None,
    )
    assert type(record.record_id) is UUID
    assert type(record.recorded_at_monotonic_ns) is int
    assert record.recorded_at_utc.endswith("Z")
    assert record.verify_checksum()
