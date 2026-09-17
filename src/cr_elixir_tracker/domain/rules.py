"""Versioned, session-independent match rules."""

from dataclasses import dataclass
from enum import Enum

from .time_values import RationalRate


class RegenerationModel(str, Enum):
    CONTINUOUS_RATE = "continuous_rate"


@dataclass(frozen=True, slots=True)
class MatchPhase:
    name: str
    start_match_time_ns: int
    end_match_time_ns: int
    rate: RationalRate

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("phase name must be a non-empty string")
        if (
            isinstance(self.start_match_time_ns, bool)
            or not isinstance(self.start_match_time_ns, int)
            or self.start_match_time_ns < 0
        ):
            raise ValueError("phase start_match_time_ns must be a non-negative integer")
        if (
            isinstance(self.end_match_time_ns, bool)
            or not isinstance(self.end_match_time_ns, int)
            or self.end_match_time_ns <= self.start_match_time_ns
        ):
            raise ValueError("phase end_match_time_ns must be after its start")
        if not isinstance(self.rate, RationalRate):
            raise ValueError("phase rate must be a RationalRate")


@dataclass(frozen=True, slots=True)
class GameRuleSet:
    rule_config_ref: str
    initial_elixir: int
    maximum_elixir: int
    phases: tuple[MatchPhase, ...]
    maximum_match_time_ns: int
    regeneration_model: RegenerationModel

    def __post_init__(self) -> None:
        if not isinstance(self.rule_config_ref, str) or not self.rule_config_ref.strip():
            raise ValueError("rule_config_ref must be a non-empty string")
        if any(isinstance(value, bool) or not isinstance(value, int) for value in (
            self.initial_elixir,
            self.maximum_elixir,
            self.maximum_match_time_ns,
        )):
            raise ValueError("rule maxima and initial elixir must be integers")
        if self.maximum_elixir <= 0:
            raise ValueError("maximum_elixir must be positive")
        if not 0 <= self.initial_elixir <= self.maximum_elixir:
            raise ValueError("initial_elixir must be between zero and maximum_elixir")
        if self.maximum_match_time_ns <= 0:
            raise ValueError("maximum_match_time_ns must be positive")
        if not isinstance(self.regeneration_model, RegenerationModel):
            raise ValueError("regeneration_model must be RegenerationModel.CONTINUOUS_RATE")
        if self.regeneration_model is not RegenerationModel.CONTINUOUS_RATE:
            raise ValueError("only continuous regeneration is supported")
        if not isinstance(self.phases, tuple) or not self.phases:
            raise ValueError("phases must be a non-empty tuple")

        expected_start = 0
        for phase in self.phases:
            if not isinstance(phase, MatchPhase):
                raise ValueError("phases must contain MatchPhase values")
            if phase.start_match_time_ns != expected_start:
                raise ValueError("phases must be contiguous half-open intervals")
            expected_start = phase.end_match_time_ns
        if expected_start != self.maximum_match_time_ns:
            raise ValueError("phases must end at maximum_match_time_ns")

    def phase_at(self, match_time_ns: int) -> MatchPhase:
        if isinstance(match_time_ns, bool) or not isinstance(match_time_ns, int):
            raise ValueError("match_time_ns must be an integer")
        if not 0 <= match_time_ns < self.maximum_match_time_ns:
            raise ValueError("match_time_ns is outside configured phases")
        for phase in self.phases:
            if phase.start_match_time_ns <= match_time_ns < phase.end_match_time_ns:
                return phase
        raise RuntimeError("validated phases did not cover match time")
