"""UX20.A2 OI-293: Export data of a large table keeps every value column, or writes no file.

Expected values: the in-memory path on the same rows AND plain Python on those rows."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ux19_a3_large import pair  # noqa: E402


# ---- OI-293: Export data keeps every value column on a large table ----------------------------------------------
@pytest.mark.parametrize("vtype,split", [("ribbon", "Legend"), ("waterfall", "Breakdown"), ("funnel", "Legend"),
                                         ("treemap", "Legend"), ("ribbon", "X-axis"), ("waterfall", "X-axis"),
                                         ("funnel", "X-axis"), ("treemap", "X-axis")])
def test_export_of_a_large_table_keeps_the_second_value_column(tmp_path, tmp_path_factory, vtype, split):
    rows = [[f"R{i % 3}", f"C{i % 4}", "" if i % 3 == 2 and i % 4 == 1 else str(i % 7), str(i % 5 + 1)] for i in range(1200)]
    rows += [["R9", "C0", "", "4"]] * 5  # OI-380: a category whose first value is blank
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    wells = [("X-axis", "Region"), ("Y-axis", "Amount"), ("Y-axis", "Qty"), (split, "E")]
    out = []
    for n, controller in enumerate(both[1:]):
        sweep.reset(controller)
        sweep.add(controller, vtype, wells)
        sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))
        # the page's shared 2 s deadline of the draw has run out by the time of the click
        controller._store_visual_batch_deadline = time.monotonic() - 1
        controller._store_visual_last_end = time.monotonic() + 3600
        path = tmp_path / f"{n}.csv"
        assert controller.export_visual_data_path("v", path), controller.statusMessage
        out.append(path.read_text("utf-8-sig").splitlines())
    assert out[1] == out[0]
    assert out[1][0].split(",")[-1] == "Qty"
    want: dict[str, int] = {}
    for row in rows:
        want[row[0]] = want.get(row[0], 0) + int(row[3])
    assert {line.split(",")[0]: int(line.split(",")[-1]) for line in out[1][1:]} == want


def test_a_refused_export_probe_writes_no_file(tmp_path, tmp_path_factory, monkeypatch):
    rows = [[f"R{i % 3}", f"C{i % 4}", str(i % 7), "1"] for i in range(900)]
    app, _memory, large = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    sweep.reset(large)
    sweep.add(large, "funnel", [("X-axis", "Region"), ("Y-axis", "Amount"), ("Y-axis", "Qty")])
    sweep.settle(app, large, lambda c: c.visualSeries("v"))
    route = large._dax_route()
    real = large._store_all_grains

    def refuse_the_probe(*args, **kwargs):
        if "deadline" in kwargs and kwargs["deadline"] is None and "reader" not in kwargs:  # the export's own read
            return route.RouteRefusal("Too slow today.", "test", route.CODE_BUSY)
        return real(*args, **kwargs)

    monkeypatch.setattr(large, "_store_all_grains", refuse_the_probe)
    path = tmp_path / "out.csv"
    assert not large.export_visual_data_path("v", path)
    assert large.statusMessage == "Could not export data: Too slow today."
    assert not path.exists()


def test_a_read_refused_before_the_query_writes_no_file(tmp_path, tmp_path_factory):
    """Review 2 of UX19.A3: the funnel with Y-axis Amount + Region over X-axis Region wrote only Region,Amount."""
    rows = [[f"R{i % 8}", f"C{i % 4}", str(i % 7), "1"] for i in range(900)]
    app, memory, large = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    for controller in (memory, large):
        sweep.reset(controller)
        sweep.add(controller, "funnel", [("X-axis", "Region"), ("Y-axis", "Amount"), ("Y-axis", "Region")])
        sweep.settle(app, controller, lambda c: c.visualSeries("v"))
    assert memory.export_visual_data_path("v", tmp_path / "small.csv")
    assert (tmp_path / "small.csv").read_text("utf-8-sig").splitlines()[0] == "Region,Amount,Region"
    path = tmp_path / "large.csv"
    assert not large.export_visual_data_path("v", path), path.read_text("utf-8-sig")
    assert large.statusMessage.startswith("Could not export data: ") and "one field" in large.statusMessage
    assert not path.exists()


@pytest.mark.parametrize("vtype", ["ribbon", "waterfall", "funnel", "treemap"])
def test_the_second_value_column_keeps_the_visual_filter(tmp_path, tmp_path_factory, vtype):
    rows = [[f"R{i % 3}", f"C{i % 4}", str(i % 7), str(i % 5 + 1)] for i in range(1200)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    want: dict[str, tuple[int, int]] = {}
    for region, member, amount, qty in rows:
        if member == "C1":
            have = want.get(region, (0, 0))
            want[region] = (have[0] + int(amount), have[1] + int(qty))
    for n, controller in enumerate(both[1:]):
        sweep.reset(controller)
        sweep.add(controller, vtype, [("X-axis", "Region"), ("Y-axis", "Amount"), ("Y-axis", "Qty")])
        table = controller._active_model_table_id()
        assert controller.addVisualFilterRule("v", table, "E", "equals", "C1", "", "", "and"), controller.statusMessage
        sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))
        path = tmp_path / f"{n}.csv"
        assert controller.export_visual_data_path("v", path), controller.statusMessage
        lines = [line.split(",") for line in path.read_text("utf-8-sig").splitlines()[1:]]
        assert {line[0]: (int(line[-2]), int(line[-1])) for line in lines} == want, n

