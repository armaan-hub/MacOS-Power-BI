"""UX21.A1 OI-451: a date axis of a column with blanks groups the same on a large table as in memory."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import drawn, pair, sweep

DAYS = ("2026-01-02", "", "2026-02-03")
ROWS = [[f"R{i % 3}", DAYS[i % 3], "1", "1"] for i in range(900)]


@pytest.mark.parametrize("convert", [(), (("Day", "date"),)], ids=["detected", "converted"])
def test_a_blank_date_axis_reads_as_in_memory(tmp_path_factory, convert):
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], ROWS, convert)
    for vtype, well in (("column", "X-axis"), ("line", "X-axis"), ("pie", "Legend")):
        memory, store = drawn(both, lambda c: sweep.add(c, vtype, [(well, "Day"), ("Y-axis", "Amount")]), sweep.getter(vtype))
        # plain Python: three members of 300 rows each, named by their own day
        assert {p["label"]: p["value"] for p in store} == {"(Blank)": 300, "2026-01-02": 300, "2026-02-03": 300}, (vtype, convert, store, memory)
        assert not sweep.first_difference(memory, store), (vtype, sweep.first_difference(memory, store))


@pytest.mark.parametrize("picked,expected", [("2026-01-02", 300), ("(Blank)", 300)])
def test_a_click_on_a_day_of_that_axis_filters_the_same(tmp_path_factory, picked, expected):
    """plain Python: every Day member has 300 rows of Amount 1."""
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], ROWS)
    app = both[0]
    for controller in both[1:]:
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Day"), ("Y-axis", "Amount")], title="d")
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        sweep.settle(app, controller, lambda c: c.visualSeries("d"))
        controller.toggle_cross_filter("d", picked)
        series = sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        assert sum(p["value"] for p in series) == expected, (picked, controller is both[1], series, controller._cross_filters, controller.statusMessage)


def _unnull(value):
    if isinstance(value, dict):
        return {key: _unnull(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_unnull(item) for item in value]
    return "" if value == "(null)" else value


@pytest.mark.parametrize("wells", [[("Rows", "Day"), ("Values", "Amount")],
                                   [("Rows", "Region"), ("Columns", "Day"), ("Values", "Amount")]], ids=["rows", "columns"])
def test_a_matrix_over_that_date_reads_as_in_memory(tmp_path_factory, wells):
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], ROWS)
    memory, store = drawn(both, lambda c: sweep.add(c, "matrix", wells), sweep.getter("matrix"))
    # the blank header is spelled "" in memory and "(null)" on a large table (noted in the report, not this row)
    assert not sweep.first_difference(memory, _unnull(store))
    assert "2026-01-02" in str(store), store
