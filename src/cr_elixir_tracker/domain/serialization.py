"""Explicit schema-one Clock snapshots and the small domain Golden fixture.

The Golden reader is a composition boundary, not a persistence Audit codec.
It restores recorded facts and Clock state; it never reruns decision policies.
"""

from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
from pathlib import Path
from types import MappingProxyType

from cr_elixir_tracker.domain.cards import CardCatalog, CardDefinition, CardType
from cr_elixir_tracker.domain.clock_facts import ClockModelState, ClockSegment
from cr_elixir_tracker.domain.elixir import ConsistencyStatus, ElixirDiagnostic
from cr_elixir_tracker.domain.ids import ActionId, DecisionId, DetectionId, EventId, SessionId
from cr_elixir_tracker.domain.rules import GameRuleSet, MatchPhase, RegenerationModel
from cr_elixir_tracker.domain.time_values import RationalRate
from cr_elixir_tracker.domain.timeline import EffectivePlayEvent, TimelineFact, TimelineRecordRef
from cr_elixir_tracker.domain.timeline_facts import (
    DetectionDecisionFact, EventRestoredFact, EventWithdrawalFact,
    ManualEventAddedFact, RawDetectionFact, UserActionRevertedFact,
    UserCorrectionFact, UserReviewActionFact,
)


CLOCK_STATE_SCHEMA_VERSION = 1
_CLOCK_STATE_FIELDS = frozenset({"schema_version", "segments"})
_SEGMENT_FIELDS = frozenset({
    "monotonic_anchor_ns",
    "match_anchor_ns",
    "rate_numerator",
    "rate_denominator",
})


def clock_state_to_dict(state: ClockModelState) -> dict[str, object]:
    """Return the complete, ordered schema-one representation of a clock state."""
    if not isinstance(state, ClockModelState):
        raise TypeError("state must be a ClockModelState")
    return {
        "schema_version": CLOCK_STATE_SCHEMA_VERSION,
        "segments": [
            {
                "monotonic_anchor_ns": segment.monotonic_anchor_ns,
                "match_anchor_ns": segment.match_anchor_ns,
                "rate_numerator": segment.rate_numerator,
                "rate_denominator": segment.rate_denominator,
            }
            for segment in state.segments
        ],
    }


def clock_state_from_dict(data: dict[str, object]) -> ClockModelState:
    """Restore a clock state only from the known schema-one JSON structure."""
    if type(data) is not dict:
        raise TypeError("clock state must be a dictionary")
    _require_exact_fields(data, _CLOCK_STATE_FIELDS, "clock state")
    schema_version = data["schema_version"]
    if type(schema_version) is not int or schema_version != CLOCK_STATE_SCHEMA_VERSION:
        raise ValueError(f"unsupported schema_version: {schema_version!r}")
    serialized_segments = data["segments"]
    if type(serialized_segments) is not list:
        raise TypeError("segments must be an array")

    segments = []
    for index, serialized_segment in enumerate(serialized_segments):
        if type(serialized_segment) is not dict:
            raise TypeError(f"segments[{index}] must be a dictionary")
        _require_exact_fields(serialized_segment, _SEGMENT_FIELDS, f"segments[{index}]")
        values = []
        for field in (
            "monotonic_anchor_ns",
            "match_anchor_ns",
            "rate_numerator",
            "rate_denominator",
        ):
            value = serialized_segment[field]
            if type(value) is not int:
                raise TypeError(f"segments[{index}].{field} must be an integer")
            values.append(value)
        segments.append(ClockSegment(*values))
    return ClockModelState(tuple(segments))


