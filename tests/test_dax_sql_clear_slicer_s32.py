"""S3.2 T1b round 2: a slicer the whitelist refuses is refused even when ALL(t) would clear it."""

from __future__ import annotations

import tempfile
from pathlib import Path

from analytics_studio.store.dax_sql import MeasurePlan, Refusal
from tests.test_dax_sql import Env


def _env() -> Env:
    return Env(Path(tempfile.mkdtemp()))


def test_a_refused_slicer_is_refused_even_when_all_clears_it() -> None:
    e = _env()
    # the whitelist refuses a boolean literal in a predicate, with or without ALL
    assert isinstance(e.plan("SUM(s[n])", filter_context=("s[f] = TRUE()",)), Refusal)
    cleared = e.plan("CALCULATE(SUM(s[n]), ALL(s))", filter_context=("s[f] = TRUE()",))
    assert isinstance(cleared, Refusal), cleared
    assert "boolean literals" in cleared.reason


def test_a_refused_slicer_beside_an_allowed_one_is_still_refused_under_all() -> None:
    e = _env()
    plan = e.plan("CALCULATE(SUM(s[n]), ALL(s))", filter_context=("s[f] = TRUE()", "s[n] > 1"))
    assert isinstance(plan, Refusal), plan


def test_an_allowed_slicer_cleared_by_all_still_plans() -> None:
    e = _env()
    assert isinstance(e.plan("CALCULATE(SUM(s[n]), ALL(s))", filter_context=("s[n] > 1",)), MeasurePlan)
    assert isinstance(e.plan("CALCULATE(SUM(s[n]), ALL(s))"), MeasurePlan)
