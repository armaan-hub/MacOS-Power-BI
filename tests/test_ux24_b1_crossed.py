"""UX24.B1 OI-528: hierarchy pick refusals. Expected values: plain Python on the rows."""
from __future__ import annotations

import pytest

from analytics_studio.controller import _CROSSED_PICK_REFUSAL
from test_ux24_b1_drill_pick import ROWS, SIZES, _card, _labels, _setup, _step, built, sweep  # noqa: F401

CROSSED = {"s": ["R0 C0", "R1 C1"], "b": ["S0 R0", "S1 R1"]}


def _two_charts(built, size):
    app, c = _setup(built, size, "column", 2)
    sweep.add(c, "column", [("X-axis", "Shop"), ("X-axis", "Region"), ("Y-axis", "Amount")], title="b")
    c.drillExpandAll()
    c.selectVisual("")
    _step(c, "drillExpandAll")
    for title in CROSSED:
        sweep.settle(app, c, lambda x, t=title: x.visualSeries(t))
    return app, c


@pytest.mark.parametrize("size", SIZES)
def test_the_crossed_sentence_goes_with_the_next_click_that_works(built, size):
    app, c = _two_charts(built, size)
    c.toggle_cross_filter("s", "R0 C0")
    c.toggle_cross_filter("s", "R1 C1")
    assert c.statusMessage == _CROSSED_PICK_REFUSAL
    c.toggle_cross_filter("s", "R0 C1")  # R0 with C0 and C1: one filter per field says it
    assert c._cross_filters["s"] == ["R0 C0", "R0 C1"], c.statusMessage
    assert c.statusMessage != _CROSSED_PICK_REFUSAL
    want = sum(1 for r in ROWS if r[0] == "R0" and r[1] in ("C0", "C1"))
    assert _card(app, c) == want


@pytest.mark.parametrize("order", [("s", "b"), ("b", "s")], ids=["s-first", "b-first"])
@pytest.mark.parametrize("size", SIZES)
def test_new_data_that_crosses_both_picks_clears_both(built, size, order):
    """The state a data reload leaves: two picks that were fine and now are both crossed."""
    app, c = _two_charts(built, size)
    for title in order:
        c._cross_filters[title] = list(CROSSED[title])
    c._pick_rows_cache.clear()
    c._refresh_report()
    total = _card(app, c)
    assert (c._cross_filters, total) == ({}, 900), c.statusMessage
    assert c.statusMessage == _CROSSED_PICK_REFUSAL
