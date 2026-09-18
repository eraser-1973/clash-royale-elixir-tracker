"""YAML loader for checked, versioned card and rules configuration."""

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from collections.abc import Mapping

import yaml

from cr_elixir_tracker.domain.cards import CardCatalog
from cr_elixir_tracker.domain.rules import GameRuleSet
from cr_elixir_tracker.config.sync import TimeSyncConfig

from .validation import (
    canonical_hash,
    validate_card_catalog,
    validate_game_rules,
    validate_schema_version,
    validate_time_sync_config,
)


@dataclass(frozen=True, slots=True)
class VersionedConfig:
    schema_version: int
    data: Mapping[str, object]
    content_hash: str
    card_catalog: CardCatalog | None = None
    game_rules: GameRuleSet | None = None
    time_sync_config: TimeSyncConfig | None = None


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

    kinds = ("cards" in data, "phases" in data, data.get("config_kind") == "time_sync")
    if sum(kinds) != 1:
        raise ValueError(
            "configuration must contain exactly one of cards, phases, or time_sync"
        )
    card_catalog = validate_card_catalog(data) if kinds[0] else None
    game_rules = validate_game_rules(data) if kinds[1] else None
    time_sync_config = validate_time_sync_config(data) if kinds[2] else None
    return VersionedConfig(
        schema_version=data["schema_version"],
        data=_deep_freeze(data),
        content_hash=content_hash,
        card_catalog=card_catalog,
        game_rules=game_rules,
        time_sync_config=time_sync_config,
    )


def _deep_freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _deep_freeze(nested) for key, nested in value.items()})
    if type(value) is list:
        return tuple(_deep_freeze(nested) for nested in value)
    return value
