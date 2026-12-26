"""UX20.A2 OI-421: a column without one value, in a slicer and in the page filter list, small = large = plain Python.

Plain Python: when every row of E is blank, the blank pick keeps all 900 rows; with one value, the blank pick keeps
899 and the value keeps 1; un-picking gives 900 again."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import store_sweep as sweep  # noqa: E402

VALUES = {"date": "2026-01-02", "datetime": "2026-01-02 10:00:00", "boolean": "true", "whole_number": "7",
          "decimal_number": "2.5", "text": "zz"}
ROWS = 900


def build(folder, value):
    rows = [[f"R{i % 3}", value if i == 5 else "", "1", "1"] for i in range(ROWS)]
    saved, sweep.HEADERS = sweep.HEADERS, ["Region", "E", "Amount", "Qty"]
    try:
        return sweep.build_controllers(folder, rows)
    finally:
        sweep.HEADERS = saved


def total(app, controller):
    return sum(p["value"] for p in sweep.settle(app, controller, lambda c: c.visualSeries("v")))


def chart(controller):
    sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])


def check(app, controller, value):
    """(slicer labels, slicer picks, list labels, page filter picks) as plain numbers of rows."""
    sweep.reset(controller)
    sweep.add(controller, "slicer", [("Fields", "E")], title="s")
    items = sweep.settle(app, controller, lambda c: c.slicerItems("s", ""))
    chart(controller)
    picks = []
    for item in items:
        controller._set_status("")
        controller.toggle_cross_filter("s", item["label"])
        picked = total(app, controller)
        assert "cannot" not in controller.statusMessage, controller.statusMessage
        controller.toggle_cross_filter("s", item["label"])
        picks.append((picked, total(app, controller)))
    table = controller._active_model_table_id()
    listed = controller.pageFilterValues(table, "E")
    page = []
    for item in listed:
        sweep.reset(controller)
        chart(controller)
        assert controller.addPageFilter(table, "E", item["value"]), controller.statusMessage
        page.append(total(app, controller))
    return [i["label"] for i in items], picks, [i["label"] for i in listed], page


@pytest.mark.parametrize("kind", list(VALUES))
def test_an_all_blank_column(tmp_path, kind):
    app, memory, store = build(tmp_path, "")
    try:
        if kind != "text":
            for controller in (memory, store):
                assert controller.setColumnType("E", kind), controller.statusMessage
                deadline = time.monotonic() + 60
                while controller._large_import_job is not None:
                    assert time.monotonic() < deadline
                    app.processEvents()
                    time.sleep(0.01)
        null = "" if kind == "text" else "(null)"
        want = ([null], [(ROWS, ROWS)], ["(Empty text)" if kind == "text" else "(Null)"], [ROWS])
        assert check(app, memory, "") == want
        assert check(app, store, "") == want
    finally:
        store._close_project_store()


@pytest.mark.parametrize("kind", list(VALUES))
def test_one_value_beside_the_blanks(tmp_path, kind):
    value = VALUES[kind]
    app, memory, store = build(tmp_path, value)
    try:
        want = (["", value], [(ROWS - 1, ROWS), (1, ROWS)], ["(Empty text)", value], [ROWS - 1, 1])
        assert check(app, memory, value) == want
        assert check(app, store, value) == want
    finally:
        store._close_project_store()
