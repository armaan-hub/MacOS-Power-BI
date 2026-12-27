"""UX24.B1 OI-528: hierarchy pick refusals. Expected values: plain Python on the rows."""
from __future__ import annotations

import pytest

from analytics_studio.controller import _CROSSED_PICK_REFUSAL
from test_ux19_a3_large import pair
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


def test_a_slicer_pick_still_narrows_the_check_of_one_of_two_hierarchy_charts(tmp_path_factory):
    """Above 10,000 axis combinations the rows are readable only because the slicer's pick narrows them."""
    rows = [[("North", "South")[i % 2], f"C{i // 2}", f"S{i % 2}", "1", "1"] for i in range(12000)]
    both = pair(tmp_path_factory, ["Region", "City", "Shop", "Amount", "Qty"], rows)
    app, c = both[0], both[2]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")], title="s")
    sweep.add(c, "column", [("X-axis", "Shop"), ("X-axis", "Region"), ("Y-axis", "Amount")], title="b")
    sweep.add(c, "slicer", [("Fields", "City")], title="pick")
    c.toggle_cross_filter("pick", "C0")
    c.toggle_cross_filter("pick", "C1")
    for title in ("s", "b"):
        c.selectVisual(title)
        c.drillExpandAll()
        c.selectVisual("")
        sweep.settle(app, c, lambda x, t=title: x.visualSeries(t))
    c.toggle_cross_filter("b", "S0 North")
    c.toggle_cross_filter("s", "North C0")
    c.toggle_cross_filter("s", "South C1")
    assert c.statusMessage == _CROSSED_PICK_REFUSAL
    assert c._cross_filters.get("s") == ["North C0"]
    sweep.settle(app, c, lambda x: x.visualSeries("s"))  # the requery runs on a worker (OI-529)


def test_a_crossed_pick_is_refused_when_the_other_hierarchy_pick_narrows_the_rows(tmp_path_factory):
    """12,000 rows: chart s is readable only because b's pick narrows it (UX24.B1 review 3)."""
    rows = [[("North", "South")[i % 2], f"C{i // 2}", f"S{(i // 2) % 2}", f"K{i // 6000}", "1", "1"] for i in range(12000)]
    both = pair(tmp_path_factory, ["Region", "City", "Shop", "Kind", "Amount", "Qty"], rows)
    app, c = both[0], both[2]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")], title="s")
    sweep.add(c, "column", [("X-axis", "Shop"), ("X-axis", "Kind"), ("Y-axis", "Amount")], title="b")
    for title in ("s", "b"):
        c.selectVisual(title)
        c.drillExpandAll()
        c.selectVisual("")
        sweep.settle(app, c, lambda x, t=title: x.visualSeries(t))
    c.toggle_cross_filter("b", "S0 K0")
    c.toggle_cross_filter("s", "North C0")
    c.toggle_cross_filter("s", "South C2")
    assert c.statusMessage == _CROSSED_PICK_REFUSAL
    assert c._cross_filters.get("s") == ["North C0"]
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
