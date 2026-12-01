import importlib
from dataclasses import dataclass
from enum import Enum
import json

import pytest


def test_utf8_jsonl_has_independent_literal_byte_counts(tmp_path):
    s = importlib.import_module("tools.a1a_stage_a.serializer")
    a = {"z": "亡灵", "a": "\n\""}
    payload = b'{"a":"\\n\\\"","z":"\xe4\xba\xa1\xe7\x81\xb5"}'
    assert s.payload(a) == payload
    assert s.line(a) == payload + b"\n"
    assert s.payload(dict(reversed(list(a.items())))) == payload
    assert not s.line(a).startswith(b"\xef\xbb\xbf")
    p = tmp_path / "synthetic.jsonl"
    result = s.write_jsonl(p, [a, {}])
    assert p.read_bytes() == payload + b"\n{}\n"
    assert result["file_bytes"] == len(payload) + 4
    assert result["framing_bytes"] == 2
    with pytest.raises(FileExistsError):
        s.write_jsonl(p, [{}])


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"),
                                      1.0, object(), {1: "key"}, {"x": {1, 2}}])
def test_serializer_rejects_lossy_or_unsupported_values(bad):
    s = importlib.import_module("tools.a1a_stage_a.serializer")
    with pytest.raises((TypeError, ValueError)):
        s.payload({"bad": bad})


def test_serializer_rejects_unregistered_dataclass_and_enum():
    s = importlib.import_module("tools.a1a_stage_a.serializer")
    @dataclass
    class Foreign:
        value: int
    class ForeignEnum(Enum):
        VALUE = "hidden"
    for value in [Foreign(1), ForeignEnum.VALUE]:
        with pytest.raises(TypeError):
            s.payload({"x": value})


def test_primitive_jsonl_round_trip(tmp_path):
    s = importlib.import_module("tools.a1a_stage_a.serializer")
    values = [{"optional": None, "refs": ["shared", "shared"]},
              {"long": "中\\\"\n" * 1000}]
    p = tmp_path / "structural.jsonl"
    summary = s.write_jsonl(p, iter(values))
    assert [json.loads(x) for x in p.read_bytes().splitlines()] == values
    assert summary["file_bytes"] == p.stat().st_size
    assert summary["payload_bytes"] + summary["framing_bytes"] == summary["file_bytes"]


def test_registered_record_and_evidence_enum_are_serialized_explicitly():
    models = importlib.import_module("tools.a1a_stage_a.models")
    s = importlib.import_module("tools.a1a_stage_a.serializer")
    assert s.payload({"kind": models.EvidenceKind.MODEL_ONLY}) == b'{"kind":"MODEL_ONLY"}'
