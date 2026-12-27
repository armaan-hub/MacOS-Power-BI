"""UX24.A3 OI-562: Highlight on a large table. 900 rows: City = c{i % 5}, Grp = g{i % 3} (g2 has no c0 row), Amount = i % 7.
The chart keeps its full bars; the highlight series is the part of the picked rows. Expected: plain Python."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [(f"c{i % 5}", f"g{i % 3}" if not (i % 3 == 2 and i % 5 == 0) else "g0", i % 7) for i in range(900)]


def _sums(keep=lambda r: True):
    out: dict[str, float] = {}
    for row in ROWS:
        if keep(row):
            out[row[1]] = out.get(row[1], 0) + row[2]
    return out


@pytest.fixture(scope="module")
def table(tmp_path_factory):
    return pair(tmp_path_factory, ["City", "Grp", "Amount", "Qty"], [[c, g, str(a), "1"] for c, g, a in ROWS],
                convert=[("Amount", "whole_number")])


def _read(app, c, method, title="g"):
    return {str(p["label"]): float(p["value"])
            for p in sweep.settle(app, c, lambda x: getattr(x, method)(title)) if float(p["value"])}


def _reset(c):
    sweep.reset(c)
    c._active_page()["visual_interactions"] = []  # the shared reset leaves the removed visuals' modes behind


def _page(app, c, kind="column"):
    _reset(c)
    sweep.add(c, "slicer", [("Fields", "City")], title="s")
    sweep.add(c, kind, [("X-axis", "Grp"), ("Y-axis", "Amount")], title="g")
    c.set_visual_interaction("s", "g", "highlight")


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("case", ["plain", "page_filter", "top_n", "two_sources", "cleared"])
def test_highlight(table, case, size):
    app, c = table[0], table[size]
    _page(app, c)
    shown = keep = lambda r: True
    if case == "page_filter":
        assert c.addPageFilterRule(c._active_model_table_id(), "Grp", "not_equals", "g1", "", "", "and"), c.statusMessage
        shown = keep = lambda r: r[1] != "g1"
    elif case == "top_n":
        assert c.addVisualTopNFilter("g", c._active_model_table_id(), "Grp", "top", 2, "Amount"), c.statusMessage
        top = sorted(_sums(), key=_sums().get, reverse=True)[:2]
        shown = keep = lambda r: r[1] in top
    elif case == "two_sources":
        sweep.add(c, "slicer", [("Fields", "Grp")], title="f")
        c.toggle_cross_filter("f", "g2")
        shown = keep = lambda r: r[1] == "g2"
    c.toggle_cross_filter("s", "c0")
    assert c._cross_filters.get("s") == ["c0"], c.statusMessage
    if case == "cleared":
        c.toggle_cross_filter("s", "c0")
        assert c.visualHighlightSeries("g") == []
        assert _read(app, c, "visualSeries") == _sums()
        return
    assert _read(app, c, "visualSeries") == _sums(shown), c.statusMessage
    assert _read(app, c, "visualHighlightSeries") == _sums(lambda r: keep(r) and r[0] == "c0"), c.statusMessage


@pytest.mark.parametrize("kind", ["column", "bar", "line", "area", "pie", "donut", "funnel", "treemap", "waterfall", "ribbon",
                                  "stackedColumn", "clusteredBar", "lineClusteredColumn", "kpi", "card", "gauge", "table",
                                  "matrix", "multiRowCard", "scatter"])
def test_every_type_draws_the_same_highlight_in_both_sizes(table, kind):
    found = []
    for size in (1, 2):
        app, c = table[0], table[size]
        _reset(c)
        sweep.add(c, "slicer", [("Fields", "City")], title="s")
        wells = {
            "card": [("Fields", "Amount")], "gauge": [("Value", "Amount")], "multiRowCard": [("Fields", "Grp"), ("Fields", "Amount")],
            "table": [("Fields", "Grp"), ("Fields", "Amount")], "matrix": [("Rows", "Grp"), ("Values", "Amount")],
            "kpi": [("Trend axis", "Grp"), ("Indicator", "Amount")], "pie": [("Legend", "Grp"), ("Y-axis", "Amount")],
            "donut": [("Legend", "Grp"), ("Y-axis", "Amount")], "scatter": [("Details", "Grp"), ("X-axis", "Amount"), ("Y-axis", "Qty")],
            "lineClusteredColumn": [("X-axis", "Grp"), ("Column Y-axis", "Amount")],
        }.get(kind, [("X-axis", "Grp"), ("Y-axis", "Amount")])
        sweep.add(c, kind, wells, title="g")
        c.set_visual_interaction("s", "g", "highlight")
        c.toggle_cross_filter("s", "c0")
        read = {"card": lambda x: x.visualCardData("g")["value"], "scatter": lambda x: x.visualScatterData("g", True)}.get(
            kind, lambda x: x.visualHighlightSeries("g"))
        found.append(sweep.settle(app, c, read))
        assert "Highlight interactions" not in c.statusMessage
    assert found[0] == found[1], c.statusMessage


@pytest.mark.parametrize("kind", ["lineClusteredColumn"])  # a stacked combo has no large form at all
def test_the_line_of_a_combo_is_highlighted_in_both_sizes(table, kind):
    found = []
    for size in (1, 2):
        app, c = table[0], table[size]
        _reset(c)
        sweep.add(c, "slicer", [("Fields", "City")], title="s")
        sweep.add(c, kind, [("X-axis", "Grp"), ("Column Y-axis", "Amount"), ("Line Y-axis", "Qty")], title="g")
        c.set_visual_interaction("s", "g", "highlight")
        c.toggle_cross_filter("s", "c0")
        found.append((sweep.settle(app, c, lambda x: x.visualHighlightSeries("g")),
                      sweep.settle(app, c, lambda x: x.visualLineHighlightSeries("g"))))
    assert found[0] == found[1] and all(found[0]), c.statusMessage


def test_a_large_scatter_with_no_pick_leaves_the_status_line(table):
    """OI-563: the window also asks for the highlight points; with no pick that is nothing, not a refusal."""
    app, c = table[0], table[2]
    _reset(c)
    sweep.add(c, "scatter", [("Details", "Grp"), ("X-axis", "Amount"), ("Y-axis", "Qty")], title="g")
    sweep.settle(app, c, lambda x: x.visualScatterData("g", False))
    c._reset_silent_refusal_notice()
    c._set_status("Added visual g")
    assert c.visualScatterData("g", True) == []
    assert c.statusMessage == "Added visual g"
