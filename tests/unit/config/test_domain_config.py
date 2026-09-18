from fractions import Fraction
from enum import IntEnum
from pathlib import Path

import pytest

from cr_elixir_tracker.config.loader import load_versioned_yaml
from cr_elixir_tracker.config.sync import TimeSyncConfig
from cr_elixir_tracker.config.validation import (
    canonical_hash,
    validate_card_catalog,
    validate_game_rules,
)
from cr_elixir_tracker.domain.cards import CardCatalog, CardDefinition, CardType
from cr_elixir_tracker.domain.rules import GameRuleSet, MatchPhase, RegenerationModel
from cr_elixir_tracker.domain.time_values import RationalRate


def test_rules_are_session_agnostic_and_catalog_resolves_cost():
    cards = CardCatalog((CardDefinition("knight", "Knight", 3, CardType.TROOP, True),))
    rules = GameRuleSet(
        "rules-v1",
        5,
        10,
        (MatchPhase("normal", 0, 10_000, RationalRate(1, 2_800)),),
        10_000,
        RegenerationModel.CONTINUOUS_RATE,
    )

    assert cards.get("knight").base_elixir_cost == 3
    assert rules.phase_at(9_999).rate.accrue(2_800).value == Fraction(1, 1)
    assert not hasattr(rules, "match_start_time_ns")


@pytest.mark.parametrize(
    ("cards", "message"),
    [
        (
            [
                {
                    "card_id": "knight",
                    "name": "Knight",
                    "base_elixir_cost": 3,
                    "card_type": "troop",
                    "enabled_for_mvp": True,
                },
                {
                    "card_id": "knight",
                    "name": "Knight duplicate",
                    "base_elixir_cost": 3,
                    "card_type": "troop",
                    "enabled_for_mvp": True,
                },
            ],
            "duplicate",
        ),
        (
            [
                {
                    "card_id": f"card_{number:02d}",
                    "name": f"Card {number}",
                    "base_elixir_cost": 3,
                    "card_type": "troop",
                    "enabled_for_mvp": True,
                }
                for number in range(1, 8)
            ],
            "exactly eight",
        ),
    ],
)
def test_card_config_rejects_duplicate_or_non_eight_mvp_cards(cards, message):
    with pytest.raises(ValueError, match=message):
        validate_card_catalog({"schema_version": 1, "cards": cards})


@pytest.mark.parametrize(
    "phases",
    [
        (
            MatchPhase("first", 0, 100, RationalRate(1, 10)),
            MatchPhase("second", 101, 200, RationalRate(1, 10)),
        ),
        (
            MatchPhase("first", 0, 100, RationalRate(1, 10)),
            MatchPhase("second", 99, 200, RationalRate(1, 10)),
        ),
    ],
)
def test_rules_reject_phase_gaps_and_overlaps(phases):
    with pytest.raises(ValueError, match="contiguous"):
        GameRuleSet("rules-v1", 5, 10, phases, 200, RegenerationModel.CONTINUOUS_RATE)


def test_catalog_rejects_absent_cost():
    with pytest.raises(ValueError, match="base_elixir_cost"):
        validate_card_catalog(
            {
                "schema_version": 1,
                "cards": [
                    {
                        "card_id": "card_01",
                        "name": "Card 1",
                        "card_type": "troop",
                        "enabled_for_mvp": True,
                    }
                ],
            }
        )


def test_canonical_hash_is_stable_and_rejects_float_or_non_json_values():
    assert canonical_hash({"b": [1, "two"], "a": True}) == canonical_hash(
        {"a": True, "b": [1, "two"]}
    )
    with pytest.raises(ValueError, match="float"):
        canonical_hash({"rate": 0.5})
    with pytest.raises(ValueError, match="JSON-supported"):
        canonical_hash({"rate": Fraction(1, 2)})


class _IntegerLike(IntEnum):
    ONE = 1


@pytest.mark.parametrize(
    "mapping",
    [
        {"card_type": CardType.TROOP},
        {"regeneration_model": RegenerationModel.CONTINUOUS_RATE},
        {"maximum": _IntegerLike.ONE},
        {_IntegerLike.ONE: "value"},
    ],
)
def test_canonical_hash_rejects_enum_values_and_keys(mapping):
    with pytest.raises(ValueError, match="canonical configuration"):
        canonical_hash(mapping)


@pytest.mark.parametrize(
    "enum_key",
    [CardType.TROOP, RegenerationModel.CONTINUOUS_RATE],
)
def test_canonical_hash_rejects_str_backed_enum_keys(enum_key):
    with pytest.raises(ValueError, match="string object keys"):
        canonical_hash({enum_key: "value"})


