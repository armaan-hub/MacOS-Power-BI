"""UX25.A4 OI-588: a Line and stacked column chart on a large table. Expected values are plain Python on the rows below."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [(f"R{i % 3}", "" if i % 7 == 6 else f"C{i % 7}", (i % 11) - 4, i % 5 + 1, "hi" if i % 4 == 0 else "lo")
        for i in range(2100)]
SIZES = ("memory", "large")
SHAPES = {
    "plain": [],
    "legend": [("Column legend", "Region")],
    "line": [("Line Y-axis", "Qty")],
    "legend-line": [("Column legend", "Region"), ("Line Y-axis", "Qty")],
    "panels": [("Small multiples", "Region")],
    "panels-line": [("Small multiples", "Region"), ("Line Y-axis", "Qty")],
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty", "Seg"],
                [[r, c, str(a), str(q), s] for r, c, a, q, s in ROWS],
                convert=[("Amount", "whole_number"), ("Qty", "whole_number")])
    assert both[2]._store_tables_loaded()
    return both


def total(index, keep=lambda r: True):
    out: dict[str, float] = {}
    for row in ROWS:
        if keep(row):
            out[row[1]] = out.get(row[1], 0.0) + row[index]
    return out


def labelled(series):
    return {str(s["label"]): float(s["value"]) for s in series}


def draw(built, size, shape, pick=None):
    app, c = built[0], built[1 + SIZES.index(size)]
    sweep.reset(c)
    c._active_page()["visual_interactions"] = []
    if pick:
        sweep.add(c, "slicer", [("Fields", "Seg")], title="s")
    wells = [("X-axis", "City"), ("Column Y-axis", "Amount"), *SHAPES[shape]]
    if shape.startswith("legend"):  # the large add-field check still refuses this well (OI-588 rest): switch from the sister
        sweep.add(c, "lineClusteredColumn", wells, title="v")
        c.set_visual_type("v", "lineStackedColumn")
    else:
        sweep.add(c, "lineStackedColumn", wells, title="v")
    if pick:
        c.set_visual_interaction("s", "v", pick)
        c.toggle_cross_filter("s", "hi")
    read = lambda x: (x.visualSeries("v"), x.visualLineSeries("v"), x.visualPanels("v"),
                      x.visualHighlightSeries("v"), x.visualLineHighlightSeries("v"))
    for _ in range(3 if pick == "highlight" else 1):
        found = sweep.settle(app, c, read)
    return c, found


@pytest.mark.parametrize("pick", [None, "filter", "highlight"], ids=["nopick", "filter", "highlight"])
@pytest.mark.parametrize("shape", list(SHAPES))
def test_the_large_chart_draws_what_memory_draws(built, shape, pick):
    _m, memory = draw(built, "memory", shape, pick)
    c, large = draw(built, "large", shape, pick)
    keep = (lambda r: r[4] == "hi") if pick == "filter" else (lambda r: True)
    if shape == "panels-line":  # refused in words: visualPanels never asks this chart for its line
        assert not large[0] and not large[1] and not large[2]["panels"], large
        refusal = c._store_visual_spec("v", include_highlights=False, value_well="Y-axis")[1]
        assert refusal == ("v: Small multiples with a line value are not available on this chart "
                           "of a large table yet."), refusal
        assert c.visualErrorMessage("v") == refusal
        return
    if shape.startswith("panels"):
        assert memory[2]["panels"], memory
        for panel in large[2]["panels"]:
            assert labelled(panel["series"]) == total(2, lambda r: r[0] == panel["label"] and keep(r)), c.statusMessage
    else:
        assert labelled(large[0]) == total(2, keep), c.statusMessage
        assert labelled(large[1]) == (total(3, keep) if "line" in shape else {}), c.statusMessage
        if pick == "highlight":
            assert labelled(large[3]) == total(2, lambda r: r[4] == "hi"), (large[3], c.statusMessage)
    for index, name in enumerate(("series", "line", "panels", "highlight", "line highlight")):
        assert not sweep.first_difference(memory[index], large[index]), (name, sweep.first_difference(memory[index], large[index]))


@pytest.mark.xfail(strict=True, reason="OI-588: the large add-field check refuses Column legend; needs _store_well_refusal")
def test_a_column_legend_can_be_added_to_the_large_chart(built):
    c = built[2]
    sweep.reset(c)
    sweep.add(c, "lineStackedColumn", [("X-axis", "City"), ("Column Y-axis", "Amount"), ("Column legend", "Region")], title="v")
    assert c._active_page()["visuals"][-1]["fields"].get("Column legend"), c.statusMessage
