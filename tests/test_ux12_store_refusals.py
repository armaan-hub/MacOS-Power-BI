"""UX12.4: the last refusals, readable values for scatter / map / Small multiples, and marks that were missing.

One table of 5,000 rows, loaded in memory and as a large table (tools/store_sweep.py). Expected values are plain Python over
the same rows. PNGs go to UX12_4_PNG_DIR."""

from __future__ import annotations

import csv
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import store_sweep as sweep  # noqa: E402
import test_ux8_tooltip_pages as ux85  # noqa: E402

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

PNG_DIR = Path(os.environ.get("UX12_4_PNG_DIR") or Path(tempfile.gettempdir()) / "ux12_4_png")
DATA = sweep.rows()
COL = {name: i for i, name in enumerate(sweep.HEADERS)}


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    app, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("ux12_4"), DATA)
    yield app, memory, store
    store._close_project_store()


def both(pair, vtype, wells, read, *, agg=None, props=None):
    app, memory, store = pair
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, vtype, wells, agg=agg, props=props)
        out.append(sweep.settle(app, controller, read))
    return out


def totals(key, value="Amount"):
    out: dict = defaultdict(float)
    for row in DATA:
        out[key(row)] += float(row[COL[value]] or 0)
    return out


def table(c):
    return c.visualTableColumns("v")


def exported(pair, tmp_path, controller):
    target = tmp_path / "out.csv"
    assert sweep.settle(pair[0], controller, lambda c: c.export_visual_data_path("v", target)), controller.statusMessage
    with target.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))