def test_card_config_rejects_boolean_schema_version():
    with pytest.raises(ValueError, match="schema_version"):
        validate_card_catalog({"schema_version": True, "cards": []})


@pytest.mark.parametrize(
    ("maximum_elixir", "regeneration_model", "message"),
    [
        (0, "continuous_rate", "maximum_elixir"),
        (10, "discrete_tick", "continuous regeneration"),
    ],
)
def test_game_rule_validation_rejects_invalid_maximum_or_regeneration_model(
    maximum_elixir, regeneration_model, message
):
    with pytest.raises(ValueError, match=message):
        validate_game_rules(
            {
                "schema_version": 1,
                "rule_config_ref": "rules-v1",
                "initial_elixir": 0,
                "maximum_elixir": maximum_elixir,
                "maximum_match_time_ns": 100,
                "regeneration_model": regeneration_model,
                "phases": [
                    {
                        "name": "normal",
                        "start_match_time_ns": 0,
                        "end_match_time_ns": 100,
                        "rate_units_numerator": 1,
                        "rate_nanoseconds_denominator": 10,
                    }
                ],
            }
        )


def test_game_config_loader_rejects_declared_hash_mismatch(tmp_path):
    config_path = tmp_path / "rules.yaml"
    config_path.write_text(
        """
schema_version: 1
rule_config_ref: rules-v1
initial_elixir: 5
maximum_elixir: 10
maximum_match_time_ns: 100
regeneration_model: continuous_rate
phases:
  - name: normal
    start_match_time_ns: 0
    end_match_time_ns: 100
    rate_units_numerator: 1
    rate_nanoseconds_denominator: 10
content_hash: not-the-real-hash
""".lstrip(),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="content_hash"):
        load_versioned_yaml(config_path)


def test_loaded_config_data_is_deeply_immutable_and_hash_stable():
    root = Path(__file__).parents[3]
    config = load_versioned_yaml(root / "configs" / "cards.example.yaml")

    with pytest.raises(TypeError):
        config.data["cards"][0]["base_elixir_cost"] = 99

    assert config.content_hash == canonical_hash(config.data)


def test_example_configs_load_as_versioned_and_hashed():
    root = Path(__file__).parents[3]
    cards = load_versioned_yaml(root / "configs" / "cards.example.yaml")
    rules = load_versioned_yaml(root / "configs" / "standard-1v1-friendly.example.yaml")
    sync = load_versioned_yaml(root / "configs" / "time-sync.example.yaml")

    assert cards.schema_version == rules.schema_version == 1
    assert cards.content_hash == canonical_hash(cards.data)
    assert rules.content_hash == canonical_hash(rules.data)
    assert cards.card_catalog is not None
    assert len(cards.card_catalog.enabled_cards) == 8
    assert rules.game_rules is not None
    assert rules.game_rules.phase_at(0).name == "configured_normal"
    assert sync.time_sync_config is not None
    assert sync.time_sync_config.confidence_floor == Fraction(4, 5)


def test_time_sync_config_loads_from_versioned_canonical_integer_representation(tmp_path):
    config_path = tmp_path / "time-sync.yaml"
    config_path.write_text(
        """
schema_version: 1
config_kind: time_sync
config_version: sync-policy-v1
timer_convention:
  origin_match_ns: 0
  direction: count_up
  second_bucket_ns: 1000
confidence_floor:
  numerator: 4
  denominator: 5
acquisition_residual_limit_ns: 6000
tracking_residual_limit_ns: 1500
acquisition_consensus_count: 2
tracking_consensus_count: 2
acquisition_residual_spread_ns: 100
tracking_residual_spread_ns: 50
deadband_ns: 0
hard_outlier_ns: 10000
max_correction_ns: 2000
slew_duration_ns: 4000
stability_count: 1
allowed_phase_hints: [normal, double, triple]
""".lstrip(),
        encoding="utf-8",
    )

    loaded = load_versioned_yaml(config_path)

    assert loaded.schema_version == 1
    assert loaded.data["config_version"] == "sync-policy-v1"
    assert loaded.content_hash == canonical_hash(loaded.data)
    assert loaded.time_sync_config == TimeSyncConfig(
        timer_convention=loaded.time_sync_config.timer_convention,
        confidence_floor=Fraction(4, 5),
        acquisition_residual_limit_ns=6000,
        tracking_residual_limit_ns=1500,
        acquisition_consensus_count=2,
        tracking_consensus_count=2,
        acquisition_residual_spread_ns=100,
        tracking_residual_spread_ns=50,
        deadband_ns=0,
        hard_outlier_ns=10000,
        max_correction_ns=2000,
        slew_duration_ns=4000,
        stability_count=1,
        allowed_phase_hints=("normal", "double", "triple"),
    )
