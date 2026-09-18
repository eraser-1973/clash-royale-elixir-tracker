"""Pure validation and canonical serialization for versioned configuration."""

from collections.abc import Mapping
from enum import Enum
from hashlib import sha256
import json
from fractions import Fraction

from cr_elixir_tracker.domain.cards import CardCatalog, CardDefinition, CardType
from cr_elixir_tracker.domain.rules import GameRuleSet, MatchPhase, RegenerationModel
from cr_elixir_tracker.domain.time_values import RationalRate
from cr_elixir_tracker.domain.clock import TimerConvention, TimerDirection

from .sync import TimeSyncConfig


SCHEMA_VERSION = 1


def canonical_hash(mapping: Mapping[str, object]) -> str:
    """Return a SHA-256 hash over compact canonical JSON.

    Result-affecting configuration deliberately permits only native JSON values;
    floats are excluded so timing and rates cannot acquire binary float drift.
    """

    json_value = _validated_json_value(mapping)
    payload = json.dumps(
        json_value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return sha256(payload).hexdigest()


def _validated_json_value(value: object) -> object:
    if isinstance(value, Enum):
        raise ValueError("canonical configuration requires exact JSON primitive values")
    if value is None or type(value) is str or type(value) is bool:
        return value
    if type(value) is int:
        return value
    if type(value) is float:
        raise ValueError("float values are not allowed in canonical configuration")
    if isinstance(value, Mapping):
        normalized: dict[str, object] = {}
        for key, nested in value.items():
            if type(key) is not str:
                raise ValueError("canonical configuration requires string object keys")
            normalized[key] = _validated_json_value(nested)
        return normalized
    if type(value) is list or type(value) is tuple:
        return [_validated_json_value(nested) for nested in value]
    raise ValueError(f"canonical configuration requires JSON-supported values, got {type(value).__name__}")


def validate_schema_version(mapping: Mapping[str, object]) -> None:
    schema_version = mapping.get("schema_version")
    if type(schema_version) is not int or schema_version != SCHEMA_VERSION:
        raise ValueError(f"unsupported schema_version: {schema_version!r}")


def validate_card_catalog(mapping: Mapping[str, object]) -> CardCatalog:
    validate_schema_version(mapping)
    raw_cards = _required_list(mapping, "cards")
    cards = tuple(_card_from_mapping(item) for item in raw_cards)
    catalog = CardCatalog(cards)
    if len(catalog.enabled_cards) != 8:
        raise ValueError("MVP card configuration must contain exactly eight enabled cards")
    return catalog


def validate_game_rules(mapping: Mapping[str, object]) -> GameRuleSet:
    validate_schema_version(mapping)
    raw_phases = _required_list(mapping, "phases")
    phases = tuple(_phase_from_mapping(item) for item in raw_phases)
    return GameRuleSet(
        _required_string(mapping, "rule_config_ref"),
        _required_int(mapping, "initial_elixir"),
        _required_int(mapping, "maximum_elixir"),
        phases,
        _required_int(mapping, "maximum_match_time_ns"),
        _regeneration_model(mapping),
    )


def validate_time_sync_config(mapping: Mapping[str, object]) -> TimeSyncConfig:
    """Build synchronization policy from an integer-only canonical mapping."""
    validate_schema_version(mapping)
    if _required_string(mapping, "config_kind") != "time_sync":
        raise ValueError("config_kind must be time_sync")
    _required_string(mapping, "config_version")
    timer = _mapping(mapping.get("timer_convention"), "timer_convention")
    confidence = _mapping(mapping.get("confidence_floor"), "confidence_floor")
    try:
        direction = TimerDirection(_required_string(timer, "direction"))
    except ValueError as error:
        raise ValueError("timer direction is not supported") from error
    denominator = _required_int(confidence, "denominator")
    if denominator <= 0:
        raise ValueError("confidence_floor denominator must be positive")
    return TimeSyncConfig(
        timer_convention=TimerConvention(
            _required_int(timer, "origin_match_ns"),
            direction,
            _required_int(timer, "second_bucket_ns"),
        ),
        confidence_floor=Fraction(
            _required_int(confidence, "numerator"), denominator
        ),
        acquisition_residual_limit_ns=_required_int(
            mapping, "acquisition_residual_limit_ns"
        ),
        tracking_residual_limit_ns=_required_int(mapping, "tracking_residual_limit_ns"),
        acquisition_consensus_count=_required_int(mapping, "acquisition_consensus_count"),
        tracking_consensus_count=_required_int(mapping, "tracking_consensus_count"),
        acquisition_residual_spread_ns=_required_int(
            mapping, "acquisition_residual_spread_ns"
        ),
        tracking_residual_spread_ns=_required_int(
            mapping, "tracking_residual_spread_ns"
        ),
        deadband_ns=_required_int(mapping, "deadband_ns"),
        hard_outlier_ns=_required_int(mapping, "hard_outlier_ns"),
        max_correction_ns=_required_int(mapping, "max_correction_ns"),
        slew_duration_ns=_required_int(mapping, "slew_duration_ns"),
        stability_count=_required_int(mapping, "stability_count"),
        allowed_phase_hints=tuple(_required_string_list(mapping, "allowed_phase_hints")),
    )


def _card_from_mapping(value: object) -> CardDefinition:
    mapping = _mapping(value, "card")
    try:
        card_type = CardType(_required_string(mapping, "card_type"))
    except ValueError as error:
        raise ValueError("card_type is not supported") from error
    recognition_strategy = mapping.get("recognition_strategy", "template")
    if not isinstance(recognition_strategy, str):
        raise ValueError("recognition_strategy must be a string")
    return CardDefinition(
        _required_string(mapping, "card_id"),
        _required_string(mapping, "name"),
        _required_int(mapping, "base_elixir_cost"),
        card_type,
        _required_bool(mapping, "enabled_for_mvp"),
        recognition_strategy,
    )


def _phase_from_mapping(value: object) -> MatchPhase:
    mapping = _mapping(value, "phase")
    return MatchPhase(
        _required_string(mapping, "name"),
        _required_int(mapping, "start_match_time_ns"),
        _required_int(mapping, "end_match_time_ns"),
        RationalRate(
            _required_int(mapping, "rate_units_numerator"),
            _required_int(mapping, "rate_nanoseconds_denominator"),
        ),
    )


def _regeneration_model(mapping: Mapping[str, object]) -> RegenerationModel:
    try:
        return RegenerationModel(_required_string(mapping, "regeneration_model"))
    except ValueError as error:
        raise ValueError("only continuous regeneration is supported") from error


def _required_list(mapping: Mapping[str, object], field_name: str) -> list[object]:
    value = mapping.get(field_name)
    if not isinstance(value, list):
        raise ValueError(f"{field_name} is required and must be a list")
    return value


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a mapping")
    return value


def _required_string(mapping: Mapping[str, object], field_name: str) -> str:
    value = mapping.get(field_name)
    if not isinstance(value, str):
        raise ValueError(f"{field_name} is required and must be a string")
    return value


def _required_int(mapping: Mapping[str, object], field_name: str) -> int:
    value = mapping.get(field_name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} is required and must be an integer")
    return value


def _required_bool(mapping: Mapping[str, object], field_name: str) -> bool:
    value = mapping.get(field_name)
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} is required and must be a boolean")
    return value


def _required_string_list(mapping: Mapping[str, object], field_name: str) -> list[str]:
    values = _required_list(mapping, field_name)
    if any(type(value) is not str for value in values):
        raise ValueError(f"{field_name} must contain only strings")
    return values
