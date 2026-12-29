"""UX31.A1 (OI-792): in a Top N the number 0 is not blank. Expected by hand: Q per item is 0 -> 2, blank -> 1, so the
top item by Q is 0 alone with 2."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]

import store_sweep as sweep  # noqa: E402
from ux28_b4_large_pair import pair, settle  # noqa: E402


@pytest.mark.parametrize("kind", ["decimal_number", "whole_number"])
def test_top_1_of_a_zero_is_the_zero_alone(kind):
    app, small, large = pair("G,Q,c\nx,1,0\nx,1,0\nx,1,\n")
    for c in (small, large):
        assert c.setColumnType("c", kind), c.statusMessage
        settle(app, c)
        sweep.reset(c)
        sweep.add(c, "column", [("X-axis", "c"), ("Y-axis", "Q")])
        assert c.addVisualTopNFilter("v", c._active_source_id, "c", "top", 1, "Q"), c.statusMessage
        got = [(r["label"], r["value"]) for r in sweep.settle(app, c, lambda c: c.visualSeries("v"))]
        assert got == [("0", 2.0)], "small" if c is small else "large"
