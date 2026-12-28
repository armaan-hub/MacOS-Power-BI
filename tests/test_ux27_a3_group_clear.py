"""OI-706: large table, a grouped visual whose measure clears a column that is not the grouping column."""
import pytest

from test_ux19_a3_large import pair, sweep

# c has rows only in a region the Region filters below leave out
ROWS = [("a", "N", 100, 1), ("a", "S", 1, 2), ("b", "N", 5, 1), ("b", "S", 60, 1), ("b", "E", 70, 2), ("c", "S", 7, 1)]
DATA = ROWS * 200
MEASURE = "__dax_measure__:AllR"


def want(keep) -> list[list[str]]:
    """Plain Python: the cities the filter leaves; the value of each ignores Region, not the other filters."""
    cities = sorted({c for c, r, _v, q in DATA if keep(r, q)})
    value = lambda city: sum(v for c, r, v, q in DATA if c == city and keep("E", q))  # noqa: E731
    return [[c, f"{value(c):,}"] for c in cities]


def top_two(r: str, _q: int) -> bool:
    totals: dict[str, int] = {}
    for _c, region, v, _q2 in DATA:
        totals[region] = totals.get(region, 0) + v
    return r in sorted(totals, key=lambda k: -totals[k])[:2]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    app, mem, big = pair(tmp_path_factory, ["City", "Region", "Amount", "Qty"],
                         [[c, r, str(v), str(q)] for c, r, v, q in DATA],
                         convert=[("Amount", "whole_number"), ("Qty", "whole_number")])
    assert big._store_tables_loaded()
    for c in (mem, big):
        assert c.create_measure("AllR", "CALCULATE(SUM(sales[Amount]), ALL(sales[Region]))"), c.statusMessage
    return app, mem, big


def rows(app, c, case: str) -> list[list[str]]:
    table = c._active_model_table_id()
    sweep.reset(c)
    sweep.add(c, "table", [("Fields", "City"), ("Fields", MEASURE)], title="v")
    if case.startswith("slicer"):
        column, value = ("Region", "E") if case == "slicerRegion" else ("Qty", "1")
        sweep.add(c, "slicer", [("Fields", column)], title="s")
        c.toggle_cross_filter("s", value)
    c.selectVisual("v")
    if case == "filterRegion":
        assert c.addVisualFilter("v", table, "Region", "E"), c.statusMessage
    if case == "topN":
        assert c.addVisualTopNFilter("v", table, "Region", "top", 2, "Amount"), c.statusMessage
    return sweep.settle(app, c, lambda x: [r["values"] for r in x.visualTableData("v").get("rows", [])])


@pytest.mark.parametrize("case,keep", [
    ("slicerRegion", lambda r, q: r == "E"),
    ("filterRegion", lambda r, q: r == "E"),
    ("slicerQty", lambda r, q: q == 1),
    ("topN", top_two),
])
def test_clear_of_another_column_in_a_grouped_visual(both, case, keep):
    app, mem, big = both
    expected = want(keep)
    assert rows(app, mem, case) == expected
    assert rows(app, big, case) == expected, big.statusMessage


def test_clearing_the_grouping_column_stays_refused(both):
    app, _mem, big = both
    assert big.create_measure("AllC", "CALCULATE(SUM(sales[Amount]), ALL(sales[City]))"), big.statusMessage
    sweep.reset(big)
    sweep.add(big, "table", [("Fields", "City"), ("Fields", "__dax_measure__:AllC")], title="v")
    assert sweep.settle(app, big, lambda x: x.visualTableData("v").get("rows", [])) == []
    assert "ALL or REMOVEFILTERS" in big.statusMessage
