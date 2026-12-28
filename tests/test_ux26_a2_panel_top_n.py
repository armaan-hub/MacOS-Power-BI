"""UX26.A2 OI-639: a Top N on the Small multiples column itself, in memory and on a large table: ties, blanks, negatives.

Expected values are plain Python on the rows below."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

# totals: A 300, B 200, C 100 (two negatives in it), D no number at all, E -500; F ties B at 200
CELLS = {"A": ["100", "100", "100"], "B": ["100", "100"], "F": ["150", "50"], "C": ["150", "-25", "-25"],
         "D": ["", ""], "E": ["-500"]}
ROWS = [(r, f"c{i}", v) for _ in range(200) for r, vs in CELLS.items() for i, v in enumerate(vs)]


def want(direction: str | None, count: int) -> dict[str, dict[str, float]]:
    totals: dict[str, int] = {}
    for region, _c, v in ROWS:
        if v:
            totals[region] = totals.get(region, 0) + int(v)
    if direction is None:
        kept = list(CELLS)
    else:
        sign = -1 if direction == "top" else 1
        kept = sorted(totals, key=lambda r: (sign * totals[r], r))[:count]
    out: dict[str, dict[str, float]] = {r: {} for r in kept}
    for region, city, v in ROWS:
        if region in out and v:
            out[region][city] = out[region].get(city, 0.0) + int(v)
    return out


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], [[r, c, v, "1"] for r, c, v in ROWS],
                convert=[("Amount", "whole_number")])
    assert both[2]._store_tables_loaded()
    return both


def panels_of(built, size, vtype, direction, count):
    app, c = built[0], built[1 if size == "memory" else 2]
    sweep.reset(c)
    value = "Column Y-axis" if vtype.startswith("line") else "Y-axis"
    sweep.add(c, vtype, [("X-axis", "City"), (value, "Amount"), ("Small multiples", "Region")], title="v")
    c.selectVisual("v")
    if direction:
        assert c.addVisualTopNFilter("v", c._active_model_table_id(), "Region", direction, count, "Amount"), c.statusMessage
    panels = sweep.settle(app, c, lambda x: x.visualPanels("v"))["panels"]
    return {p["label"]: {str(s["label"]): float(s["value"]) for s in p["series"]} for p in panels}


@pytest.mark.parametrize("direction,count", [(None, 0), ("top", 1), ("top", 2), ("top", 4), ("bottom", 1), ("bottom", 2)])
@pytest.mark.parametrize("size", ["memory", "large"])
def test_the_panel_top_n_with_a_tie_blanks_and_negatives(built, size, direction, count):
    got, expected = panels_of(built, size, "column", direction, count), want(direction, count)
    if direction is None:  # whether an all-blank panel lists its blank points is not this row
        assert sorted(got) == sorted(expected), got
        got.pop("D"), expected.pop("D")
    assert got == expected


@pytest.mark.parametrize("vtype", ["lineClusteredColumn", "bar"])
def test_the_panel_top_n_reaches_the_other_split_charts(built, vtype):
    assert panels_of(built, "memory", vtype, "top", 1) == want("top", 1)


@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_highlighting_pick_does_not_change_which_panels_the_top_n_keeps(built, size):
    """OI-591's rule: the items of the full bars are kept, also when the pick is a panel outside them."""
    app, c = built[0], built[1 if size == "memory" else 2]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Qty")], title="w")
    sweep.add(c, "column", [("X-axis", "City"), ("Y-axis", "Amount"), ("Small multiples", "Region")], title="v")
    c.selectVisual("v")
    assert c.addVisualTopNFilter("v", c._active_model_table_id(), "Region", "top", 1, "Amount"), c.statusMessage
    c.set_visual_interaction("w", "v", "highlight")
    c.toggle_cross_filter("w", "C")
    assert c._is_highlighted(next(v for v in c._active_page()["visuals"] if v["title"] == "v")), c.statusMessage
    panels = sweep.settle(app, c, lambda x: x.visualPanels("v"))["panels"]
    assert [p["label"] for p in panels] == ["A"], panels