def test_scatter_show_as_table_and_export(pair, tmp_path):
    wells = [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product")]
    want_x, want_y = totals(lambda r: r[COL["Product"]], "Qty"), totals(lambda r: r[COL["Product"]])
    for got, controller in zip(both(pair, "scatter", wells, table), pair[1:]):
        assert [h.split()[-1] for h in got["headers"]] == ["Product", "Qty", "Amount"]
        assert {r[0]: r[1] for r in got["rows"]} == pytest.approx(want_x)
        assert {r[0]: r[2] for r in got["rows"]} == pytest.approx(want_y)
        rows = exported(pair, tmp_path, controller)
        assert rows[0] == got["headers"] and {r[0]: float(r[2]) for r in rows[1:]} == pytest.approx(want_y)


def test_map_show_as_table(pair):
    wells = [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Amount")]
    for got in both(pair, "map", wells, table):
        assert [h.split()[-1] for h in got["headers"]] == ["City", "Amount"]
        assert dict(got["rows"]) == pytest.approx(totals(lambda r: r[COL["City"]]))


@pytest.mark.parametrize("value", ["Amount", sweep.MEASURE])
def test_small_multiples_panels_differ_and_are_readable(pair, value):
    wells = [("X-axis", "Region"), ("Y-axis", value), ("Small multiples", "Channel")]
    want = totals(lambda r: (r[COL["Channel"]], r[COL["Region"]]))
    for got in both(pair, "column", wells, table):
        assert len(got["headers"]) == 3
        shown = {(r[0], "" if r[1] == "(Blank)" else r[1]): r[2] for r in got["rows"]}
        assert shown == pytest.approx(want)


@pytest.mark.parametrize("value", ["Amount", sweep.MEASURE])
def test_more_than_nine_panels_are_all_in_the_table_and_export(pair, tmp_path, value):
    wells = [("X-axis", "Region"), ("Y-axis", value), ("Small multiples", "Product")]
    want = totals(lambda r: (r[COL["Product"]], r[COL["Region"]]))
    assert len({product for product, _ in want}) == 12
    for got, controller in zip(both(pair, "column", wells, table), pair[1:]):
        shown = {(r[0], "" if r[1] == "(Blank)" else r[1]): r[2] for r in got["rows"]}
        assert shown == pytest.approx(want)
        rows = exported(pair, tmp_path, controller)
        assert {(r[0], "" if r[1] == "(Blank)" else r[1]): float(r[2]) for r in rows[1:]} == pytest.approx(want)
        drawn = sweep.settle(pair[0], controller, lambda c: c.visualPanels("v"))
        assert len(drawn["panels"]) == 9 and drawn["more"] == 3


def shot(win, name):
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    assert win.window.grabWindow().save(str(PNG_DIR / f"{name}.png"))


@pytest.mark.parametrize("vtype,wells", [
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product")]),
    ("map", [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Amount")]),
    ("column", [("X-axis", "Region"), ("Y-axis", "Amount"), ("Small multiples", "Channel")]),
])
def test_show_as_table_in_the_app(pair, vtype, wells):
    _app, memory, _store = pair
    sweep.reset(memory)
    sweep.add(memory, vtype, wells)
    memory.setCurrentView("Report")
    win = ux85._Win(memory)
    try:
        win.click("visualHeader_more")
        item = next(i for i in win.popup_items("visualHeader_menu") if i.objectName() == "visualHeader_showAsTable")
        assert item.property("enabled")
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(item))
        win.settle(0.6)
        shot(win, f"table_{vtype}")
    finally:
        win.close()


@pytest.mark.parametrize("vtype", ["ribbon", "stackedArea", "area100"])
def test_a_measure_draws_marks(pair, vtype):
    _app, memory, _store = pair
    sweep.reset(memory)
    sweep.add(memory, vtype, [("X-axis", "Region"), ("Y-axis", sweep.MEASURE)])
    memory.setCurrentView("Report")
    win = ux85._Win(memory)
    try:
        win.settle(0.8)
        card = win.find("chartCard_v")
        assert int(card.property("lastMarkCount")) > 0
        shot(win, f"measure_{vtype}")
    finally:
        win.close()


@pytest.mark.parametrize("vtype,wells,label,keep", [
    ("matrix", [("Rows", "Region"), ("Values", "Amount")], "East", lambda r: r[COL["Region"]] == "East"),
    ("map", [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Amount")], "Ashport",
     lambda r: r[COL["City"]] == "Ashport"),
    ("column", [("X-axis", "Date"), ("Y-axis", "Amount")], "2024", lambda r: r[COL["Date"]].startswith("2024")),
])
def test_a_click_filters_the_card_as_on_a_small_table(pair, vtype, wells, label, keep):
    app, memory, store = pair
    want = sum(float(r[COL["Amount"]]) for r in DATA if keep(r))
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, vtype, wells, title="source")
        sweep.settle(app, controller, sweep.getter(vtype, "source"))
        controller.toggle_cross_filter("source", label)
        sweep.add(controller, "card", [("Fields", "Amount")])
        got = sweep.settle(app, controller, sweep.getter("card"))
        assert float(str(got["value"]).replace(",", "")) == pytest.approx(want), controller.statusMessage


def test_a_clicked_matrix_row_in_the_app(pair):
    _app, memory, _store = pair
    sweep.reset(memory)
    sweep.add(memory, "matrix", [("Rows", "Region"), ("Values", "Amount")], title="source")
    memory.toggle_cross_filter("source", "East")
    sweep.add(memory, "card", [("Fields", "Amount")])
    memory.setCurrentView("Report")
    win = ux85._Win(memory)
    try:
        win.settle(0.6)
        shot(win, "clicked_matrix_row")
    finally:
        win.close()


def test_a_number_column_groups_a_table(pair):
    # OI-707: the number column is summed, so beside only a measure it makes one row: sum of Qty, SUM(Amount).
    want = (sum(int(r[COL["Qty"]] or 0) for r in DATA), sum(float(r[COL["Amount"]] or 0) for r in DATA))
    memory, large = both(pair, "table", [("Fields", "Qty"), ("Fields", sweep.MEASURE)],
                         lambda c: c.visualTableData("v"))
    for got in (memory, large):
        shown = [[float(v.replace(",", "")) for v in row["values"]] for row in got["rows"]]
        assert len(shown) == 1 and shown[0] == pytest.approx(list(want), abs=0.005), got
    assert [r["values"] for r in large["rows"]] == [r["values"] for r in memory["rows"]]


def test_region_maps_match_plain_python(pair):
    def boundaries(c):
        visual = c._active_page()["visuals"][-1]
        visual["shape_map_file"], visual["shape_map_key"] = sweep.boundary_file(), "name"
        c._report_filter_context_cache.clear()
        c._refresh_report()

    app, memory, store = pair
    want = totals(lambda r: r[COL["City"]])
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "filledMap", [("Location", "City"), ("Values", "Amount")])
        boundaries(controller)
        got = sweep.settle(app, controller, lambda c: c.visualShapeMapData("v"))
        assert {p["label"]: p["value"] for p in got} == pytest.approx(want), controller.statusMessage
