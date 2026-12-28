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


@pytest.mark.parametrize("size", [
    pytest.param("memory", marks=pytest.mark.xfail(strict=True, reason=(
        "older than OI-700 (also with one Top N): in memory a measure ignores a Top N on a column the visual does not group "
        "by; briefs/UX26_late_rank3.md"))),
    "large",
])
def test_a_measure_chart_keeps_the_rows_both_top_n_kept(built, size):
    app, c = built[0], built[1 if size == "memory" else 2]
    sweep.reset(c)
    assert c.create_measure("Tot2", f"SUM('{c._active_model_table_name()}'[Amount])"), c.statusMessage
    filtered(c, "column", [("X-axis", "City"), ("Y-axis", "__dax_measure__:Tot2")], [("City", 1), ("Region", 2)])
    series = sweep.settle(app, c, lambda x: x.visualSeries("v"))
    assert {str(s["label"]): float(s["value"]) for s in series} == {"b": 75.0}, series
