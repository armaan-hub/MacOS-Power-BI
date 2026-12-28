"""UX25.A4 OI-634: a one-field card under a Highlight slicer. Expected values are plain Python on the rows below."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [(f"c{i % 7}", "hi" if i % 3 == 0 else "lo", i % 11 + 1) for i in range(2100)]
SIZES = ("memory", "large")


def number(text) -> float:
    return float(str(text).replace(",", ""))


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, ["City", "Seg", "Amount", "Qty"], [[c, s, str(a), "1"] for c, s, a in ROWS],
                convert=[("Amount", "whole_number")])
    assert both[2]._store_tables_loaded()
    return both


def expected(aggregation, keep):
    values = [a for _c, s, a in ROWS if keep(s)]
    return {"sum": sum(values), "count": len(values), "average": sum(values) / len(values)}[aggregation]


@pytest.mark.parametrize("picks", [["hi"], ["lo"]], ids=["hi", "lo"])
@pytest.mark.parametrize("aggregation", ["sum", "count", "average", "measure"])
@pytest.mark.parametrize("size", SIZES)
def test_the_highlighted_part_of_a_card_is_the_picked_rows(built, size, aggregation, picks):
    app, c = built[0], built[1 + SIZES.index(size)]
    sweep.reset(c)
    c._active_page()["visual_interactions"] = []
    if aggregation == "measure" and not any(m.get("name") == "Tot" for m in c._project["model"].get("measures", [])):
        assert c.create_measure("Tot", f"SUM('{c._active_model_table_name()}'[Amount])"), c.statusMessage
    sweep.add(c, "slicer", [("Fields", "Seg")], title="s")
    sweep.add(c, "card", [("Fields", "__dax_measure__:Tot" if aggregation == "measure" else "Amount")], title="v")
    if aggregation != "measure":
        c.selectVisual("v")
        c.set_field_aggregation("Fields", "Amount", aggregation)
    c.set_visual_interaction("s", "v", "highlight")
    c.toggle_cross_filter("s", picks[0])
    assert c._cross_filters.get("s") == picks, c.statusMessage
    for _ in range(3):  # a large table answers the highlight request after the card
        data = sweep.settle(app, c, lambda x: x.visualCardData("v"))
    kind = "sum" if aggregation == "measure" else aggregation
    assert data["has_highlights"] is True, data
    assert number(data["value"]) == pytest.approx(expected(kind, lambda s: True), abs=0.006), data
    assert number(data["highlight_value"]) == pytest.approx(expected(kind, lambda s: s in picks), abs=0.006), data
