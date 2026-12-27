"""UX24.A1 OI-541: a Between range on a field with more values than any list holds keeps the slicer's own filter on
another column, on set, live apply and restore. 6,000 rows: N = i % 2500, Region = R{i % 3}, Qty = 1. Expected: plain Python."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep
from test_ux23_a2_table import _card, _reset, _style

ROWS = [(f"R{i % 3}", i % 2500) for i in range(6000)]
RETURNS = ["reopened", "page"]


def _count(low, high, keep=lambda region: True):
    return sum(1 for region, n in ROWS if low <= n <= high and keep(region))


@pytest.fixture(scope="module")
def long_field(tmp_path_factory):
    rows = [[r, str(n), "1", "1"] for r, n in ROWS]
    return pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], rows, convert=[("N", "whole_number")])


def _slicer(app, c):
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    sweep.settle(app, c, lambda x: x.visualSeries("b"))


def _own(c, column, operator, value):
    assert c.addVisualFilterRule("b", c._active_model_table_id(), column, operator, value, "", "", "and"), c.statusMessage


def _range(c, low, high):
    assert c.set_slicer_range("b", str(low), str(high)), c.statusMessage


def _return(c, how, tmp_path):
    if how == "reopened":
        out = tmp_path / "r.npa"
        assert c._save_to(out), c.statusMessage
        assert c.open_project_path(out), c.statusMessage
    else:
        c.add_page()
        c.setActivePage(0)


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("how", RETURNS)
@pytest.mark.parametrize("order", ["own_first", "own_between"])
def test_a_range_with_an_own_filter_that_matches_every_row(long_field, tmp_path, order, how, size):
    app, c = long_field[0], long_field[size]
    _slicer(app, c)
    if order == "own_first":
        _own(c, "Qty", "equals", "1")
    _range(c, 100, 299)
    assert _card(app, c, "k") == _count(100, 299), c.statusMessage
    if order == "own_between":
        _own(c, "Qty", "equals", "1")
    _range(c, 0, 599)
    assert _card(app, c, "k") == _count(0, 599), c.statusMessage  # 1,800
    _return(c, how, tmp_path)
    assert _card(app, c, "k") == _count(0, 599), c.statusMessage


@pytest.mark.parametrize("how", RETURNS)
def test_a_partial_own_filter_set_before_the_range(long_field, tmp_path, how):
    """Large only: the values left (R1 and R2) are still more than any list holds, so the range is its bounds."""
    app, c = long_field[0], long_field[2]
    _slicer(app, c)
    _own(c, "Region", "not_equals", "R0")
    want = _count(0, 599, lambda region: region != "R0")
    _range(c, 0, 599)
    assert _card(app, c, "k") == want, c.statusMessage
    _return(c, how, tmp_path)
    assert _card(app, c, "k") == want, c.statusMessage


def test_a_partial_own_filter_added_after_the_range(long_field):
    app, c = long_field[0], long_field[2]
    _slicer(app, c)
    _range(c, 0, 599)
    _own(c, "Region", "equals", "R0")
    assert _card(app, c, "k") == _count(0, 599, lambda region: region == "R0"), c.statusMessage


def test_a_top_n_own_filter_still_refuses_the_bounds(long_field):
    app, c = long_field[0], long_field[2]
    _slicer(app, c)
    visual = c._slicer_visual("b")
    page = c._active_page()
    page.setdefault("visual_filters", []).append({
        "visual_name": "b", "table_id": c._active_model_table_id(), "column": "Region", "logic": "and",
        "clauses": [{"operator": "top_n", "value": "1"}]})
    assert not c._range_needs_no_list(visual, "0", "599")
    page["visual_filters"].clear()
