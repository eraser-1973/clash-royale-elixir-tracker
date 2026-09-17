"""Immutable synchronization policy; all time quantities are exact integers."""

from dataclasses import dataclass
from math import isfinite

from cr_elixir_tracker.domain.clock import TimerConvention


@dataclass(frozen=True, slots=True)
class TimeSyncConfig:
    """Explicit session policy, without game phase boundaries or wall-clock I/O."""

    timer_convention: TimerConvention
    confidence_floor: float
    acquisition_residual_limit_ns: int
    tracking_residual_limit_ns: int
    acquisition_consensus_count: int
    tracking_consensus_count: int
    acquisition_residual_spread_ns: int
    tracking_residual_spread_ns: int
    deadband_ns: int
    hard_outlier_ns: int
    max_correction_ns: int
    slew_duration_ns: int
    stability_count: int
    allowed_phase_hints: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.timer_convention, TimerConvention):
            raise TypeError("timer_convention must be a TimerConvention")
        for name in (
            "acquisition_residual_limit_ns", "tracking_residual_limit_ns",
            "acquisition_consensus_count", "tracking_consensus_count",
            "acquisition_residual_spread_ns", "tracking_residual_spread_ns",
            "deadband_ns", "hard_outlier_ns", "max_correction_ns",
            "slew_duration_ns", "stability_count",
        ):
            value = getattr(self, name)
            if type(value) is not int:
                raise TypeError(f"{name} must be an integer")
            if value < 0:
                raise ValueError(f"{name} must be non-negative")
        if self.acquisition_consensus_count < 2:
            raise ValueError("acquisition requires at least two observations")
        for name in ("tracking_consensus_count", "slew_duration_ns", "stability_count"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be positive")
        if not (
            self.deadband_ns <= self.tracking_residual_limit_ns
            <= self.acquisition_residual_limit_ns <= self.hard_outlier_ns
        ):
            raise ValueError(
                "limits must order deadband <= tracking <= acquisition <= hard outlier"
            )
        if self.tracking_residual_spread_ns > self.acquisition_residual_spread_ns:
            raise ValueError("tracking residual spread must not exceed acquisition spread")
        if type(self.confidence_floor) not in (int, float):
            raise TypeError("confidence_floor must be a finite number")
        if not isfinite(self.confidence_floor) or not 0 <= self.confidence_floor <= 1:
            raise ValueError("confidence_floor must be finite and between zero and one")
        if isinstance(self.allowed_phase_hints, str):
            raise TypeError("allowed_phase_hints must be a sequence of names")
        hints = tuple(self.allowed_phase_hints)
        if any(type(hint) is not str or not hint for hint in hints):
            raise ValueError("phase hints must be non-empty strings")
        if len(set(hints)) != len(hints):
            raise ValueError("phase hints must be unique")
        object.__setattr__(self, "allowed_phase_hints", hints)
