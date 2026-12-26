"""UX19.A3: large tables. Expected values: the in-memory path on the same rows AND plain Python on those rows."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

XY = [("X-axis", "E"), ("Y-axis", "Amount")]


def pair(tmp_path_factory, headers, rows, convert=()):
    saved = sweep.HEADERS
    sweep.HEADERS = headers
    try:
        both = sweep.build_controllers(tmp_path_factory.mktemp("ux19a3"), rows)
    finally:
        sweep.HEADERS = saved
    app = both[0]
    for controller in both[1:]:
        for column, type_name in convert:
            assert controller.setColumnType(column, type_name), controller.statusMessage
            deadline = time.monotonic() + 100
            while controller._large_import_job is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
    return both


def drawn(both, setup, read):
    """(in memory, large) for the same visual."""
    app, memory, store = both
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        setup(controller)
        out.append(sweep.settle(app, controller, read))
    return out


def same(both, vtype, wells):
    memory, store = drawn(both, lambda c: sweep.add(c, vtype, wells), sweep.getter(vtype))
    assert not sweep.first_difference(memory, store), (vtype, wells, sweep.first_difference(memory, store))
    return memory


# ---- OI-362: a typed column without one value -------------------------------------------------------------------
@pytest.mark.parametrize("type_name", ["date", "boolean", "whole_number"])
def test_an_entirely_blank_typed_column_reads_as_in_memory(tmp_path_factory, type_name):
    rows = [[f"R{i % 3}", "", str(i % 5), "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows, [("E", type_name)])
    memory, store = drawn(both, lambda c: sweep.add(c, "slicer", [("Fields", "E")]), lambda c: c.slicerItems("v", ""))
    assert [i["label"] for i in memory] == ["(null)"]  # plain Python: 900 Null cells are one Null member
    assert store == memory
    for vtype, wells in (("column", XY), ("table", [("Fields", "E"), ("Fields", "Amount")]),
                         ("matrix", [("Rows", "E"), ("Values", "Amount")]),
                         ("matrix", [("Rows", "Region"), ("Columns", "E"), ("Values", "Amount")]),
                         ("column", [("X-axis", "Region"), ("Legend", "E"), ("Y-axis", "Amount")])):
        if type_name == "whole_number" and ("Legend", "E") in wells:
            continue  # a number column as a Legend is another matter (a large table does not take it into the well)
        assert same(both, vtype, wells)


def test_a_partly_blank_date_column_slicer_still_reads_as_in_memory(tmp_path_factory):
    rows = [[f"R{i % 3}", "" if i % 2 else "2026-01-02", str(i % 5), "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows, [("E", "date")])
    memory, store = drawn(both, lambda c: sweep.add(c, "slicer", [("Fields", "E")]), lambda c: c.slicerItems("v", ""))
    assert [i["label"] for i in memory] == ["", "2026-01-02"]
    assert store == memory
