"""UX24.A3: the steps of OI-581, OI-582 and OI-580 as written. 6,000 rows: N = i % 2500, Region = R{i % 6}. Expected: plain
Python."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep
from test_ux23_a2_table import _card, _reset, _style

ROWS = [(f"R{i % 6}", i % 2500) for i in range(6000)]


def _count(low, high, region=None):
    return sum(1 for r, n in ROWS if low <= n <= high and (region is None or r == region))


@pytest.fixture(scope="module")
def field(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], [[r, str(n), "1", "1"] for r, n in ROWS],
                convert=[("N", "whole_number")])


def _slicer(app, c):
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    sweep.settle(app, c, lambda x: x.visualSeries("b"))


def _own(c):
    assert c.addVisualFilterRule("b", c._active_model_table_id(), "Region", "equals", "R0", "", "", "and"), c.statusMessage


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_oi581_an_own_filter_matching_some_rows(field, size):
    app, c = field[0], field[size]
    _slicer(app, c)
    assert c.set_slicer_range("b", "100", "299"), c.statusMessage
    _own(c)
    assert c.set_slicer_range("b", "0", "599"), c.statusMessage
    assert _card(app, c, "k") == _count(0, 599, "R0"), c.statusMessage


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_oi582_an_own_filter_added_after_the_range_applies_at_once(field, size):
    app, c = field[0], field[size]
    _slicer(app, c)
    assert c.set_slicer_range("b", "100", "299"), c.statusMessage
    assert _card(app, c, "k") == _count(100, 299)
    _own(c)
    assert _card(app, c, "k") == _count(100, 299, "R0"), c.statusMessage
    c.add_page()
    c.setActivePage(0)
    assert _card(app, c, "k") == _count(100, 299, "R0"), c.statusMessage


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_oi580_only_the_lower_box_on_a_long_field(field, size):
    app, c = field[0], field[size]
    _slicer(app, c)
    assert c.set_slicer_range("b", "1400", ""), c.statusMessage
    assert _card(app, c, "k") == _count(1400, 2499), c.statusMessage
    assert c.slicerSettings("b")["rangeMax"] == ""
