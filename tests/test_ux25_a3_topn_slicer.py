"""UX25.A3 OI-540: a Between slicer with a Top N of its own filters the other visuals by its two bounds; the Top N filters the
slicer's own list only. Expected: plain Python on the rows below, in memory and on a large table."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep
from test_ux23_a2_table import _card, _reset, _style

ROWS = [(f"R{i % 3}", i % 1500) for i in range(3000)]


def _count(low, high, region=None):
    return sum(1 for r, n in ROWS if low <= n <= high and (region is None or r == region))


@pytest.fixture(scope="module")
def field(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], [[r, str(n), "1", "1"] for r, n in ROWS],
                convert=[("N", "whole_number"), ("Amount", "whole_number")])


def _build(app, c, top_n_from_a_chart):
    """A Between slicer on N. The app gives a slicer no Top N of its own; a chart keeps its Top N when it becomes a slicer."""
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "column", [("X-axis", "N"), ("Y-axis", "Amount")], title="b")
    if top_n_from_a_chart:
        c.selectVisual("b")
        assert c.addVisualTopNFilter("b", c._active_model_table_id(), "N", "top", 2, "Amount"), c.statusMessage
    c.set_visual_type("b", "slicer")
    _style(c, "b", "Between")
    assert c._has_top_n_filter(c._active_page(), c._slicer_visual("b")) == top_n_from_a_chart
    sweep.settle(app, c, lambda x: x.visualSeries("b"))


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_the_range_is_its_bounds_with_a_top_n_own_filter(field, size):
    app, c = field[0], field[size]
    _build(app, c, True)
    assert c.addPageFilterRule(c._active_model_table_id(), "Region", "equals", "R0", "", "", "and"), c.statusMessage
    assert c.set_slicer_range("b", "0", "299"), c.statusMessage
    assert _card(app, c, "k") == _count(0, 299, "R0") == 200, (c._cross_filters, c.statusMessage)
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c, "k") == _count(0, 299) == 600, (c._cross_filters, c.statusMessage)
