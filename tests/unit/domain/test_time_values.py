from fractions import Fraction

import pytest

from cr_elixir_tracker.domain.time_values import RationalRate


def test_rate_accrues_without_float_drift():
    rate = RationalRate(units_numerator=1, nanoseconds_denominator=2_800_000_000)
    assert rate.accrue(8_400_000_000).value == Fraction(3, 1)


def test_rate_rejects_non_positive_denominator():
    with pytest.raises(ValueError, match="positive"):
        RationalRate(1, 0)

