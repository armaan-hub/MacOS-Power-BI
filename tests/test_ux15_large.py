"""UX15.2: large tables. Expected values: the in-memory path on the same rows AND plain Python on those rows."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

SHOTS = Path(__file__).resolve().parents[2] / "ux15_shots" / "ux15_2_png"


def pair(tmp_path_factory, headers, rows):
    saved = sweep.HEADERS
    sweep.HEADERS = headers
    try:
        return sweep.build_controllers(tmp_path_factory.mktemp("ux15"), rows)
    finally:
        sweep.HEADERS = saved


def drawn(both, setup, read):
    """(in memory, large) for the same visual."""
    app, memory, store = both
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        setup(controller)
        out.append(sweep.settle(app, controller, read))
    return out


# ---- OI-180: a text Size on a large table with 30,000 different Size texts --------------------------------------
@pytest.mark.parametrize("vtype,wells", [
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Region"), ("Size", "Tag")]),
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Id"), ("Size", "Tag")]),
    ("map", [("Latitude", "Qty"), ("Longitude", "Qty"), ("Location", "Region"), ("Size", "Tag")]),
])
def test_text_size_with_30000_different_texts_is_left_out_as_in_memory(tmp_path_factory, vtype, wells):
    rows = [[f"R{i % 40}", f"I{i % 150}", str(i % 7), "1", f"tag-{i:05d}"] for i in range(30_000)]
    both = pair(tmp_path_factory, ["Region", "Id", "Amount", "Qty", "Tag"], rows)
    memory, store = drawn(both, lambda c: sweep.add(c, vtype, wells), sweep.getter(vtype))
    assert store, both[2].visualErrorMessage("v")
    assert not sweep.first_difference(memory, store), (sweep.first_difference(memory, store), both[2].statusMessage)
    key = 1 if wells[2][1] == "Id" else 0
    want: dict[str, float] = {}
    for row in rows:
        want[row[key]] = want.get(row[key], 0.0) + float(row[2])
    assert len(store) == len(want)
    if vtype == "scatter":  # UX34.A1 (OI-821): 30,000 texts, one filled cell each: 750 per region, 200 per Id
        assert sorted(p["size"] for p in store) == [200.0 if key == 1 else 750.0] * len(want)


@pytest.mark.parametrize("vtype,wells", [
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Region"), ("Size", "Tag")]),
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Id"), ("Size", "Tag")]),
    ("map", [("Latitude", "Qty"), ("Longitude", "Qty"), ("Location", "Region"), ("Size", "Tag")]),
])
def test_numeric_text_size_with_30000_different_texts_sums_as_in_memory(tmp_path_factory, vtype, wells):
    rows = [[f"R{i % 40}", f"I{i % 150}", str(i % 7), "1", f"{i}.25"] for i in range(30_000)]
    both = pair(tmp_path_factory, ["Region", "Id", "Amount", "Qty", "Tag"], rows)
    memory, store = drawn(both, lambda c: sweep.add(c, vtype, wells), sweep.getter(vtype))
    assert store, both[2].visualErrorMessage("v")
    assert not sweep.first_difference(memory, store), (sweep.first_difference(memory, store), both[2].statusMessage)
    key = 1 if wells[2][1] == "Id" else 0
    want: dict[str, float] = {}
    for row in rows:
        want[row[key]] = want.get(row[key], 0.0) + float(row[4])
    assert sorted(p["size"] for p in store) == pytest.approx(sorted(want.values()))


# ---- OI-262: Top N on a date/time and on a time column ---------------------------------------------------------
STAMPS = ["2026-01-10T00:00:00", "2026-01-10T23:59:59", "", "2026-01-09T10:30:00", "2026-01-09T10:30:00", "2026-01-08T08:00:00"]
CLOCKS = ["00:00:00", "23:59:59", "", "10:30:00", "12:00:00", "08:00:00"]


def _top_n_rows():
    # amounts chosen so that two cells tie (25) and one cell is blank; a cell with no amount is not ranked
    rows = []
    for i in range(240):
        k = i % 6
        rows.append([STAMPS[k], CLOCKS[k], f"C{i % 5}", ["30", "25", "25", "10", "", "5"][k], "1"])
    return rows


@pytest.mark.parametrize("column,cells", [("When", 0), ("Clock", 1)])
@pytest.mark.parametrize("direction,count", [("top", 2), ("top", 3), ("bottom", 2)])
def test_top_n_on_a_date_time_and_a_time_column(tmp_path_factory, column, cells, direction, count):
    rows = _top_n_rows()
    both = pair(tmp_path_factory, ["When", "Clock", "Region", "Amount", "Qty"], rows)
    memory, store = drawn(both, lambda c: (sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")]),
                                           c.addVisualTopNFilter("v", c._active_model_table_id(), column, direction,
                                                                 count, "Amount")),
                          sweep.series())
    totals: dict[str, float] = {}
    for row in rows:
        label = row[cells].strip() or "Unknown"
        if row[3]:
            totals[label] = totals.get(label, 0.0) + float(row[3])
    sign = -1 if direction == "top" else 1
    chosen = sorted(totals, key=lambda name: (sign * totals[name], name.casefold(), name))[:count]
    want: dict[str, float] = {}
    for row in rows:
        if (row[cells].strip() or "Unknown") in chosen and row[3]:
            want[row[2]] = want.get(row[2], 0.0) + float(row[3])
    assert store, both[2].statusMessage
    assert memory == store, (both[2].statusMessage, both[2].visualErrorMessage("v"))
    assert sorted((p["label"], p["value"]) for p in store) == sorted(want.items())


# ---- OI-266: Top N on a column with very many different values ---------------------------------------------------
def _many(tmp_path_factory, n):
    rows = [[f"C{i:07d}", str((i * 7919) % 1000 + 1), "1"] for i in range(n)]
    return rows, pair(tmp_path_factory, ["Region", "Amount", "Qty"], rows)


def test_top_n_on_100000_values_is_ranked_once_off_the_window_thread(tmp_path_factory, monkeypatch):
    import threading

    from analytics_studio.store import dax_route

    rows, both = _many(tmp_path_factory, 100_000)
    app, memory, store = both
    calls: list[str] = []
    real = dax_route.route_top_n

    def spy(*args, **kwargs):
        calls.append(threading.current_thread().name)
        return real(*args, **kwargs)

    monkeypatch.setattr(dax_route, "route_top_n", spy)
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])
    main = threading.current_thread().name
    started = time.monotonic()
    answers = []
    for controller in (memory, store):
        assert controller.addVisualTopNFilter("v", controller._active_model_table_id(), "Region", "top", 3, "Amount")
        answers.append(sweep.settle(app, controller, sweep.series()))
    took = time.monotonic() - started
    totals = {r[0]: float(r[1]) for r in rows}
    chosen = sorted(totals, key=lambda name: (-totals[name], name.casefold(), name))[:3]
    assert answers[0] == answers[1], store.statusMessage
    assert sorted((p["label"], p["value"]) for p in answers[1]) == sorted((c, totals[c]) for c in chosen)
    assert main not in calls[: len(calls)] or calls.count(main) == 0, calls  # no ranking on the window thread
    assert len(calls) == 1, calls  # one ranking for the whole draw (9 before)
    assert took < 4.0, took
    # the same table and filter again: nothing is ranked again; a changed filter ranks again
    before = len(calls)
    sweep.settle(app, store, sweep.series())
    assert len(calls) == before


# ---- OI-202 rest: a date/time or time filter that keeps and drops more than 100,000 different cells ------------------
def _stamp_rows(n):
    from datetime import datetime, timedelta

    base = datetime(2026, 1, 1)
    return [[(base + timedelta(seconds=7 * i)).strftime("%Y-%m-%dT%H:%M:%S"), str(i % 9 + 1), "1"] for i in range(n)]


@pytest.mark.parametrize("operator", ["greater_than_or_equal", "less_than"])
def test_a_date_time_filter_over_250000_different_cells_half_kept(tmp_path_factory, operator):
    rows = _stamp_rows(250_000)
    saved = sweep.HEADERS
    sweep.HEADERS = ["When", "Amount", "Qty"]
    try:
        app, _memory, store = sweep.build_controllers(tmp_path_factory.mktemp("ux15"), rows, with_memory=False)
    finally:
        sweep.HEADERS = saved
    cut = rows[125_000][0]
    sweep.reset(store)
    sweep.add(store, "card", [("Fields", "__dax_measure__:Total")])
    sweep.page_rule("When", operator, cut)(store)
    answer = sweep.settle(app, store, sweep.getter("card"))
    keep = (lambda r: r[0] >= cut) if operator == "greater_than_or_equal" else (lambda r: r[0] < cut)
    want = sum(float(r[1]) for r in rows if keep(r))
    assert answer["value"].replace(",", "") == f"{want:.0f}", (answer, store.statusMessage, want)


def test_a_date_time_filter_with_a_cell_that_holds_the_separator_is_refused_in_words(monkeypatch):
    from analytics_studio.store import dax_route

    class Reader:
        def __init__(self):
            self.cells = [f"a{i}" for i in range(5)] + ["b\x1fc"]

    monkeypatch.setattr(dax_route, "_CELL_FILTER_LITERALS", 1)
    monkeypatch.setattr(dax_route, "_resolve_inputs", lambda project, candidates: (project, candidates))
    monkeypatch.setattr(dax_route, "_model", lambda project: {"tables": [{"name": "t", "source_id": "s"}]})
    monkeypatch.setattr(dax_route, "_store_info_by_source", lambda project, candidates: {"s": ("t_phys", "csv")})
    monkeypatch.setattr(dax_route, "route_column_cells", lambda *a, **k: Reader().cells)
    answer = dax_route.route_cell_filter({}, "When", lambda text: True, project_store=None, candidates=None)
    assert isinstance(answer, dax_route.RowCondition)  # all cells kept: nothing is named
    answer = dax_route.route_cell_filter({}, "When", lambda text: text.startswith(("b", "a0")), project_store=None, candidates=None)
    assert isinstance(answer, dax_route.RouteRefusal) and "cannot be named" in answer.message


# ---- OI-264: a yes/no field shows true / false as in memory -------------------------------------------------------
def _flag_rows(flags=("true", "false", "TRUE", "False", "false")):
    return [[flags[i % len(flags)], f"C{i % 3}", str(i + 1), "1"] for i in range(60)]


FLAG_CASES = [
    ("axis", "column", [("X-axis", "Flag"), ("Y-axis", "Amount")], lambda c: sweep.series()(c)),
    ("slicer", "slicer", [("Fields", "Flag")], lambda c: c.slicerItems("v", "")),
    ("legend", "stackedColumn", [("X-axis", "Region"), ("Legend", "Flag"), ("Y-axis", "Amount")], lambda c: sweep.getter("stackedColumn")(c)),
    ("tooltip", "pie", [("Legend", "Flag"), ("Y-axis", "Amount")], lambda c: c.defaultTooltipContent("v", "true")),
]


@pytest.mark.parametrize("name,vtype,wells,read", FLAG_CASES, ids=[c[0] for c in FLAG_CASES])
def test_a_yes_no_field_shows_true_false_as_in_memory(tmp_path_factory, name, vtype, wells, read):
    rows = _flag_rows()
    both = pair(tmp_path_factory, ["Flag", "Region", "Amount", "Qty"], rows)
    memory, store = drawn(both, lambda c: sweep.add(c, vtype, wells), read)
    assert memory, "the in-memory path drew nothing"
    assert not sweep.first_difference(memory, store), (name, sweep.first_difference(memory, store), memory, store)
    text = repr(store)
    assert "TRUE" not in text and "FALSE" not in text, store
    if name == "axis":
        want: dict[str, float] = {}
        for row in rows:
            want[row[0].lower()] = want.get(row[0].lower(), 0.0) + float(row[2])
        assert sorted((p["label"], p["value"]) for p in store) == sorted(want.items())


def test_a_pick_on_a_yes_no_axis_filters_the_other_visual_as_in_memory(tmp_path_factory):
    rows = _flag_rows()
    both = pair(tmp_path_factory, ["Flag", "Region", "Amount", "Qty"], rows)

    def setup(c):
        sweep.add(c, "column", [("X-axis", "Flag"), ("Y-axis", "Amount")])
        sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="w")
        c.toggle_cross_filter("v", "true")

    memory, store = drawn(both, setup, sweep.series("w"))
    want: dict[str, float] = {}
    for row in rows:
        if row[0].lower() == "true":
            want[row[1]] = want.get(row[1], 0.0) + float(row[2])
    assert memory, "the in-memory path drew nothing"
    assert memory == store, (both[2].statusMessage, both[2].visualErrorMessage("w"))
    assert sorted((p["label"], p["value"]) for p in store) == sorted(want.items())


def test_export_data_of_a_yes_no_axis_says_true_false_as_in_memory(tmp_path_factory):
    rows = _flag_rows()
    both = pair(tmp_path_factory, ["Flag", "Region", "Amount", "Qty"], rows)
    app, memory, store = both
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Flag"), ("Y-axis", "Amount")])
        sweep.settle(app, controller, sweep.series())
        path = tmp_path_factory.mktemp("exp") / "v.csv"
        assert controller.export_visual_data_path("v", path), controller.statusMessage
        out.append(path.read_text(encoding="utf-8"))
    assert out[0] == out[1], out
    assert "TRUE" not in out[1] and "true" in out[1]


# ---- OI-265: a number field on the X-axis of a large table --------------------------------------------------------
@pytest.mark.parametrize("column", ["Qty", "Price"])
def test_a_number_on_the_x_axis_draws_as_in_memory_and_leaves_no_blank_bar(tmp_path_factory, column):
    rows = [[f"C{i % 3}", str(i + 1), str(i % 4 - 1), f"{i % 5}.5" if i % 7 else ""] for i in range(70)]
    both = pair(tmp_path_factory, ["Region", "Amount", "Qty", "Price"], rows)
    memory, store = drawn(both, lambda c: sweep.add(c, "column", [("X-axis", column), ("Y-axis", "Amount")]), sweep.series())
    index = 2 if column == "Qty" else 3
    want: dict[str, float] = {}
    for row in rows:  # a blank cell is its own group, as in memory
        want[row[index]] = want.get(row[index], 0.0) + float(row[1])
    assert memory, "the in-memory path drew nothing"
    assert memory == store, (both[2].statusMessage, both[2].visualErrorMessage("v"), memory, store)
    assert sorted((p["label"], p["value"]) for p in store) == sorted(
        (str(float(k)).rstrip("0").rstrip(".") if "." in k else k or "(Blank)", v) for k, v in want.items())  # OI-423


# ---- OI-221 rest: a Duration column with many different fractional-second cells ------------------------------------
def _fraction_cells(n):
    return [f"{i % 86400 // 3600:02d}:{i // 60 % 60:02d}:{i % 60:02d}.{i // 86400 + 1}5" for i in range(n)]


def _convert_wait(app, controller):
    sweep.reset(controller)
    assert controller.setColumnType("Wait", "duration"), controller.statusMessage
    deadline = time.monotonic() + 600
    while controller._large_import_job is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert controller._large_import_job is None, "the convert did not end"


def _wait_cells(app, controller, rows):
    """The Duration texts of the given rows as the Data view shows them: the stored days, read at those rows."""
    from datetime import timedelta

    from analytics_studio.power_query_values import duration_cell_text

    app.processEvents()
    project_store = controller._project_store
    if project_store is None:  # in memory: the cells themselves
        found = [r["Wait"] for r in controller._query_candidates[controller._active_source_id].rows]
        return [duration_cell_text(found[row]) if found[row] is not None else None for row in rows]
    store = project_store.store
    table = sorted(store.table_names(), key=len)[-1]  # the newest derived table
    out = []
    for row in rows:
        (value,), = store.execute(f'SELECT "Wait" FROM "{table}" WHERE "__rn" = {row}')
        out.append(None if value is None else duration_cell_text(timedelta(microseconds=round(float(value) * 864e9) / 10)))
    return out


def _memory_text(cell):
    from analytics_studio import transformations as engine
    from analytics_studio.power_query_values import duration_cell_text

    return duration_cell_text(engine._convert_value(cell, "duration", 1, "Wait"))


@pytest.mark.parametrize("count", [12_000, 150_000])
def test_a_duration_column_with_many_fractional_second_cells_converts_as_in_memory(tmp_path_factory, count):
    cells = _fraction_cells(count)
    rows = [[cell, str(i % 7 + 1), "1"] for i, cell in enumerate(cells)]
    saved = sweep.HEADERS
    sweep.HEADERS = ["Wait", "Amount", "Qty"]
    try:
        app, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("ux15"), rows, with_memory=count <= 90_000)
    finally:
        sweep.HEADERS = saved
    sample = sorted({0, 1, 59, 3599, 3600, count // 2, count - 2, count - 1} | set(range(100, count, max(1, count // 40))))
    _convert_wait(app, store)
    got = _wait_cells(app, store, sample)
    assert got == [_memory_text(cells[i]) for i in sample], store.statusMessage
    if memory is not None:
        _convert_wait(app, memory)
        assert got == _wait_cells(app, memory, sample)


@pytest.mark.parametrize("flags", [("TRUE", "FALSE", "true"), ("True", "False")])
def test_a_yes_no_axis_says_the_cells_own_first_spelling(tmp_path_factory, flags):
    rows = _flag_rows(flags)
    both = pair(tmp_path_factory, ["Flag", "Region", "Amount", "Qty"], rows)
    memory, store = drawn(both, lambda c: sweep.add(c, "column", [("X-axis", "Flag"), ("Y-axis", "Amount")]), sweep.series())
    spelling: dict[str, str] = {}
    want: dict[str, float] = {}
    for row in rows:
        name = spelling.setdefault(row[0].lower(), row[0])
        want[name] = want.get(name, 0.0) + float(row[2])
    assert memory == store, (memory, store)
    assert sorted((p["label"], p["value"]) for p in store) == sorted(want.items())


# ---- OI-192: a measure that names a table beside the large table: refused IN WORDS (the row stays OPEN) --------------
def test_a_measure_on_a_table_beside_the_large_table_is_refused_in_words(tmp_path_factory):
    import csv

    from unittest.mock import patch

    from PySide6.QtWidgets import QMessageBox

    from analytics_studio import file_import

    rows = [[f"C{i % 3}", str(i % 7 + 1), "1"] for i in range(800)]
    work = tmp_path_factory.mktemp("ux15")
    saved = sweep.HEADERS
    sweep.HEADERS = ["Region", "Amount", "Qty"]
    try:
        app, memory, store = sweep.build_controllers(work, rows)
    finally:
        sweep.HEADERS = saved
    small = work / "cust.csv"
    with small.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Cust", "Score"])
        writer.writerows([[f"K{i}", i * 2] for i in range(10)])
    for controller in (memory, store):
        with patch.object(QMessageBox, "critical", lambda *args: None):
            assert controller._commit_import(small, file_import.parse_file(small))
    memory.create_measure("S", "SUM(cust[Score])")
    assert memory.statusMessage == "Created measure S = 90", memory.statusMessage
    # UX16.2 expectation change (OI-192): a measure that names ONLY the small table is now accepted (tests/test_ux16_dax.py); UX29.A3:
    # one of plain aggregates of both tables is accepted too (plain Python: 90 + the amounts), a shape that cannot be split is still refused
    want = 90 + sum(int(row[1]) for row in rows)
    assert store.create_measure("B", "SUM(cust[Score]) + SUM(sales[Amount])"), store.statusMessage
    sweep.reset(store)
    sweep.add(store, "card", [("Fields", "__dax_measure__:B")])
    assert sweep.settle(app, store, sweep.getter("card"))["value"] == f"{want:,}", store.statusMessage
    store.create_measure("S", "SUM(cust[Score]) + SUMX(sales, sales[Amount])")
    assert "Created measure" not in store.statusMessage
    assert "cust" in store.statusMessage and "beside the large table" in store.statusMessage, store.statusMessage
    assert "was not found" not in store.statusMessage


# ---- OI-225: the disk-space limit before the wide copy: 1.1 x the store file, just under and just over ---------------
@pytest.mark.parametrize("delta,refused", [(-1, True), (0, False), (1, False), (-1000, True)])
def test_the_wide_copy_needs_one_point_one_times_the_store_file_of_free_disk(tmp_path, monkeypatch, delta, refused):
    import math
    import shutil
    from collections import namedtuple
    from types import SimpleNamespace

    from analytics_studio.controller import StudioController

    path = tmp_path / "store.duckdb"
    path.write_bytes(b"x" * 1_000_003)
    need = math.ceil(path.stat().st_size * 1.1)  # 1,100,004 (the limit is 1.1 x the file; free below it is refused)
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10 * need, 0, need + delta))
    fake = SimpleNamespace(_project_store=SimpleNamespace(path=str(path)))
    said = StudioController._wide_disk_refusal(fake)
    assert bool(said) is refused, (delta, said)
    if refused:
        assert "Not enough free disk space" in said


# ---- UX15.2 r2: the ranking belongs to one open store, one filter and one version of the table ----------------------
def test_top_n_of_one_open_store_is_not_served_for_another(tmp_path, monkeypatch):
    from analytics_studio.store import dax_route
    from analytics_studio.store.session import ProjectStore

    monkeypatch.setattr(dax_route, "_model", lambda project: {"tables": [{"name": "t", "source_id": "s"}]})
    monkeypatch.setattr(dax_route, "_store_info_by_source", lambda project, candidates: {"s": ("t_phys", "csv")})
    stores = [ProjectStore.open(str(tmp_path / f"{name}.npa.data")) for name in "ab"]
    monkeypatch.setattr(dax_route, "route_top_n", lambda *a, project_store, **k: f"ranked for {stores.index(project_store)}")
    pending = (dax_route.TopNPending("c", "o", False, 2, ("same filter",)),)
    try:
        got = [dax_route.resolve_pending({}, pending, project_store=store) for store in stores]
    finally:
        for store in stores:
            store.close()
    assert got == [("ranked for 0",), ("ranked for 1",)]


def test_top_n_is_ranked_again_after_a_filter_change_and_a_table_change(tmp_path_factory):
    rows = [[f"C{i % 6}", str(10 + i % 6), str(i % 2)] for i in range(600)]
    both = pair(tmp_path_factory, ["Region", "Amount", "Qty"], rows)
    app, _memory, store = both
    sweep.reset(store)
    sweep.add(store, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])
    assert store.addVisualTopNFilter("v", store._active_model_table_id(), "Region", "top", 2, "Amount")

    def top(source):
        totals: dict[str, float] = {}
        for row in source:
            totals[row[0]] = totals.get(row[0], 0.0) + float(row[1])
        return sorted(sorted(totals.items(), key=lambda p: (-p[1], p[0]))[:2])

    def drawn_now():
        return sorted((p["label"], p["value"]) for p in sweep.settle(app, store, sweep.series()))

    assert drawn_now() == top(rows)
    sweep.page_rule("Region", "not_equals", "C5")(store)
    assert drawn_now() == top([r for r in rows if r[0] != "C5"])
    inner = store._project_store.store
    name = next(c.store_table for c in store._loaded_candidates.values() if getattr(c, "is_store_backed", False))
    inner.append_rows(name, [["C0", "100000", "0"]])
    assert drawn_now() == top([r for r in rows + [["C0", "100000", "0"]] if r[0] != "C5"])


def test_a_date_time_filter_is_compiled_once_and_not_on_the_window_thread(tmp_path_factory, monkeypatch):
    import threading

    from analytics_studio.store import dax_route

    rows = _stamp_rows(5_000)
    saved = sweep.HEADERS
    sweep.HEADERS = ["When", "Amount", "Qty"]
    try:
        app, _memory, store = sweep.build_controllers(tmp_path_factory.mktemp("ux15"), rows, with_memory=False)
    finally:
        sweep.HEADERS = saved
    calls: list[str] = []
    real = dax_route.route_cell_filter

    def spy(*args, **kwargs):
        calls.append(threading.current_thread().name)
        return real(*args, **kwargs)

    monkeypatch.setattr(dax_route, "route_cell_filter", spy)
    cut = rows[2_500][0]
    sweep.reset(store)
    for title in ("a", "b", "c"):
        sweep.add(store, "card", [("Fields", "__dax_measure__:Total")], title=title)
    sweep.page_rule("When", "greater_than_or_equal", cut)(store)
    want = f"{sum(float(r[1]) for r in rows if r[0] >= cut):.0f}"
    for _again in range(3):
        for title in ("a", "b", "c"):
            answer = sweep.settle(app, store, sweep.getter("card", title))
            assert answer["value"].replace(",", "") == want, (answer, store.statusMessage)
    assert len(calls) == 1 and threading.current_thread().name not in calls, calls


@pytest.mark.parametrize("case", ["axis", "slicer", "legend", "table", "pick", "pick_blank", "filter_blank", "filter_not_false", "export"])
def test_a_blank_yes_no_cell_is_its_own_group_as_in_memory(tmp_path_factory, case):
    rows = [[["true", "false", ""][i % 3], f"C{i % 2}", str(i + 1), "1"] for i in range(60)]
    both = pair(tmp_path_factory, ["Flag", "Region", "Amount", "Qty"], rows)
    app, memory, store = both

    def total(keep, key=0):
        want: dict[str, float] = {}
        for row in rows:
            if keep(row):
                want[row[key]] = want.get(row[key], 0.0) + float(row[2])
        return sorted(want.items())

    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        read = sweep.series()
        if case == "slicer":
            sweep.add(controller, "slicer", [("Fields", "Flag")])
            read = lambda c: c.slicerItems("v", "")
        elif case == "legend":
            sweep.add(controller, "stackedColumn", [("X-axis", "Region"), ("Legend", "Flag"), ("Y-axis", "Amount")])
            read = sweep.getter("stackedColumn")
        elif case == "table":
            sweep.add(controller, "table", [("Fields", "Flag"), ("Fields", "Amount")])
            read = sweep.getter("table")
        else:
            sweep.add(controller, "column", [("X-axis", "Flag"), ("Y-axis", "Amount")])
        if case.startswith("pick"):
            sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="w")
            controller.toggle_cross_filter("v", "" if case == "pick_blank" else "false")
            read = sweep.series("w")
        elif case == "filter_blank":
            sweep.page_rule("Flag", "is_blank")(controller)
        elif case == "filter_not_false":
            sweep.page_rule("Flag", "not_equals", "false")(controller)
        answer = sweep.settle(app, controller, read)
        if case == "export":
            path = tmp_path_factory.mktemp("exp") / "v.csv"
            assert controller.export_visual_data_path("v", path), controller.statusMessage
            answer = path.read_text(encoding="utf-8")
        out.append(answer)
    assert out[0], "the in-memory path drew nothing"
    assert not sweep.first_difference(*out), (sweep.first_difference(*out), out, store.statusMessage)
    got = out[1]
    if case == "axis":
        assert [(p["label"], p["value"]) for p in got] == total(lambda r: True)
    elif case == "table":
        assert len(got["rows"]) == 3, got
    elif case.startswith("pick"):
        chosen = "" if case == "pick_blank" else "false"
        assert sorted((p["label"], p["value"]) for p in got) == total(lambda r: r[0] == chosen, key=1)
    elif case.startswith("filter"):
        keep = (lambda r: r[0] == "") if case == "filter_blank" else (lambda r: r[0] != "false")
        assert [(p["label"], p["value"]) for p in got] == total(keep)
