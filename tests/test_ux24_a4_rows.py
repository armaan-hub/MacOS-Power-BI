"""UX24.A4: visual Top N on a highlighted chart. Expected values: plain Python on the rows below, in memory and large."""
from __future__ import annotations

import pytest

from analytics_studio.controller import _visual_measure_binding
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


# ---- OI-589: the totals of a matrix with a visual Top N count the kept members only --------------------------------
MATRIX_ROWS = [(f"c{i % 5}", f"g{i % 3}", i % 7 + i % 5) for i in range(3000)]
MEASURES = {"Total Amount": ("SUM(sales[Amount])", sum), "Mean Amount": ("AVERAGE(sales[Amount])", lambda v: sum(v) / len(v))}


def _matrix_want(fold, wells):
    cities = {}
    for city, _, amount in MATRIX_ROWS:
        cities[city] = cities.get(city, 0) + amount
    top = sorted(cities, key=lambda name: (-cities[name], name))[:2]
    at = {"City": 0, "Grp": 1}
    cells = {}
    for row in MATRIX_ROWS:
        if row[0] in top:
            for r in (row[at[wells["Rows"]]], "Total"):
                for c in ((row[at[wells["Columns"]]], "Total") if "Columns" in wells else ("",)):
                    cells.setdefault((r, c), []).append(row[2])
    return {key: fold(values) for key, values in cells.items()}


@pytest.fixture(scope="module")
def matrix(tmp_path_factory):
    both = pair(tmp_path_factory, ["City", "Grp", "Amount", "Qty"], [[c, g, str(a), "1"] for c, g, a in MATRIX_ROWS],
                convert=[("Amount", "whole_number")])
    for controller in both[1:]:
        for name, (expression, _) in MEASURES.items():
            assert controller.create_measure(name, expression), controller.statusMessage
    return both


@pytest.mark.parametrize("size", SIZES, ids=["memory", "large"])
@pytest.mark.parametrize("measure", list(MEASURES))
@pytest.mark.parametrize("wells", [{"Rows": "City"}, {"Rows": "City", "Columns": "Grp"}, {"Rows": "Grp", "Columns": "City"},
                                   {"Rows": "Grp"}], ids=["rows", "rows-cols", "cols", "other"])
def test_matrix_totals_follow_the_visual_top_n(matrix, wells, measure, size):
    app, c = matrix[0], matrix[size]
    sweep.reset(c)
    sweep.add(c, "matrix", [*wells.items(), ("Values", _visual_measure_binding(measure))], title="m",
              props={"matrix_row_subtotals": True, "matrix_column_subtotals": True})
    assert c.addVisualTopNFilter("m", c._active_model_table_id(), "City", "top", 2, "Amount"), c.statusMessage
    data = sweep.settle(app, c, lambda x: x.visualMatrixData("m"))
    headers = data["columns"][1:] if "Columns" in wells else [""]
    got = {(row["category"], head): float(str(text).replace(",", ""))
           for row in data["rows"] for head, text in zip(headers, row["values"][1:]) if text != ""}
    assert got == pytest.approx(_matrix_want(MEASURES[measure][1], wells), abs=0.005), data
