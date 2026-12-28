"""UX26.A4 OI-700: every visual Top N of a visual is applied, each ranked on the rows before any Top N.

Expected values are plain Python on the rows below. NEEDS-PBI-CHECK: the order rule of two visual Top N filters."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

# City: a 101, b 135. Region: N 105, E 70, S 61. Independent (b and N, E) = 75; first only = 135; one after the other = 130.
ROWS = [("a", "N", 100), ("a", "S", 1), ("b", "N", 5), ("b", "S", 60), ("b", "E", 70)] * 1


def kept(city_n: int, region_n: int) -> list[tuple[str, str, int]]:
    def best(index: int, n: int) -> set[str]:
        totals: dict[str, int] = {}
        for row in ROWS:
            totals[row[index]] = totals.get(row[index], 0) + row[2]
        return set(sorted(totals, key=lambda k: (-totals[k], k))[:n])

    cities, regions = best(0, city_n), best(1, region_n)
    return [r for r in ROWS if r[0] in cities and r[1] in regions]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, ["City", "Region", "Amount", "Qty"], [[c, r, str(v), "1"] for c, r, v in ROWS],
                convert=[("Amount", "whole_number")])
    assert both[2]._store_tables_loaded()
    return both


def filtered(c, vtype, fields, filters):
    sweep.reset(c)
    sweep.add(c, vtype, fields, title="v")
    c.selectVisual("v")
    for column, n in filters:
        assert c.addVisualTopNFilter("v", c._active_model_table_id(), column, "top", n, "Amount"), c.statusMessage


@pytest.mark.parametrize("filters", [[("City", 1), ("Region", 2)], [("Region", 2), ("City", 1)]])
@pytest.mark.parametrize("size", ["memory", "large"])
def test_both_top_n_filters_cut_the_chart(built, size, filters):
    app, c = built[0], built[1 if size == "memory" else 2]
    filtered(c, "column", [("X-axis", "City"), ("Y-axis", "Amount")], filters)
    series = sweep.settle(app, c, lambda x: x.visualSeries("v"))
    want: dict[str, float] = {}
    for city, _r, v in kept(1, 2):
        want[city] = want.get(city, 0.0) + v
    assert {str(s["label"]): float(s["value"]) for s in series} == want == {"b": 75.0}


def test_a_matrix_sum_sees_the_rows_both_top_n_kept(built):
    c = built[1]
    filtered(c, "matrix", [("Rows", "City"), ("Values", "Qty")], [("City", 1), ("Region", 2)])
    data = c._visual_matrix_data_core("v")
    assert "2" in str(data["rows"]) and "3" not in str(data["rows"]), data


def test_a_table_and_its_measure_total_keep_the_rows_both_top_n_kept(built):
    app, c = built[0], built[1]
    sweep.reset(c)
    assert c.create_measure("Tot", f"SUM('{c._active_model_table_name()}'[Amount])"), c.statusMessage
    filtered(c, "table", [("Fields", "City"), ("Fields", "__dax_measure__:Tot")], [("City", 1), ("Region", 2)])
    total = sweep.settle(app, c, lambda x: x.visualTableTotals("v"))
    assert sum(v for _c, _r, v in kept(1, 2)) == 75
    assert total["cells"] == ["Total", "75"], total


@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_measure_chart_keeps_the_rows_both_top_n_kept(built, size):
    app, c = built[0], built[1 if size == "memory" else 2]
    sweep.reset(c)
    assert c.create_measure("Tot2", f"SUM('{c._active_model_table_name()}'[Amount])"), c.statusMessage
    filtered(c, "column", [("X-axis", "City"), ("Y-axis", "__dax_measure__:Tot2")], [("City", 1), ("Region", 2)])
    series = sweep.settle(app, c, lambda x: x.visualSeries("v"))
    assert {str(s["label"]): float(s["value"]) for s in series} == {"b": 75.0}, series


def by_city(rows) -> dict[str, float]:
    out: dict[str, float] = {}
    for city, _r, v in rows:
        out[city] = out.get(city, 0.0) + v
    return out


N_ONLY = [r for r in ROWS if r[1] == "N"]  # Region totals N 105, E 70, S 61
B_ONLY = [r for r in ROWS if r[0] == "b"]


@pytest.mark.parametrize("formula, filters, want", [
    ("SUM('{t}'[Amount])", [("Region", 1)], by_city(N_ONLY)),
    ("SUM('{t}'[Amount])", [("City", 1)], by_city(B_ONLY)),
])
@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_measure_chart_with_one_top_n(built, size, formula, filters, want):
    app, c = built[0], built[1 if size == "memory" else 2]
    sweep.reset(c)
    name = f"One{abs(hash((formula, filters[0][0])))}"
    assert c.create_measure(name, formula.format(t=c._active_model_table_name())), c.statusMessage
    filtered(c, "column", [("X-axis", "City"), ("Y-axis", f"__dax_measure__:{name}")], filters)
    series = sweep.settle(app, c, lambda x: x.visualSeries("v"))
    assert {str(s["label"]): float(s["value"]) for s in series} == want, series


@pytest.mark.parametrize("formula, filters, want", [
    ("CALCULATE(SUM('{t}'[Amount]), REMOVEFILTERS('{t}'[Region]))", [("Region", 1)],
     by_city(r for r in ROWS if r[0] in by_city(N_ONLY))),
    ("CALCULATE(SUM('{t}'[Amount]), ALL('{t}'))", [("Region", 1)],
     {city: float(sum(r[2] for r in ROWS)) for city in by_city(N_ONLY)}),
])
def test_a_measure_that_removes_filters_also_removes_the_top_n(built, formula, filters, want):
    test_a_measure_chart_with_one_top_n(built, "memory", formula, filters, want)


@pytest.mark.parametrize("y", ["Amount", "__dax_measure__:Tie"])
def test_a_tie_on_the_grouped_column_keeps_the_first_name(tmp_path_factory, y):
    app, c, _large = pair(tmp_path_factory, ["City", "Region", "Amount", "Qty"],
                          [[city, "N", v, "1"] for city, v in (("b", "5"), ("a", "5"), ("c", "1"))],
                          convert=[("Amount", "whole_number")])
    sweep.reset(c)
    assert c.create_measure("Tie", f"SUM('{c._active_model_table_name()}'[Amount])"), c.statusMessage
    filtered(c, "column", [("X-axis", "City"), ("Y-axis", y)], [("City", 1)])
    series = sweep.settle(app, c, lambda x: x.visualSeries("v"))
    assert {str(s["label"]): float(s["value"]) for s in series} == {"a": 5.0}, series


@pytest.mark.parametrize("fields, filters, want", [
    (["City", "__dax_measure__:TabTot"], [("Region", 2)], [("a", 100), ("b", 75)]),
    (["__dax_measure__:TabTot"], [("Region", 2)], [(None, 175)]),
    (["City", "__dax_measure__:TabTot"], [("City", 1), ("Region", 2)], [("b", 75)]),
    (["City", "__dax_measure__:TabTot"], [("City", 1)], [("b", 135)]),  # a Top N on the grouped column
    (["City", "__dax_measure__:TabTot"], [], [("a", 101), ("b", 135)]),
])
@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_measure_table_rows_keep_the_top_n(built, size, fields, filters, want):
    app, c = built[0], built[1 if size == "memory" else 2]
    sweep.reset(c)
    if "TabTot" not in str([m.get("name") for m in c._project.get("model", {}).get("measures", [])]):
        assert c.create_measure("TabTot", f"SUM('{c._active_model_table_name()}'[Amount])"), c.statusMessage
    filtered(c, "table", [("Fields", f) for f in fields], filters)
    data = sweep.settle(app, c, lambda x: x.visualTableData("v"))
    got = [(row["values"][0] if len(fields) > 1 else None, int(row["values"][-1].replace(",", ""))) for row in data["rows"]]
    assert sorted(got, key=str) == want, data
