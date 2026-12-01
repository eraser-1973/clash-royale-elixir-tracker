"""Independent immutable structural records, never production Vision DTOs."""
from collections.abc import Mapping
from dataclasses import dataclass, fields
from enum import Enum
import re
from types import MappingProxyType


class EvidenceKind(Enum):
    SYNTHETIC_STRUCTURAL_TEST = "SYNTHETIC_STRUCTURAL_TEST"
    MODEL_ONLY = "MODEL_ONLY"
    BASELINE_ONLY = "BASELINE_ONLY"
    NOT_EVALUATED = "NOT_EVALUATED"
    BLOCKED = "BLOCKED"


def integer(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} needs an exact integer >= {minimum}")
    return value


def text(value, name):
    if type(value) is not str or not value.strip():
        raise ValueError(f"{name} needs nonempty text")
    return value


def digest(value, length=64):
    if type(value) is not str or re.fullmatch(f"[0-9a-f]{{{length}}}", value) is None:
        raise ValueError(f"expected lowercase {length}-digit hash")
    return value


def freeze(value):
    if value is None or type(value) in (str, int, bool):
        return value
    if isinstance(value, Mapping):
        if any(type(k) is not str for k in value):
            raise TypeError("JSON keys must be exact strings")
        return MappingProxyType({k: freeze(v) for k, v in value.items()})
    if type(value) in (tuple, list):
        return tuple(freeze(v) for v in value)
    raise TypeError("unsupported structural value; floats/implicit conversions forbidden")


@dataclass(frozen=True, slots=True)
class Record:
    schema_version: int
    schema_ref: str
    measurement_id: str
    measurement_stage: str
    evidence_kind: EvidenceKind
    input_kind: str
    execution_status: str
    missing_reason: str | None
    run_id: str
    source_revision: str
    configuration_hash: str
    fixture_hash: str
    record_sequence: int
    record_type: str
    source_references: tuple
    memory_ownership: Mapping | None
    payload: Mapping

    def __post_init__(self):
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("unsupported schema version")
        if self.schema_ref != "a1a-structural-v1" or self.measurement_stage != "A":
            raise ValueError("only independent Stage A schema supported")
        if not isinstance(self.evidence_kind, EvidenceKind):
            raise ValueError("explicit EvidenceKind required")
        if self.measurement_id not in ("M01", "M02", "M03-A", "M07", "M10"):
            raise ValueError("measurement outside Stage A subset")
        if self.input_kind not in ("STRUCTURED", "SYNTHETIC", "REAL_FOOTAGE"):
            raise ValueError("invalid input kind")
        if self.execution_status not in ("PREPARATION", "COMPLETE", "INCOMPLETE", "BLOCKED", "NOT_EVALUATED"):
            raise ValueError("invalid execution status")
        text(self.run_id, "run_id")
        digest(self.source_revision, 40)
        digest(self.configuration_hash)
        digest(self.fixture_hash)
        integer(self.record_sequence, "record_sequence")
        if self.record_type not in ("SUMMARY", "DETAIL", "LEDGER_MODEL", "MEMORY_SAMPLE"):
            raise ValueError("unknown record type")
        if self.measurement_id == "M07" or self.record_type == "LEDGER_MODEL":
            if self.evidence_kind is not EvidenceKind.MODEL_ONLY:
                raise ValueError("Ledger representation must be MODEL_ONLY")
        if self.record_type == "MEMORY_SAMPLE" and self.evidence_kind is not EvidenceKind.BASELINE_ONLY:
            raise ValueError("actual memory samples are M03-A BASELINE_ONLY")
        if self.evidence_kind is EvidenceKind.BASELINE_ONLY and self.measurement_id != "M03-A":
            raise ValueError("baseline memory belongs only to M03-A")
        if self.evidence_kind in (EvidenceKind.NOT_EVALUATED, EvidenceKind.BLOCKED) or self.execution_status in ("INCOMPLETE", "BLOCKED", "NOT_EVALUATED"):
            text(self.missing_reason, "missing_reason")
        elif self.missing_reason is not None:
            text(self.missing_reason, "missing_reason")
        if not isinstance(self.payload, Mapping):
            raise TypeError("payload needs an explicit object")
        if self.memory_ownership is not None and not isinstance(self.memory_ownership, Mapping):
            raise TypeError("memory ownership needs object or null")
        if type(self.source_references) not in (list, tuple):
            raise TypeError("source references need a sequence")
        for ref in self.source_references:
            if not isinstance(ref, Mapping) or set(ref) != {"path", "sha256", "byte_size"}:
                raise ValueError("source reference needs path/hash/byte_size")
            text(ref["path"], "source path")
            digest(ref["sha256"])
            integer(ref["byte_size"], "source byte size")
        for key in ("payload", "memory_ownership", "source_references"):
            object.__setattr__(self, key, freeze(getattr(self, key)))

    @classmethod
    def from_mapping(cls, value):
        if not isinstance(value, Mapping) or set(value) != {f.name for f in fields(cls)}:
            raise ValueError("missing or unknown record fields")
        data = dict(value)
        data["evidence_kind"] = EvidenceKind(data["evidence_kind"])
        return cls(**data)
