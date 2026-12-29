"""UX29.A1 OI-744: an all-blank Legend and no value field: a small table draws the rows per category, as a large one."""
import csv
import time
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


def _drawn_and_written(both, controller, wells, path):
    sweep.reset(controller)
    sweep.add(controller, "column", wells)
    series = sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))
    assert controller.export_visual_data_path("v", path), controller.statusMessage
    with path.open(encoding="utf-8-sig", newline="") as handle:
        written = list(csv.reader(handle))[1:]
    return (sorted((row["label"], row["value"]) for row in series),
            sorted((row[0], float(row[-1])) for row in written))


@pytest.fixture(scope="module", params=[("text", ""), ("date", "(Blank)")], ids=["text", "date"])
def on_both_wells(request, tmp_path_factory):
    kind, label = request.param
    return pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], ROWS, convert=[("E", kind)]), label


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_an_all_blank_column_on_the_x_axis_and_the_legend_draws_one_bar(on_both_wells, size, tmp_path):
    both, label = on_both_wells
    drawn, written = _drawn_and_written(both, both[size], [("X-axis", "E"), ("Legend", "E")], tmp_path / "v.csv")
    assert drawn == written == [(label, float(len(ROWS)))]


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("x", ["Region", "E"])
def test_a_partly_blank_legend_on_either_axis_is_left_as_it_was(tmp_path_factory, size, x, tmp_path):
    rows = [[f"R{i % 3}", "" if i % 2 else "x", "1", "2"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    assert _drawn_and_written(both, both[size], [("X-axis", x), ("Legend", "E")], tmp_path / "v.csv") == ([], [])


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_a_legend_with_good_and_failed_cells_is_left_as_it_was(tmp_path_factory, size, tmp_path):
    rows = [[f"R{i % 3}", "2024-01-05" if i % 2 else "abc", "1", "2"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows, convert=[("E", "date")])
    wells = [("X-axis", "Region"), ("Legend", "E")]
    assert _drawn_and_written(both, both[size], wells, tmp_path / "v.csv") == ([], [])


def test_a_large_legend_left_with_only_failed_cells_counts_as_blank(tmp_path_factory, tmp_path):
    # A large table refuses a Change type when no value converts (E stays text "abc", which is not blank), so only
    # removing the good rows afterwards leaves a converted column with nothing but failed cells.
    rows = [[f"R{i % 3}", "2024-01-05" if i < 30 else "abc", "1", "2", "good" if i < 30 else "bad"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty", "Keep"], rows, convert=[("E", "date")])
    store = both[2]
    assert store.filterActiveStoreRows("Keep", "equals", "bad"), store.statusMessage
    deadline = time.monotonic() + 60
    while store._large_import_job is not None and time.monotonic() < deadline:
        both[0].processEvents()
        time.sleep(0.01)
    right = sorted((region, float(count)) for region, count in Counter(r[0] for r in rows if r[4] == "bad").items())
    drawn, written = _drawn_and_written(both, store, [("X-axis", "Region"), ("Legend", "E")], tmp_path / "v.csv")
    assert drawn == written == right


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("kind", ["column", "bar", "line", "area"])
def test_an_all_blank_column_on_the_legend_and_the_small_multiples_draws_the_rows_per_category(typed, kind, size, tmp_path):
    """UX29.A3 OI-754."""
    controller = typed[size]
    sweep.reset(controller)
    sweep.add(controller, kind, [("X-axis", "Region"), ("Legend", "E"), ("Small multiples", "E")])
    panels = sweep.settle(typed[0], controller, lambda c: c.visualPanels("v"))["panels"]
    assert [sorted((row["label"], row["value"]) for row in panel["series"]) for panel in panels] == [RIGHT]
    path = tmp_path / "v.csv"
    sweep.settle(typed[0], controller, lambda c: c.export_visual_data_path("v", path))
    assert controller.export_visual_data_path("v", path), controller.statusMessage
    with path.open(encoding="utf-8-sig", newline="") as handle:
        written = list(csv.reader(handle))[1:]
    assert sorted((row[1], float(row[-1])) for row in written) == RIGHT
