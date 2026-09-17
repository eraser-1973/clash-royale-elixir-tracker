"""YAML loader for checked, versioned card and rules configuration."""

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from collections.abc import Mapping

import yaml

from cr_elixir_tracker.domain.cards import CardCatalog
from cr_elixir_tracker.domain.rules import GameRuleSet

from .validation import canonical_hash, validate_card_catalog, validate_game_rules, validate_schema_version


@dataclass(frozen=True, slots=True)
class VersionedConfig:
    schema_version: int
    data: Mapping[str, object]
    content_hash: str
    card_catalog: CardCatalog | None = None
    game_rules: GameRuleSet | None = None


def load_versioned_yaml(path: Path) -> VersionedConfig:
    """Load a single card or rules configuration without silently coercing values."""

    with path.open("r", encoding="utf-8") as stream:
        loaded = yaml.safe_load(stream)
    if not isinstance(loaded, dict):
        raise ValueError("versioned YAML configuration must be a mapping")

    validate_schema_version(loaded)
    declared_hash = loaded.get("content_hash")
    if declared_hash is not None and not isinstance(declared_hash, str):
        raise ValueError("content_hash must be a string")
    data = {key: value for key, value in loaded.items() if key != "content_hash"}
    content_hash = canonical_hash(data)
    if declared_hash is not None and declared_hash != content_hash:
        raise ValueError("content_hash does not match canonical configuration")

    has_cards = "cards" in data
    has_phases = "phases" in data
    if has_cards == has_phases:
        raise ValueError("configuration must contain exactly one of cards or phases")
    card_catalog = validate_card_catalog(data) if has_cards else None
    game_rules = validate_game_rules(data) if has_phases else None
    return VersionedConfig(
        schema_version=data["schema_version"],
        data=_deep_freeze(data),
        content_hash=content_hash,
        card_catalog=card_catalog,
        game_rules=game_rules,
    )


def _deep_freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _deep_freeze(nested) for key, nested in value.items()})
    if type(value) is list:
        return tuple(_deep_freeze(nested) for nested in value)
    return value
