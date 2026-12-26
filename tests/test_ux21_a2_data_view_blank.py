"""UX21.A2 OI-444: a blank cell of a number or date column passes none of the four ordering filters, small and large.

The same as the report comparison filter. Expected values are plain Python over the synthetic rows."""
from __future__ import annotations

import operator

import pytest

from test_ux19_a3_large import pair

DAYS = ("2026-01-02", "2026-02-03", "", "2026-03-04")
AMOUNTS = ("-1", "0", "2", "7", "")
ROWS = [[f"R{i % 3}", DAYS[i % 4], AMOUNTS[i % 5], "1"] for i in range(500)]
COMPARE = {"greater_than": operator.gt, "greater_than_or_equal": operator.ge,
           "less_than": operator.lt, "less_than_or_equal": operator.le}


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], ROWS)


@pytest.mark.parametrize("column,value", [("Amount", "0"), ("Amount", "1.5"), ("Amount", "5"), ("Day", "2026-02-03")])
@pytest.mark.parametrize("name", list(COMPARE))
def test_blank_cells_pass_no_ordering_filter(both, name, column, value):
    index = 1 if column == "Day" else 2
    read = str if column == "Day" else float
    want = sum(1 for row in ROWS if row[index] and COMPARE[name](read(row[index]), read(value)))
    for label, controller in zip(("memory", "large"), both[1:]):
        grid = controller.dataModel
        assert grid._column_types[column] == ("date" if column == "Day" else "whole_number")
        grid.setColumnFilter(column, name, value)
        got = grid._filtered_rows if hasattr(grid, "_filtered_rows") else len(grid._all_rows)
        grid.clearColumnFilter(column)
        assert got == want, (label, column, name, value)
