"""Deterministic external UTF-8 JSONL, never a production Audit codec."""
from collections.abc import Mapping
from dataclasses import fields
import json
from pathlib import Path

from .models import Record, EvidenceKind

SERIALIZER_VERSION = "a1a-jsonl-v1"


def plain(value):
    if type(value) is Record:
        return {f.name: plain(getattr(value, f.name)) for f in fields(Record)}
    if type(value) is EvidenceKind:
        return value.value
    if value is None or type(value) in (str, int, bool):
        return value
    if isinstance(value, Mapping):
        if any(type(k) is not str for k in value):
            raise TypeError("JSON object keys must be exact strings")
        return {k: plain(v) for k, v in value.items()}
    if type(value) in (list, tuple):
        return [plain(v) for v in value]
    raise TypeError("unregistered object/enum/dataclass or float")


def payload(value):
    value = plain(value)
    if type(value) is not dict:
        raise TypeError("each JSONL record must be an object")
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def line(value):
    return payload(value) + b"\n"


def write_jsonl(path, records):
    """Explicit caller action only; exclusive output, no retained record list."""
    path = Path(path)
    body_bytes = framing = 0
    with path.open("xb") as stream:
        for record in records:
            encoded = payload(record)
            stream.write(encoded)
            stream.write(b"\n")
            body_bytes += len(encoded)
            framing += 1
    actual = path.stat().st_size
    if actual != body_bytes + framing:
        raise OSError("independent file-size parity failed")
    return dict(payload_bytes=body_bytes, framing_bytes=framing,
                serialized_bytes=body_bytes + framing, file_bytes=actual,
                serializer_version=SERIALIZER_VERSION)
