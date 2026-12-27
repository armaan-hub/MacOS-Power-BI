"""UX24.A4: visual Top N on a highlighted chart. Expected values: plain Python on the rows below, in memory and large."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [(f"c{i % 5}", f"g{i % 3}", i % 7) for i in range(6000)]
SIZES = (1, 2)


def _sums(keep=lambda r: True):
    out = {}
    for row in ROWS:
        if keep(row):
            out[row[1]] = out.get(row[1], 0.0) + row[2]
    return out


TOP = sorted(_sums(), key=_sums().get, reverse=True)[:2]


@pytest.fixture(scope="module")
def table(tmp_path_factory):
    return pair(tmp_path_factory, ["City", "Grp", "Amount", "Qty"], [[c, g, str(a), "1"] for c, g, a in ROWS],
                convert=[("Amount", "whole_number")])


def _read(app, c, method):
    return {str(p["label"]): float(p["value"])
            for p in sweep.settle(app, c, lambda x: getattr(x, method)("g")) if float(p["value"])}


@pytest.mark.parametrize("size", SIZES, ids=["memory", "large"])
@pytest.mark.parametrize("kind", ["column", "bar", "line", "pie", "treemap", "funnel"])
def test_top_n_of_a_highlighted_chart_ranks_all_rows(table, kind, size):
    app, c = table[0], table[size]
    sweep.reset(c)
    c._active_page()["visual_interactions"] = []
    sweep.add(c, "slicer", [("Fields", "City")], title="s")
    wells = [("Legend", "Grp"), ("Y-axis", "Amount")] if kind == "pie" else [("X-axis", "Grp"), ("Y-axis", "Amount")]
    sweep.add(c, kind, wells, title="g")
    c.set_visual_interaction("s", "g", "highlight")
    c.selectVisual("g")
    assert c.addVisualTopNFilter("g", c._active_model_table_id(), "Grp", "top", 2, "Amount"), c.statusMessage
    for city in ("c0", "c1"):
        c.toggle_cross_filter("s", city)
    assert sorted(c._cross_filters.get("s")) == ["c0", "c1"], c.statusMessage
    assert _read(app, c, "visualSeries") == {k: v for k, v in _sums().items() if k in TOP}, c.statusMessage
    want = {k: v for k, v in _sums(lambda r: r[0] in ("c0", "c1")).items() if k in TOP}
    assert want == {"g0": 2400, "g1": 2398}
    assert _read(app, c, "visualHighlightSeries") == want, c.statusMessage
