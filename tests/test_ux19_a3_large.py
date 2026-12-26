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


# ---- OI-361: a date/time or time column as slicer, chart axis or table column ------------------------------------
STAMPS = ["2026-01-10T00:00:00", "2025-01-10T23:59:59", "", "2026-01-09T10:30:00", "2026-01-09T10:30:00", "2026-03-08T08:00:00"]
CLOCKS = ["00:00:00", "23:59:59", "", "10:30:00", "12:00:00", "08:00:00"]


@pytest.mark.parametrize("cells,type_name", [(STAMPS, "datetime"), (CLOCKS, "time")])
def test_a_date_time_column_as_slicer_axis_and_table_column(tmp_path_factory, cells, type_name):
    rows = [[f"R{i % 3}", cells[i % 6], str(i % 5), "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    assert both[2]._store_table()["column_types"]["E"] == type_name
    want: dict[str, float] = {}
    for row in rows:
        want[row[1]] = want.get(row[1], 0.0) + float(row[2])
    memory, store = drawn(both, lambda c: sweep.add(c, "slicer", [("Fields", "E")]), lambda c: c.slicerItems("v", ""))
    assert store == memory and sorted(i["label"] for i in store) == sorted(want)
    for vtype, wells in (("column", XY), ("line", XY), ("pie", [("Legend", "E"), ("Y-axis", "Amount")]),
                         ("table", [("Fields", "E"), ("Fields", "Amount")]),
                         ("table", [("Fields", "Region"), ("Fields", "E"), ("Fields", "Amount")]),
                         ("matrix", [("Rows", "E"), ("Values", "Amount")])):
        shown = same(both, vtype, wells)
        if vtype == "column":
            assert {p["label"]: p["value"] for p in shown} == want
    picked = cells[3]

    def pick(c, source, wells):
        sweep.add(c, source, wells, title="s")
        sweep.settle(both[0], c, sweep.getter(source, "s") if source != "slicer" else lambda c: c.slicerItems("s", ""))
        c.toggle_cross_filter("s", picked)
        sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])

    total: dict[str, float] = {}
    for row in rows:
        if row[1] == picked:
            total[row[0]] = total.get(row[0], 0.0) + float(row[2])
    for source, wells in (("slicer", [("Fields", "E")]), ("column", XY)):
        memory, store = drawn(both, lambda c: pick(c, source, wells), sweep.getter("column"))
        assert not sweep.first_difference(memory, store), (source, sweep.first_difference(memory, store), both[2].statusMessage)
        assert {p["label"]: p["value"] for p in store} == total


# ---- OI-360: the Page filters value list of a column with more than 1,000 values --------------------------------
def test_the_page_filter_list_of_many_values_is_the_first_1000_as_in_memory(tmp_path_factory):
    n = 12_000  # over the slicer limit (1,000) and over the number-column group limit (2,000 / 10,000)
    rows = [[f"R{i % 3}", f"v{(i * 7919) % n:05d}" if i % 500 else "", str((i * 7919) % n), "1"] for i in range(n)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    for column, at in (("E", 1), ("Amount", 2)):
        found = []
        for controller in both[1:]:
            table = controller._active_model_table_id()
            found.append((controller.pageFilterValues(table, column),
                          controller.searchPageFilterValues(table, column, "12")))
        memory, store = found
        assert store == memory, (column, both[2].statusMessage)
        want = sorted({row[at] for row in rows}, key=lambda t: ((t or "(Empty text)").casefold(), t))
        assert [i["label"] for i in store[0]] == [t or "(Empty text)" for t in want[:1000]]
        assert [i["label"] for i in store[1]] == [t for t in want if "12" in t][:200]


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
        if not large._store_async:
            return route.RouteRefusal("Too slow today.", "test", route.CODE_BUSY)
        return real(*args, **kwargs)

    monkeypatch.setattr(large, "_store_all_grains", refuse_the_probe)
    path = tmp_path / "out.csv"
    assert not large.export_visual_data_path("v", path)
    assert large.statusMessage == "Could not export data: Too slow today."
    assert not path.exists()


def test_the_page_filter_list_sorted_in_sql_is_the_list_of_python(tmp_path_factory, monkeypatch):
    from analytics_studio.store import dax_route

    words = ["abc", "ABC ", "Abd", "_x", "Zed", "éa", "Éz", "ab", "أب", "", "10", "9"]
    rows = [[f"R{i % 3}", words[i % 12] if i % 7 else f"n{i:05d}", str(i % 1500), "1"] for i in range(9000)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    memory, store = both[1], both[2]
    monkeypatch.setattr(dax_route, "route_distinct_values", lambda *a, **k: pytest.fail("the whole list was read"))
    for column in ("E", "Amount"):
        for search in ("", "AB", "é", "empty", "1"):
            read = lambda c: c.searchPageFilterValues(c._active_model_table_id(), column, search)  # noqa: E731
            assert read(store) == read(memory), (column, search, store.statusMessage)


def test_sql_lower_is_casefold_for_every_character_sorted_in_sql():
    import re

    import duckdb

    from analytics_studio.store import dax_route

    listed = dax_route._LOWER_IS_CASEFOLD.replace("\\x{", "\\u{")
    ranges = re.findall(r"\\(?:x|u\{)([0-9A-F]+)\}?-\\(?:x|u\{)([0-9A-F]+)\}?", listed)
    chars = [chr(n) for low, high in ranges for n in range(int(low, 16), int(high, 16) + 1)]
    assert len(chars) > 400
    low = duckdb.connect().execute("SELECT list_transform(?, x -> lower(x))", [chars]).fetchone()[0]
    assert low == [c.casefold() for c in chars]


# ---- OI-216: the load says where its seconds go (tools/large_timing.py prints them) --------------------------------
def test_a_large_load_writes_the_seconds_of_every_step(tmp_path, tmp_path_factory, monkeypatch):
    import json

    import large_timing

    told_in = tmp_path / "steps.jsonl"
    monkeypatch.setenv("STUDIO_LOAD_STEPS", str(told_in))
    pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], [[f"R{i % 3}", str(i), str(i % 7), "1"] for i in range(900)])
    told = json.loads(told_in.read_text(encoding="utf-8").splitlines()[-1])
    assert set(told) == set(large_timing.LOAD_STEPS) and all(seconds >= 0 for seconds in told.values())
    steps = large_timing.load_steps(9.0, told)
    assert steps["total"] == 9.0
    assert sum(v for k, v in steps.items() if k != "total") == pytest.approx(9.0, abs=0.01)
