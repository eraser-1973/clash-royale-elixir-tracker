"""Immutable card definitions used by deterministic elixir calculations."""

from dataclasses import dataclass, field
from enum import Enum


class CardType(str, Enum):
    TROOP = "troop"
    SPELL = "spell"
    BUILDING = "building"
    CHAMPION = "champion"


@dataclass(frozen=True, slots=True)
class CardDefinition:
    card_id: str
    name: str
    base_elixir_cost: int
    card_type: CardType
    enabled_for_mvp: bool
    recognition_strategy: str = "template"

    def __post_init__(self) -> None:
        if not isinstance(self.card_id, str) or not self.card_id.strip():
            raise ValueError("card_id must be a non-empty string")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("name must be a non-empty string")
        if isinstance(self.base_elixir_cost, bool) or not isinstance(
            self.base_elixir_cost, int
        ) or self.base_elixir_cost <= 0:
            raise ValueError("base_elixir_cost must be a positive integer")
        if not isinstance(self.card_type, CardType):
            raise ValueError("card_type must be a CardType")
        if not isinstance(self.enabled_for_mvp, bool):
            raise ValueError("enabled_for_mvp must be a boolean")
        if not isinstance(self.recognition_strategy, str) or not self.recognition_strategy.strip():
            raise ValueError("recognition_strategy must be a non-empty string")


@dataclass(frozen=True, slots=True)
class CardCatalog:
    cards: tuple[CardDefinition, ...]
    _by_id: dict[str, CardDefinition] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.cards, tuple):
            raise ValueError("cards must be a tuple of CardDefinition values")
        by_id: dict[str, CardDefinition] = {}
        for card in self.cards:
            if not isinstance(card, CardDefinition):
                raise ValueError("cards must contain CardDefinition values")
            if card.card_id in by_id:
                raise ValueError(f"duplicate card_id: {card.card_id}")
            by_id[card.card_id] = card
        object.__setattr__(self, "_by_id", by_id)

    @property
    def enabled_cards(self) -> tuple[CardDefinition, ...]:
        return tuple(card for card in self.cards if card.enabled_for_mvp)

    def get(self, card_id: str) -> CardDefinition:
        try:
            return self._by_id[card_id]
        except KeyError as error:
            raise KeyError(f"unknown card_id: {card_id}") from error