def canonical_clock_hash(state: ClockModelState) -> str:
    """Hash the sorted, compact UTF-8 schema-one JSON clock representation."""
    body = json.dumps(
        clock_state_to_dict(state),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def _require_exact_fields(
    data: dict[str, object], expected: frozenset[str], context: str
) -> None:
    missing = expected.difference(data)
    if missing:
        raise ValueError(f"{context} is missing required fields: {', '.join(sorted(missing))}")
    unknown = set(data).difference(expected)
    if unknown:
        raise ValueError(f"{context} has unknown fields: {', '.join(sorted(unknown))}")


__all__ = [
    "canonical_clock_hash",
    "clock_state_from_dict",
    "clock_state_to_dict",
    "DomainGoldenCase",
    "DomainGoldenExpected",
    "load_domain_golden",
]


@dataclass(frozen=True, slots=True)
class DomainGoldenExpected:
    effective_events: tuple[EffectivePlayEvent, ...]
    revision: int
    timeline_hash: str
    raw_elixir: str
    display_elixir: str
    consistency_status: ConsistencyStatus
    is_complete: bool
    diagnostics: tuple[ElixirDiagnostic, ...]


@dataclass(frozen=True, slots=True)
class DomainGoldenCase:
    records: tuple[TimelineFact, ...]
    clock_model: ClockModelState
    cards: CardCatalog
    rules: GameRuleSet
    cutoff_runtime_sequence: int
    query_time_ns: int
    expected: DomainGoldenExpected


def _object(value: object, fields: str, context: str) -> dict:
    if type(value) is not dict:
        raise TypeError(f"{context} must be a dictionary")
    _require_exact_fields(value, frozenset(fields.split()), context)
    return value


def _array(value: object) -> list:
    if type(value) is not list:
        raise TypeError("expected an array")
    return value


def _integer(value: object) -> int:
    if type(value) is not int:
        raise TypeError("expected an exact integer")
    return value


def _nonnegative(value: object) -> int:
    value = _integer(value)
    if value < 0:
        raise ValueError("expected a non-negative integer")
    return value


def _text(value: object) -> str:
    if type(value) is not str:
        raise TypeError("expected a string")
    if not value.strip():
        raise ValueError("expected a non-empty string")
    return value


def _boolean(value: object) -> bool:
    if type(value) is not bool:
        raise TypeError("expected a boolean")
    return value


def _optional(value, decode):
    return None if value is None else decode(value)


def _fraction(value: object) -> Fraction:
    data = _object(value, "numerator denominator", "fraction")
    numerator = _integer(data["numerator"])
    denominator = _integer(data["denominator"])
    if denominator <= 0:
        raise ValueError("fraction denominator must be positive")
    return Fraction(numerator, denominator)


def _confidence(value: object) -> Fraction:
    fraction = _fraction(value)
    if not 0 <= fraction <= 1:
        raise ValueError("confidence must be in [0, 1]")
    return fraction


def _fraction_string(value: object) -> str:
    value = _text(value)
    try:
        fraction = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError("expected a canonical Fraction string") from error
    if str(fraction) != value:
        raise ValueError("expected a canonical Fraction string")
    return value


def _choice(value: object, choices: tuple[str, ...]) -> str:
    value = _text(value)
    if value not in choices:
        raise ValueError(f"unknown value: {value!r}")
    return value


def _id(value: object, kind):
    return kind.parse(_text(value))


_FACT_TAGS = (
    "RawDetectionFact", "DetectionDecisionFact", "UserReviewActionFact",
    "UserCorrectionFact", "ManualEventAddedFact", "EventWithdrawalFact",
    "EventRestoredFact", "UserActionRevertedFact",
)
_RECORD_FIELDS = "fact_type session_id generation runtime_sequence "
_EVIDENCE_FIELDS = (
    "event_confidence card_confidence combined_confidence structural_valid "
    "auto_blocking_warnings duplicate_of_detection_id source_command_id "
)
_ACTION_FIELDS = (
    _RECORD_FIELDS + "action_id occurred_monotonic_ns action_config_ref source_command_id "
)


def _evidence(data: dict) -> dict:
    return {
        "event_confidence": _confidence(data["event_confidence"]),
        "card_confidence": _confidence(data["card_confidence"]),
        "combined_confidence": _confidence(data["combined_confidence"]),
        "structural_valid": _boolean(data["structural_valid"]),
        "auto_blocking_warnings": tuple(_text(item) for item in _array(data["auto_blocking_warnings"])),
        "duplicate_of_detection_id": _optional(data["duplicate_of_detection_id"], lambda value: _id(value, DetectionId)),
        "source_command_id": _optional(data["source_command_id"], _text),
    }


def _fact(value: object) -> TimelineFact:
    if type(value) is not dict:
        raise TypeError("fact must be a dictionary")
    if "fact_type" not in value:
        raise ValueError("fact is missing required fields: fact_type")
    tag = _choice(value["fact_type"], _FACT_TAGS)
    # Exact field sets are explicit, including nullable/defaulted Domain fields.
    match tag:
        case "RawDetectionFact":
            fields = (_RECORD_FIELDS + _EVIDENCE_FIELDS + "detection_id "
                      "estimated_play_monotonic_ns emitted_monotonic_ns "
                      "predicted_card_id vision_config_ref clock_revision diagnostic_ref")
        case "DetectionDecisionFact":
            fields = (_RECORD_FIELDS + _EVIDENCE_FIELDS + "decision_id detection_id "
                      "event_id decided_at_monotonic_ns route policy_ref "
                      "auto_accept_threshold review_threshold")
        case "UserReviewActionFact":
            fields = _ACTION_FIELDS + "event_id decision_id confirmed"
        case "UserCorrectionFact":
            fields = _ACTION_FIELDS + "event_id replacement_card_id corrected_match_time_ns"
        case "ManualEventAddedFact":
            fields = _ACTION_FIELDS + "event_id card_id effective_match_time_ns"
        case "EventWithdrawalFact" | "EventRestoredFact":
            fields = _ACTION_FIELDS + "event_id"
        case "UserActionRevertedFact":
            fields = _ACTION_FIELDS + "target_action_id"
    data = _object(value, fields, tag)
    context = {
        "session_id": _id(data["session_id"], SessionId),
        "generation": _integer(data["generation"]),
        "runtime_sequence": _integer(data["runtime_sequence"]),
    }
    if tag == "RawDetectionFact":
        return RawDetectionFact(
            **context, **_evidence(data),
            detection_id=_id(data["detection_id"], DetectionId),
            estimated_play_monotonic_ns=_integer(data["estimated_play_monotonic_ns"]),
            emitted_monotonic_ns=_integer(data["emitted_monotonic_ns"]),
            predicted_card_id=_optional(data["predicted_card_id"], _text),
            vision_config_ref=_text(data["vision_config_ref"]),
            clock_revision=_integer(data["clock_revision"]),
            diagnostic_ref=_optional(data["diagnostic_ref"], _text),
        )
    if tag == "DetectionDecisionFact":
        return DetectionDecisionFact(
            **context, **_evidence(data),
            decision_id=_id(data["decision_id"], DecisionId),
            detection_id=_id(data["detection_id"], DetectionId),
            event_id=_id(data["event_id"], EventId),
            decided_at_monotonic_ns=_integer(data["decided_at_monotonic_ns"]),
            route=_choice(data["route"], ("AUTO_ACCEPTED", "PENDING_REVIEW", "RECORD_ONLY")),
            policy_ref=_text(data["policy_ref"]),
            auto_accept_threshold=_confidence(data["auto_accept_threshold"]),
            review_threshold=_confidence(data["review_threshold"]),
        )
    action = {
        **context,
        "action_id": _id(data["action_id"], ActionId),
        "occurred_monotonic_ns": _integer(data["occurred_monotonic_ns"]),
        "action_config_ref": _text(data["action_config_ref"]),
        "source_command_id": _optional(data["source_command_id"], _text),
    }
    if tag == "UserActionRevertedFact":
        return UserActionRevertedFact(**action, target_action_id=_id(data["target_action_id"], ActionId))
    event_id = _id(data["event_id"], EventId)
    if tag == "UserReviewActionFact":
        return UserReviewActionFact(
            **action, event_id=event_id, decision_id=_id(data["decision_id"], DecisionId),
            confirmed=_boolean(data["confirmed"]),
        )
    if tag == "UserCorrectionFact":
        return UserCorrectionFact(
            **action, event_id=event_id,
            replacement_card_id=_optional(data["replacement_card_id"], _text),
            corrected_match_time_ns=_optional(data["corrected_match_time_ns"], _integer),
        )
    if tag == "ManualEventAddedFact":
        return ManualEventAddedFact(
            **action, event_id=event_id, card_id=_text(data["card_id"]),
            effective_match_time_ns=_integer(data["effective_match_time_ns"]),
        )
    if tag == "EventWithdrawalFact":
        return EventWithdrawalFact(**action, event_id=event_id)
    return EventRestoredFact(**action, event_id=event_id)


def _card(value: object) -> CardDefinition:
    data = _object(value, "card_id name base_elixir_cost card_type enabled_for_mvp recognition_strategy", "card")
    return CardDefinition(
        card_id=_text(data["card_id"]), name=_text(data["name"]),
        base_elixir_cost=_integer(data["base_elixir_cost"]),
        card_type=CardType(_text(data["card_type"])),
        enabled_for_mvp=_boolean(data["enabled_for_mvp"]),
        recognition_strategy=_text(data["recognition_strategy"]),
    )


def _phase(value: object) -> MatchPhase:
    data = _object(value, "name start_match_time_ns end_match_time_ns rate", "phase")
    rate = _object(data["rate"], "units_numerator nanoseconds_denominator", "rate")
    return MatchPhase(
        name=_text(data["name"]),
        start_match_time_ns=_integer(data["start_match_time_ns"]),
        end_match_time_ns=_integer(data["end_match_time_ns"]),
        rate=RationalRate(
            _integer(rate["units_numerator"]), _integer(rate["nanoseconds_denominator"]),
        ),
    )


def _rules(value: object) -> GameRuleSet:
    data = _object(value, "rule_config_ref initial_elixir maximum_elixir phases maximum_match_time_ns regeneration_model", "rules")
    return GameRuleSet(
        rule_config_ref=_text(data["rule_config_ref"]),
        initial_elixir=_integer(data["initial_elixir"]),
        maximum_elixir=_integer(data["maximum_elixir"]),
        phases=tuple(_phase(item) for item in _array(data["phases"])),
        maximum_match_time_ns=_integer(data["maximum_match_time_ns"]),
        regeneration_model=RegenerationModel(_text(data["regeneration_model"])),
    )


def _record_ref(value: object) -> TimelineRecordRef:
    data = _object(value, "record_type runtime_sequence record_id", "record reference")
    tag = _choice(data["record_type"], _FACT_TAGS)
    kind = DetectionId if tag == "RawDetectionFact" else DecisionId if tag == "DetectionDecisionFact" else ActionId
    sequence = _nonnegative(data["runtime_sequence"])
    if sequence == 0:
        raise ValueError("record reference sequence must be positive")
    return TimelineRecordRef(tag, sequence, _id(data["record_id"], kind))


def _effective_event(value: object) -> EffectivePlayEvent:
    data = _object(value,
        "event_id card_id effective_match_time_ns source detection_id decision_id "
        "event_confidence card_confidence combined_confidence acceptance_source "
        "activation_runtime_sequence contributing_records card_source_action_id "
        "time_source_action_id acceptance_source_action_id", "effective event")
    sequence = _nonnegative(data["activation_runtime_sequence"])
    if sequence == 0:
        raise ValueError("activation sequence must be positive")
    return EffectivePlayEvent(
        event_id=_id(data["event_id"], EventId), card_id=_text(data["card_id"]),
        effective_match_time_ns=_nonnegative(data["effective_match_time_ns"]),
        source=_choice(data["source"], ("AUTO_DETECTION", "MANUAL")),
        detection_id=_optional(data["detection_id"], lambda value: _id(value, DetectionId)),
        decision_id=_optional(data["decision_id"], lambda value: _id(value, DecisionId)),
        event_confidence=_optional(data["event_confidence"], _confidence),
        card_confidence=_optional(data["card_confidence"], _confidence),
        combined_confidence=_optional(data["combined_confidence"], _confidence),
        acceptance_source=_choice(data["acceptance_source"], ("AUTO_ACCEPTED", "USER_CONFIRMED", "MANUAL")),
        activation_runtime_sequence=sequence,
        contributing_records=tuple(_record_ref(item) for item in _array(data["contributing_records"])),
        card_source_action_id=_optional(data["card_source_action_id"], lambda value: _id(value, ActionId)),
        time_source_action_id=_optional(data["time_source_action_id"], lambda value: _id(value, ActionId)),
        acceptance_source_action_id=_optional(data["acceptance_source_action_id"], lambda value: _id(value, ActionId)),
    )


def _diagnostic(value: object) -> ElixirDiagnostic:
    data = _object(value, "code event_id card_id effective_match_time_ns available_elixir cost_elixir", "elixir diagnostic")
    return ElixirDiagnostic(
        code=_choice(data["code"], ("INSUFFICIENT_ELIXIR_BEFORE_EVENT", "UNKNOWN_CARD_ID")),
        event_id=_id(data["event_id"], EventId), card_id=_text(data["card_id"]),
        effective_match_time_ns=_nonnegative(data["effective_match_time_ns"]),
        available_elixir=Fraction(_fraction_string(data["available_elixir"])),
        cost_elixir=_optional(data["cost_elixir"], lambda value: Fraction(_fraction_string(value))),
    )


def _expected(value: object) -> DomainGoldenExpected:
    data = _object(value,
        "effective_events revision timeline_hash raw_elixir display_elixir "
        "consistency_status is_complete diagnostics", "expected")
    digest = _text(data["timeline_hash"])
    if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        raise ValueError("timeline_hash must be a lowercase SHA-256 hex digest")
    status = ConsistencyStatus(_text(data["consistency_status"]))
    complete = _boolean(data["is_complete"])
    if complete != (status is not ConsistencyStatus.INCOMPLETE):
        raise ValueError("is_complete must agree with consistency_status")
    return DomainGoldenExpected(
        effective_events=tuple(_effective_event(item) for item in _array(data["effective_events"])),
        revision=_nonnegative(data["revision"]), timeline_hash=digest,
        raw_elixir=_fraction_string(data["raw_elixir"]),
        display_elixir=_fraction_string(data["display_elixir"]),
        consistency_status=status, is_complete=complete,
        diagnostics=tuple(_diagnostic(item) for item in _array(data["diagnostics"])),
    )


def _unique_json_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def load_domain_golden(path: str | Path) -> DomainGoldenCase:
    """Read only the explicit schema-1 domain Golden contract, preserving order.

    Every field is required (nullable fields use JSON null). No runtime policy,
    file discovery, Audit envelope, registry, or persistence machinery is used.
    """
    data = _object(json.loads(
        Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique_json_fields,
    ),
        "schema_version records clock_model cards rules cutoff_runtime_sequence "
        "query_time_ns expected", "domain Golden")
    version = data["schema_version"]
    if type(version) is not int or version != 1:
        raise ValueError(f"unsupported domain Golden schema_version: {version!r}")
    rules = _rules(data["rules"])
    query = _nonnegative(data["query_time_ns"])
    if query >= rules.maximum_match_time_ns:
        raise ValueError("query_time_ns is outside the configured match range")
    cards = CardCatalog(tuple(_card(item) for item in _array(data["cards"])))
    # Plan 1's catalog exposes a mutable private lookup index. Freeze this
    # freshly owned snapshot too, so no reachable alias can alter replay costs.
    object.__setattr__(cards, "_by_id", MappingProxyType(cards._by_id))
    return DomainGoldenCase(
        records=tuple(_fact(item) for item in _array(data["records"])),
        clock_model=clock_state_from_dict(data["clock_model"]),
        cards=cards, rules=rules,
        cutoff_runtime_sequence=_nonnegative(data["cutoff_runtime_sequence"]),
        query_time_ns=query, expected=_expected(data["expected"]),
    )
