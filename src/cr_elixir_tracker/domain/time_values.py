"""Integer time and exact rational values used by the domain."""

from dataclasses import dataclass
from fractions import Fraction


Nanoseconds = int
MonotonicNs = int
MatchTimeNs = int


@dataclass(frozen=True, slots=True)
class RationalAmount:
    value: Fraction


@dataclass(frozen=True, slots=True)
class RationalRate:
    units_numerator: int
    nanoseconds_denominator: int

    def __post_init__(self) -> None:
        if self.nanoseconds_denominator <= 0:
            raise ValueError("nanoseconds_denominator must be positive")

    def accrue(self, elapsed_ns: int) -> RationalAmount:
        if elapsed_ns < 0:
            raise ValueError("elapsed_ns must be non-negative")
        return RationalAmount(
            Fraction(self.units_numerator * elapsed_ns, self.nanoseconds_denominator)
        )

