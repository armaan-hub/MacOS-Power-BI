"""UX29.A1 OI-744: an all-blank Legend and no value field: a small table draws the rows per category, as a large one."""
import csv
from collections import Counter

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [[f"R{i % 3}", "", "1", "2"] for i in range(900) if not (i % 3 == 2 and i % 2)]
RIGHT = sorted((region, float(count)) for region, count in Counter(row[0] for row in ROWS).items())


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], ROWS)


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("kind", ["column", "bar", "line", "area", "funnel", "waterfall", "treemap"])
def test_an_all_blank_legend_without_value_draws_the_rows_per_category(both, kind, size):
    controller = both[size]
    sweep.reset(controller)
    well = "Breakdown" if kind == "waterfall" else "Legend"
    sweep.add(controller, kind, [("X-axis", "Region"), (well, "E")])
    series = sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))
    assert sorted((row["label"], row["value"]) for row in series) == RIGHT


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_a_legend_that_is_not_blank_is_left_as_it_was(tmp_path_factory, size):
    rows = [[f"R{i % 3}", "" if i % 2 else "x", "1", "2"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    controller = both[size]
    sweep.reset(controller)
    sweep.add(controller, "column", [("X-axis", "Region"), ("Legend", "E")])
    assert sweep.settle(both[0], controller, lambda c: c.visualSeries("v")) == []  # as before: not measured (OI-750)


@pytest.fixture(scope="module", params=["text", "date", "decimal_number", "whole_number", "boolean"])
def typed(request, tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], ROWS, convert=[("E", request.param)])


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_an_all_blank_typed_legend_draws_and_exports_the_rows_per_category(typed, size, tmp_path):
    controller = typed[size]
    sweep.reset(controller)
    sweep.add(controller, "column", [("X-axis", "Region"), ("Legend", "E")])
    series = sweep.settle(typed[0], controller, lambda c: c.visualSeries("v"))
    assert sorted((row["label"], row["value"]) for row in series) == RIGHT
    path = tmp_path / "v.csv"
    assert controller.export_visual_data_path("v", path), controller.statusMessage
    with path.open(encoding="utf-8-sig", newline="") as handle:
        written = list(csv.reader(handle))[1:]
    assert sorted((row[0], float(row[-1])) for row in written) == RIGHT
