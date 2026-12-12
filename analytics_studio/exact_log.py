"""Correctly rounded binary64 logarithms independent of the platform C math library."""

from __future__ import annotations

from decimal import Context, Decimal
from functools import lru_cache
import math

_CTX = Context(prec=60)
_LN2 = _CTX.ln(Decimal(2))
_POWERS_OF_10: dict[float, float] = {10.0**k: float(k) for k in range(23)}


@lru_cache(maxsize=65536)
def log10_cr(x: float) -> float:
    """Return the correctly rounded base-10 logarithm of double ``x``."""
    if math.isnan(x) or x < 0.0:
        return math.nan
    if x == 0.0:
        return -math.inf
    if math.isinf(x):
        return math.inf
    exact = _POWERS_OF_10.get(x)
    if exact is not None:
        return exact
    return float(_CTX.log10(Decimal(x)))


@lru_cache(maxsize=65536)
def log2_cr(x: float) -> float:
    """Return the correctly rounded base-2 logarithm of double ``x``."""
    if math.isnan(x) or x < 0.0:
        return math.nan
    if x == 0.0:
        return -math.inf
    if math.isinf(x):
        return math.inf
    mantissa, exponent = math.frexp(x)
    if mantissa == 0.5:
        return float(exponent - 1)
    return float(_CTX.divide(_CTX.ln(Decimal(x)), _LN2))
