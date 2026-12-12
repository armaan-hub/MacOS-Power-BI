"""Tests comparing exact_log.log10_cr against the 60-digit Decimal path and math.log10."""

from __future__ import annotations

import math
import random
import sys

from analytics_studio.exact_log import _log10_decimal, log10_cr


def _sample_inputs() -> list[float]:
    rng = random.Random(20261212)
    values = [
        math.ldexp(rng.uniform(0.5, 1.0), rng.randint(-995, 996))
        for _ in range(5000)
    ]
    for exp in range(23):
        p = 10.0**exp
        values.extend((math.nextafter(p, -math.inf), p, math.nextafter(p, math.inf)))
    return values


def test_log10_cr_matches_decimal_and_darwin_libm() -> None:
    for x in _sample_inputs():
        expected = _log10_decimal(x)
        assert log10_cr(x) == expected
        if sys.platform == "darwin":
            assert math.log10(x) == expected


def test_log10_cr_special_values() -> None:
    assert log10_cr(0.0) == -math.inf
    assert log10_cr(-0.0) == -math.inf
    assert math.isnan(log10_cr(-1.0))
    assert log10_cr(math.inf) == math.inf
    assert math.isnan(log10_cr(-math.inf))
    assert math.isnan(log10_cr(math.nan))
