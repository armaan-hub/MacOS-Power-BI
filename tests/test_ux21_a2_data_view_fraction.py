"""UX21.A2 OI-444: a Data view column filter with a fraction on a whole-number column compares the numbers, small and large.

Expected values are plain Python over the synthetic rows."""
from __future__ import annotations

import operator

import pytest

from test_ux19_a3_large import pair

ROWS = [[f"R{i % 3}", "2026-01-02", str(i % 5), "1"] for i in range(500)]
COMPARE = {"equals": operator.eq, "not_equals": operator.ne, "greater_than": operator.gt,
           "greater_than_or_equal": operator.ge, "less_than": operator.lt, "less_than_or_equal": operator.le}


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], ROWS)


def _count(grid) -> int:
    return grid._filtered_rows if hasattr(grid, "_filtered_rows") else len(grid._all_rows)


@pytest.mark.parametrize("value", ["1.5", "-0.5", "2.0", "3"])
@pytest.mark.parametrize("name", list(COMPARE))
def test_a_typed_number_is_compared_as_a_number(both, name, value):
    for label, controller in zip(("memory", "large"), both[1:]):
        grid = controller.dataModel
        assert grid._column_types["Amount"] == "whole_number"
        grid.setColumnFilter("Amount", name, value)
        want = sum(1 for row in ROWS if COMPARE[name](float(row[2]), float(value)))
        assert _count(grid) == want, (label, name, value)
        grid.clearColumnFilter("Amount")
