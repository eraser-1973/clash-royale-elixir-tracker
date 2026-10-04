"""Explicit schema-one codecs for Audit payloads; no Python object serialization."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from types import MappingProxyType
from uuid import UUID

from cr_elixir_tracker.application.session_facts import (
    CaptureGapEndedFact, CaptureGapStartedFact, SessionEndedFact,
    SessionStartedFact, WorkerFaultFact, CommandIntentFact, CommandCompletedFact,
    ReplayCheckpointFact,
)
from cr_elixir_tracker.domain.clock_facts import (
    ClockModelState, OcrObservationFact, TimeSyncDecisionFact,
    TimeSyncDisposition,
)
from cr_elixir_tracker.domain.ids import (
    ActionId, ClockDecisionId, ClockObservationId, DecisionId,
    DetectionId, EventId, SessionId,
)
from cr_elixir_tracker.domain.serialization import clock_state_from_dict, clock_state_to_dict
from cr_elixir_tracker.domain.timeline_facts import (
    DetectionDecisionFact, EventRestoredFact, EventWithdrawalFact,
    ManualEventAddedFact, RawDetectionFact, UserActionRevertedFact,
    UserCorrectionFact, UserReviewActionFact,
)
from cr_elixir_tracker.persistence.audit import canonical_json_bytes


def _freeze(value: object) -> object:
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            if type(key) is not str:
                raise TypeError("JSON object keys must be strings")
            result[key] = _freeze(item)
        return MappingProxyType(result)
    if type(value) in (tuple, list):
        return tuple(_freeze(item) for item in value)
    if value is None or type(value) in (bool, int, str):
        return value
    raise TypeError(f"unsupported audit JSON value: {type(value).__name__}")


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if type(value) in (tuple, list):
        return [_plain(item) for item in value]
    return value


def _object(value: object, expected: tuple[str, ...], name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a JSON object")
    if any(type(key) is not str for key in value):
        raise TypeError(f"{name} keys must be strings")
    missing = set(expected) - value.keys()
    if missing:
        raise ValueError(f"{name} missing required fields: {', '.join(sorted(missing))}")
    unknown = value.keys() - set(expected)
    if unknown:
        raise ValueError(f"{name} unknown fields: {', '.join(sorted(unknown))}")
    return value


def _integer(value: object) -> int:
    if type(value) is not int:
        raise TypeError("expected an exact integer")
    return value


def _boolean(value: object) -> bool:
    if type(value) is not bool:
        raise TypeError("expected a boolean")
    return value


def _text(value: object) -> str:
    if type(value) is not str:
        raise TypeError("expected a string")
    return value


def _optional(converter: Callable[[object], object]) -> Callable[[object], object]:
    return lambda value: None if value is None else converter(value)


def _id_encoder(kind: type) -> Callable[[object], str]:
    def encode(value: object) -> str:
        if type(value) is not kind or type(value.value) is not UUID:
            raise TypeError(f"expected {kind.__name__} containing an exact UUID")
        return str(value.value)
    return encode


def _id_decoder(kind: type) -> Callable[[object], object]:
    def decode(value: object) -> object:
        text = _text(value)
        try:
            parsed = UUID(text)
        except ValueError as exc:
            raise ValueError("expected a canonical UUID string") from exc
        if str(parsed) != text:
            raise ValueError("expected a canonical UUID string")
        return kind(parsed)
    return decode


def _uuid_encode(value: object) -> str:
    if type(value) is not UUID:
        raise TypeError("expected an exact UUID")
    return str(value)


def _uuid_decode(value: object) -> UUID:
    text = _text(value)
    try:
        parsed = UUID(text)
    except ValueError as exc:
        raise ValueError("expected a canonical UUID string") from exc
    if str(parsed) != text:
        raise ValueError("expected a canonical UUID string")
    return parsed


def _fraction_encode(value: object) -> dict[str, int]:
    if type(value) is not Fraction:
        raise TypeError("expected a Fraction")
    return {"numerator": value.numerator, "denominator": value.denominator}


def _fraction_decode(value: object) -> Fraction:
    data = _object(value, ("numerator", "denominator"), "fraction")
    numerator = _integer(data["numerator"])
    denominator = _integer(data["denominator"])
    if denominator <= 0:
        raise ValueError("fraction denominator must be positive")
    if Fraction(numerator, denominator).numerator != numerator or Fraction(numerator, denominator).denominator != denominator:
        raise ValueError("fraction must be reduced")
    return Fraction(numerator, denominator)


def _string_tuple_encode(value: object) -> list[str]:
    if type(value) is not tuple:
        raise TypeError("expected a tuple of strings")
    return [_text(item) for item in value]


def _string_tuple_decode(value: object) -> tuple[str, ...]:
    if type(value) not in (tuple, list):
        raise TypeError("expected an array of strings")
    return tuple(_text(item) for item in value)


def _uuid_tuple_encode(value: object) -> list[str]:
    if type(value) is not tuple:
        raise TypeError("expected UUID tuple")
    return [_uuid_encode(item) for item in value]


def _uuid_tuple_decode(value: object) -> tuple[UUID, ...]:
    if type(value) not in (list, tuple):
        raise TypeError("expected UUID array")
    return tuple(_uuid_decode(item) for item in value)


def _command_result_encode(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError("command result must be a JSON object")
    return _plain(_freeze(value))


def _command_result_decode(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError("command result must be a JSON object")
    return _freeze(value)


def _clock_encode(value: object) -> dict[str, object]:
    return clock_state_to_dict(value)


def _clock_decode(value: object) -> ClockModelState:
    if not isinstance(value, Mapping):
        raise TypeError("clock state must be a JSON object")
    return clock_state_from_dict(_plain(value))


def _segments_encode(value: object) -> list[dict[str, int]]:
    if type(value) is not tuple:
        raise TypeError("clock segments must be a tuple")
    return clock_state_to_dict(ClockModelState(value))["segments"]


def _segments_decode(value: object) -> tuple:
    return _clock_decode({"schema_version": 1, "segments": value}).segments


def _confidence_encode(value: object) -> dict[str, str]:
    if type(value) is int:
        return {"type": "int", "value": str(value)}
    if type(value) is float:
        return {"type": "float", "value": value.hex()}
    raise TypeError("OCR confidence must be an int or float")


def _confidence_decode(value: object) -> int | float:
    data = _object(value, ("type", "value"), "OCR confidence")
    kind = _text(data["type"])
    text = _text(data["value"])
    if kind == "int":
        try:
            result = int(text)
        except ValueError as exc:
            raise ValueError("invalid OCR integer confidence") from exc
        if str(result) != text:
            raise ValueError("non-canonical OCR integer confidence")
        return result
    if kind == "float":
        try:
            result = float.fromhex(text)
        except ValueError as exc:
            raise ValueError("invalid OCR float confidence") from exc
        if result.hex() != text:
            raise ValueError("non-canonical OCR float confidence")
        return result
    raise ValueError("unknown OCR confidence type")


def _disposition_encode(value: object) -> str:
    if type(value) is not TimeSyncDisposition:
        raise TypeError("expected a TimeSyncDisposition")
    return value.value


def _disposition_decode(value: object) -> TimeSyncDisposition:
    try:
        return TimeSyncDisposition(_text(value))
    except ValueError as exc:
        raise ValueError("unknown TimeSyncDisposition") from exc


def _refs_encode(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TypeError("config refs must be a mapping")
    return {_text(key): _text(item) for key, item in value.items()}


def _refs_decode(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TypeError("config refs must be a JSON object")
    return {_text(key): _text(item) for key, item in value.items()}


@dataclass(frozen=True, slots=True)
class EncodedPayload:
    record_type: str
    schema_version: int
    data: Mapping[str, object]

    def __post_init__(self) -> None:
        if type(self.record_type) is not str or not self.record_type:
            raise ValueError("record_type must be a non-empty string")
        if type(self.schema_version) is not int or self.schema_version <= 0:
            raise ValueError("schema_version must be positive")
        if not isinstance(self.data, Mapping):
            raise TypeError("data must be a JSON object")
        object.__setattr__(self, "data", _freeze(self.data))
        canonical_json_bytes(self.data)


# Every entry is declared here. No dataclass-field walk, import path, or base fact.
# A field pairs a JSON encoder and decoder; constructors remain concrete.
_Field = tuple[str, Callable[[object], object], Callable[[object], object]]


def _field(name: str, encode: Callable[[object], object],
           decode: Callable[[object], object] | None = None) -> _Field:
    return (name, encode, encode if decode is None else decode)


def _id_field(name: str, kind: type) -> _Field:
    return _field(name, _id_encoder(kind), _id_decoder(kind))


def _optional_id_field(name: str, kind: type) -> _Field:
    return _field(name, _optional(_id_encoder(kind)), _optional(_id_decoder(kind)))


def _encode_fields(payload: object, fields: tuple[_Field, ...]) -> dict[str, object]:
    return {name: encode(getattr(payload, name)) for name, encode, _ in fields}


def _decode_fields(data: Mapping[str, object], fields: tuple[_Field, ...],
                   name: str) -> dict[str, object]:
    source = _object(data, tuple(field[0] for field in fields), name)
    return {field: decode(source[field]) for field, _, decode in fields}


class AuditCodec:
    """Closed registry keyed by concrete type and (record type, schema version)."""

    def __init__(self) -> None:
        self._encoders: dict[type, tuple[str, int, Callable[[object], dict[str, object]]]] = {}
        self._decoders: dict[tuple[str, int], Callable[[Mapping[str, object]], object]] = {}

    def register(self, kind: type, fields: tuple[_Field, ...], *, version: int = 1) -> None:
        name = kind.__name__
        key = (name, version)
        if kind in self._encoders or key in self._decoders:
            raise ValueError("duplicate audit codec registration")
        self._encoders[kind] = (name, version, lambda payload: _encode_fields(payload, fields))
        self._decoders[key] = lambda data: kind(**_decode_fields(data, fields, name))

    def encode(self, payload: object) -> EncodedPayload:
        entry = self._encoders.get(type(payload))
        if entry is None:
            raise TypeError(f"unsupported payload type: {type(payload).__name__}")
        name, version, encode = entry
        return EncodedPayload(name, version, encode(payload))

    def decode(self, record_type: str, schema_version: int,
               data: Mapping[str, object]) -> object:
        decoder = self._decoders.get((record_type, schema_version))
        if decoder is None:
            raise ValueError(f"unsupported schema: {record_type!r} version {schema_version!r}")
        if not isinstance(data, Mapping):
            raise TypeError("payload data must be a JSON object")
        return decoder(data)


_CONTEXT = (
    _id_field("session_id", SessionId), _field("generation", _integer),
    _field("runtime_sequence", _integer),
)
_EVIDENCE = (
    _field("event_confidence", _fraction_encode, _fraction_decode),
    _field("card_confidence", _fraction_encode, _fraction_decode),
    _field("combined_confidence", _fraction_encode, _fraction_decode),
    _field("structural_valid", _boolean),
    _field("auto_blocking_warnings", _string_tuple_encode, _string_tuple_decode),
    _optional_id_field("duplicate_of_detection_id", DetectionId),
    _field("source_command_id", _optional(_text)),
)
_ACTION = _CONTEXT + (
    _id_field("action_id", ActionId), _field("occurred_monotonic_ns", _integer),
    _field("action_config_ref", _text), _field("source_command_id", _optional(_text)),
)
_LIFECYCLE = _CONTEXT + (_field("occurred_monotonic_ns", _integer),)


def build_default_codec() -> AuditCodec:
    codec = AuditCodec()
    codec.register(RawDetectionFact, _CONTEXT + _EVIDENCE + (
        _id_field("detection_id", DetectionId),
        _field("estimated_play_monotonic_ns", _integer),
        _field("emitted_monotonic_ns", _integer),
        _field("predicted_card_id", _optional(_text)),
        _field("vision_config_ref", _text), _field("clock_revision", _integer),
        _field("diagnostic_ref", _optional(_text)),
    ))
    codec.register(DetectionDecisionFact, _CONTEXT + _EVIDENCE + (
        _id_field("decision_id", DecisionId), _id_field("detection_id", DetectionId),
        _id_field("event_id", EventId), _field("decided_at_monotonic_ns", _integer),
        _field("route", _text), _field("policy_ref", _text),
        _field("auto_accept_threshold", _fraction_encode, _fraction_decode),
        _field("review_threshold", _fraction_encode, _fraction_decode),
    ))
    codec.register(UserReviewActionFact, _ACTION + (
        _id_field("event_id", EventId), _id_field("decision_id", DecisionId),
        _field("confirmed", _boolean),
    ))
    codec.register(UserCorrectionFact, _ACTION + (
        _id_field("event_id", EventId), _field("replacement_card_id", _optional(_text)),
        _field("corrected_match_time_ns", _optional(_integer)),
    ))
    codec.register(ManualEventAddedFact, _ACTION + (
        _id_field("event_id", EventId), _field("card_id", _text),
        _field("effective_match_time_ns", _integer),
    ))
    codec.register(EventWithdrawalFact, _ACTION + (_id_field("event_id", EventId),))
    codec.register(EventRestoredFact, _ACTION + (_id_field("event_id", EventId),))
    codec.register(UserActionRevertedFact, _ACTION + (_id_field("target_action_id", ActionId),))
    codec.register(OcrObservationFact, (
        _id_field("observation_id", ClockObservationId),
        _field("captured_monotonic_ns", _integer),
        _field("displayed_seconds", _optional(_integer)),
        _field("confidence", _confidence_encode, _confidence_decode),
        _field("phase_hint", _optional(_text)),
    ))
    codec.register(TimeSyncDecisionFact, (
        _id_field("decision_id", ClockDecisionId),
        _id_field("observation_id", ClockObservationId),
        _field("disposition", _disposition_encode, _disposition_decode),
        _field("reason", _text), _field("residual_ns", _integer),
        _field("requested_correction_ns", _integer),
        _field("applied_correction_ns", _integer),
        _field("previous_clock_revision", _integer),
        _field("resulting_clock_revision", _integer),
        _field("resulting_clock_state", _clock_encode, _clock_decode),
    ))
    codec.register(ClockModelState, (_field("segments", _segments_encode, _segments_decode),))
    codec.register(SessionStartedFact, _LIFECYCLE + (
        _field("started_at_monotonic_ns", _integer),
        _field("initial_clock_state", _clock_encode, _clock_decode),
        _field("initial_clock_revision", _integer),
        _field("frozen_config_bundle_ref", _text),
        _field("config_refs", _refs_encode, _refs_decode),
    ))
    codec.register(SessionEndedFact, _LIFECYCLE + (
        _field("audit_cutoff_runtime_sequence", _integer), _field("is_complete", _boolean),
        _field("capture_gap_count", _integer),
        _field("final_enqueued_runtime_sequence", _integer),
        _field("final_committed_runtime_sequence", _integer),
        _field("critical_backlog_count", _integer),
        _field("config_refs", _refs_encode, _refs_decode),
    ))
    codec.register(ReplayCheckpointFact, _LIFECYCLE + (
        _field("projected_through_runtime_sequence", _integer),
        _field("timeline_hash", _text), _field("clock_hash", _text),
        _field("timeline_revision", _integer),
        _field("checkpoint_schema_version", _integer),
    ))
    codec.register(CaptureGapStartedFact, _LIFECYCLE + (
        _field("gap_id", _uuid_encode, _uuid_decode),
        _field("component", _text), _field("reason_code", _text),
    ))
    codec.register(CaptureGapEndedFact, _LIFECYCLE + (
        _field("gap_id", _uuid_encode, _uuid_decode), _field("component", _text),
    ))
    codec.register(WorkerFaultFact, _LIFECYCLE + (
        _field("fault_id", _uuid_encode, _uuid_decode), _field("component", _text),
        _field("reason_code", _text), _field("recoverable", _boolean),
        _field("diagnostic_ref", _optional(_text)),
    ))
    codec.register(CommandIntentFact, _LIFECYCLE + (
        _field("command_id", _text), _field("correlation_id", _uuid_encode, _uuid_decode),
        _field("expected_generated_record_ids", _uuid_tuple_encode, _uuid_tuple_decode),
    ))
    codec.register(CommandCompletedFact, _LIFECYCLE + (
        _field("command_id", _text), _field("correlation_id", _uuid_encode, _uuid_decode),
        _field("generated_record_ids", _uuid_tuple_encode, _uuid_tuple_decode),
        _field("result", _command_result_encode, _command_result_decode),
    ))
    return codec
