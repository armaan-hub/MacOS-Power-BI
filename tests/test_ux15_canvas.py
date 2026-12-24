"""UX15.3: report canvas: picks, exports, gridlines, tooltip pages, resize, slicer boxes, sort, undo, drill.

The REAL app offscreen with real mouse input; expected values are plain Python on the synthetic rows. PNGs go to
UX15_3_PNG_DIR (default: a temp folder), never into the repo. Power BI behaviour is not measured here.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_ux14_charts as ux142  # noqa: E402

ux85 = ux142.ux85
_add, _value = ux142._add, ux142._value
ROWS, TOTAL_SALES = ux142.ROWS, ux142.TOTAL_SALES
PNG_DIR = Path(os.environ.get("UX15_3_PNG_DIR") or Path(tempfile.gettempdir()) / "ux15_3_png")


class _Win(ux142._Win):
    def shots(self, name: str) -> None:
        keep, ux142.PNG_DIR = ux142.PNG_DIR, PNG_DIR
        try:
            super().shots(name)
        finally:
            ux142.PNG_DIR = keep


# OI-267: two measures and no axis: a click on a measure's mark writes no filter on a measure name
TWO_MEASURE_TYPES = ["column", "bar", "line", "area", "funnel", "stackedColumn", "stackedBar", "bar100", "column100",
                     "stackedArea", "area100", "pie", "donut", "treemap"]


@pytest.mark.parametrize("vtype", TWO_MEASURE_TYPES)
def test_a_click_on_a_measure_mark_filters_nothing(tmp_path, vtype):
    controller = ux85._controller(tmp_path)
    assert controller.create_measure("Total Sales", "SUM(sales[Sales])"), controller.statusMessage
    assert controller.create_measure("Total Units", "SUM(sales[Units])"), controller.statusMessage
    _add(controller, vtype, "v", 40, 40, 560, 380,
         ("Y-axis", "__dax_measure__:Total Sales"), ("Y-axis", "__dax_measure__:Total Units"))
    _add(controller, "card", "k", 640, 40, 250, 150, ("Fields", "Sales"))
    win = _Win(controller)
    try:
        win.settle(1.2)
        canvas = win.canvas("v")
        for fx, fy in [(x / 10, y / 10) for y in (6, 8, 4, 3, 7, 5) for x in (3, 5, 7, 4, 6, 2, 8)]:
            win.tap(canvas, canvas.width() * fx, canvas.height() * fy, wait=0.15)
            if controller.selectedCrossFiltersForVisual("v"):
                break
        picked = controller.selectedCrossFiltersForVisual("v")
        assert picked, "no click landed on a mark"
        win.settle(0.6)
        assert _value(controller, "k") == str(TOTAL_SALES)
        assert not controller.filterActive, f"a filter on {picked} is shown as active"
        win.shots(f"oi267_{vtype}")
    finally:
        win.close()


# OI-268: several value columns: no data is an empty cell, a real 0 stays 0
GAPPY = [("North", 10, 1), ("North", 0, ""), ("South", 5, ""), ("West", 0, 0)]  # South has no B value; West B is a real 0


def _cells(win, controller, tmp_path):
    target = tmp_path / "out.csv"
    assert controller.export_visual_data_path("v", target), controller.statusMessage
    exported = [line.split(",") for line in target.read_text(encoding="utf-8-sig").replace('"', "").splitlines()]
    win.menu("v", "visualHeader_showAsTable")
    return exported, win.table_cells()


@pytest.mark.parametrize("vtype", ["column", "bar", "line", "area", "stackedColumn", "column100"])
def test_a_category_with_no_data_is_an_empty_cell_with_several_columns(tmp_path, vtype):
    controller = ux142._from_csv(tmp_path, "Region,A,B", GAPPY, "gaps")
    _add(controller, vtype, "v", 40, 40, 600, 420, ("X-axis", "Region"), ("Y-axis", "A"), ("Y-axis", "B"))
    win = _Win(controller)
    try:
        win.settle(1.2)
        exported, shown = _cells(win, controller, tmp_path)
        win.shots(f"oi268_{vtype}")
        want = {"North": ["10", "1"], "South": ["5", ""], "West": ["0", "0"]}
        assert {r[0]: r[1:] for r in exported[1:]} == want, exported
        assert {r[0]: r[1:] for r in shown if r and r[0] in want} == want, shown
    finally:
        win.close()


@pytest.mark.parametrize("vtype", ["column", "stackedColumn"])
def test_a_column_with_no_data_and_no_axis_is_an_empty_cell(tmp_path, vtype):
    controller = ux142._from_csv(tmp_path, "Region,A,B,C", [("North", 10, "", 0), ("South", 5, "", 0)], "gaps")
    assert controller._model_column_type(controller._active_model_table_id(), "B") is not None
    _add(controller, vtype, "v", 40, 40, 600, 420, ("Y-axis", "A"), ("Y-axis", "B"), ("Y-axis", "C"))
    win = _Win(controller)
    try:
        win.settle(1.2)
        exported, shown = _cells(win, controller, tmp_path)
        flat = [c for row in exported[1:] for c in row]
        assert "" in flat and "15" in flat and "0" in flat, (exported, shown)
    finally:
        win.close()


# OI-255: a scatter chart draws one gridline per tick label and no others
def _gridline_rows(win, title: str) -> int:
    """Distinct horizontal gridlines of the chart, read from the light picture: rows that are grid grey across the plot."""
    canvas = win.canvas(title)
    win.settle(0.4)
    image = win.window.grabWindow()
    ratio = image.width() / win.window.width()
    at = lambda fx: round(canvas.mapToScene(QPointF(canvas.width() * fx, 0)).x() * ratio)
    top = round(canvas.mapToScene(QPointF(0, 0)).y() * ratio)
    bottom = top + round(canvas.height() * ratio)

    def grey(x, y):
        c = image.pixelColor(x, y)
        return 222 <= c.red() <= 250 and 0 < c.blue() - c.red() <= 14

    columns = [at(fx) for fx in (0.3, 0.45, 0.6, 0.7)]
    rows = [y for y in range(top, bottom) if sum(grey(x, y) for x in columns) >= 3]
    return sum(1 for i, y in enumerate(rows) if i == 0 or y - rows[i - 1] > 2)


def test_a_scatter_draws_one_gridline_per_tick_label(tmp_path):
    controller = ux142._from_csv(tmp_path, "Name,A,B", [("p", 0, 0), ("q", 100, 100)], "sc")
    _add(controller, "scatter", "v", 40, 40, 560, 400, ("X-axis", "A"), ("Y-axis", "B"), ("Details", "Name"))
    win = _Win(controller)
    try:
        ux142.apply_simulated_palette(win.app, "light")
        win.settle(1.5)
        win.shots("oi255_scatter")
        assert _gridline_rows(win, "v") == 5
    finally:
        win.app.setPalette(win.app.style().standardPalette())
        win.close()


def test_a_scatter_with_gridlines_off_draws_none(tmp_path):
    controller = ux142._from_csv(tmp_path, "Name,A,B", [("p", 0, 0), ("q", 100, 100)], "sc")
    _add(controller, "scatter", "v", 40, 40, 560, 400, ("X-axis", "A"), ("Y-axis", "B"), ("Details", "Name"))
    controller._active_page()["visuals"][0]["show_gridlines"] = False
    win = _Win(controller)
    try:
        ux142.apply_simulated_palette(win.app, "light")
        win.settle(1.5)
        win.shots("oi255_scatter_off")
        assert _gridline_rows(win, "v") == 0
    finally:
        win.app.setPalette(win.app.style().standardPalette())
        win.close()


# OI-110: a visual pasted on a tooltip page, and the visuals of a page turned into one, lie inside the page
def _boxes(controller):
    page = controller._active_page()
    return {v["title"]: (v["x"], v["y"], v["width"], v["height"]) for v in page["visuals"]}, controller._canvas_size(page)


def _inside(controller) -> bool:
    boxes, (w, h) = _boxes(controller)
    return all(x >= 0 and y >= 0 and x + bw <= w and y + bh <= h for x, y, bw, bh in boxes.values())


def test_a_pasted_visual_lies_inside_a_tooltip_page(tmp_path):
    controller = ux85._controller(tmp_path)
    controller.add_visual("card", "a", 660, 400, 200, 120)
    controller.selectVisual("a")
    controller.copy_selected_visual()
    controller.add_page()
    controller.setPageTooltip(True)
    win = _Win(controller)
    try:
        win.settle(1.0)
        controller.paste_visual()
        win.settle(0.8)
        assert _inside(controller), _boxes(controller)
        win.shots("oi110_paste")
    finally:
        win.close()


def test_turning_a_page_into_a_tooltip_page_moves_its_visuals_inside_in_one_undo_step(tmp_path):
    controller = ux85._controller(tmp_path)
    controller.add_visual("card", "a", 660, 400, 200, 120)
    controller.add_visual("column", "b", 40, 40, 560, 380)
    before = _boxes(controller)[0]
    win = _Win(controller)
    try:
        win.settle(1.0)
        controller.setPageTooltip(True)
        win.settle(1.0)
        assert _inside(controller), _boxes(controller)
        win.shots("oi110_turn")
        assert controller.undo()
        win.settle(0.8)
        assert not controller.activePageTooltip["enabled"]
        assert _boxes(controller)[0] == before
    finally:
        win.close()


# OI-144: every box of a list slicer is drawn whole (all four sides) wherever the slicer lies on the scaled page
def _broken_boxes(win) -> tuple[int, list[str]]:
    win.settle(0.6)
    image = win.window.grabWindow()
    ratio = image.width() / win.window.width()
    broken, total = [], 0
    for item in ux85._items(win.window.contentItem()):
        if not (item.isVisible() and str(item.objectName()).startswith(("slicerItem_", "slicerSelectAllHit_"))):
            continue
        box = next(i for i in ux85._items(item.parentItem()) if i.width() == 14 and i.height() == 14)
        a, b = box.mapToScene(QPointF(0, 0)), box.mapToScene(QPointF(14, 14))
        left, top, right, bottom = (round(v * ratio) for v in (a.x(), a.y(), b.x(), b.y()))

        def dark(x, y):
            return image.pixelColor(x, y).lightness() < 215

        sides = {"left": [[(left + d, y) for d in (-1, 0, 1)] for y in range(top + 3, bottom - 3)],
                 "right": [[(right + d, y) for d in (-2, -1, 0, 1)] for y in range(top + 3, bottom - 3)],
                 "top": [[(x, top + d) for d in (-1, 0, 1)] for x in range(left + 3, right - 3)],
                 "bottom": [[(x, bottom + d) for d in (-2, -1, 0, 1)] for x in range(left + 3, right - 3)]}
        total += 1
        missing = [name for name, line in sides.items() if not all(any(dark(*p) for p in spot) for spot in line)]
        if missing:
            broken.append(f"{item.objectName()} at x={left}: {missing}")
    return total, broken


@pytest.mark.parametrize("select_all", [True, False])
def test_every_slicer_box_is_drawn_whole(tmp_path, select_all):
    controller = ux85._controller(tmp_path)
    for index, x in enumerate((8, 263, 525, 791, 1043)):
        _add(controller, "slicer", f"s{index}", x, 20 + index * 3, 190, 300, ("Fields", "Region"))
    for visual in controller._active_page()["visuals"]:
        visual["slicerSelectAll"] = select_all
    controller.selectVisual("")
    win = _Win(controller)
    try:
        ux142.apply_simulated_palette(win.app, "light")
        win.settle(1.5)
        total, broken = _broken_boxes(win)
        win.shots("oi144_boxes")
        assert total >= 10 and not broken, (total, broken)
    finally:
        win.app.setPalette(win.app.style().standardPalette())
        win.close()


# OI-068: a table's More menu sorts by the header sort column and marks the direction
def _menu_items(win, title: str) -> dict:
    win.controller.selectVisual("")
    win.controller.selectVisual(title)
    QTest.mouseMove(win.window, QPoint(5, 890), delay=20)
    win.settle(0.4)
    win.click("visualHeader_more")
    win.settle(0.3)
    return {i.objectName(): i for i in win.popup_items("visualHeader_menu") if i.objectName().startswith("visualHeader_sort")}


def _state(item):
    return (bool(item.property("enabled")), bool(item.property("checked")), str(item.property("text")))


def _table_rows(controller, title):
    return [r["values"][0] for r in controller.visualTableData(title)["rows"]]


def test_a_table_more_menu_sorts_by_its_sort_column(tmp_path):
    controller = ux142._from_csv(tmp_path, "Region,Sales", [("North", 40), ("South", 20), ("West", 80)], "t")
    _add(controller, "table", "v", 40, 40, 500, 360, ("Fields", "Region"), ("Fields", "Sales"))
    win = _Win(controller)
    try:
        win.settle(1.2)
        items = _menu_items(win, "v")
        assert _state(items["visualHeader_sortAsc"]) == (False, False, "Sort ascending (click a column header first)")
        assert _state(items["visualHeader_sortByValue"]) == (False, False, "Sort by value (charts only)")
        win.shots("oi068_menu_unsorted")
        assert not [i.objectName() for i in items.values() if i.property("contentItem").property("truncated")]
        QTest.keyClick(win.window, Qt.Key.Key_Escape)
        controller.toggleVisualTableSort("v", "Sales")
        win.settle(0.8)
        items = _menu_items(win, "v")
        assert _state(items["visualHeader_sortAsc"])[:2] == (True, True)
        assert _state(items["visualHeader_sortDesc"])[:2] == (True, False)
        win.shots("oi068_menu")
        desc = items["visualHeader_sortDesc"]
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(desc))
        win.settle(1.0)
        assert _table_rows(controller, "v") == ["West", "North", "South"]
        assert _state(_menu_items(win, "v")["visualHeader_sortDesc"])[:2] == (True, True)
    finally:
        win.close()


# OI-269: a header click that sorts makes one undo step; Undo and Redo bring sort and arrow back
def test_a_header_click_is_one_undo_step(tmp_path):
    controller = ux142._from_csv(tmp_path, "Region,Sales", [("North", 40), ("South", 20), ("West", 80)], "t")
    _add(controller, "table", "v", 40, 40, 500, 360, ("Fields", "Region"), ("Fields", "Sales"))
    win = _Win(controller)
    try:
        win.settle(1.2)
        controller.selectVisual("")
        win.settle(0.6)

        def arrow() -> list[str]:
            return controller.visualTableSort("v")

        def header():
            return next(i for i in ux85._items(win.window.contentItem())
                        if i.isVisible() and i.property("text") is not None and str(i.property("text")).startswith("Sales")
                        and i.mapToScene(QPointF(0, 0)).x() < 500)

        def shown() -> list[str]:
            return [str(i.property("text")) for i in ux85._items(win.window.contentItem())
                    if i.isVisible() and str(i.property("text")) in ("North", "South", "West")
                    and i.mapToScene(QPointF(0, 0)).x() < 500]

        controller._record_report_step()
        steps = len(controller._history.undo_steps)
        item = header()
        win.tap(item, 5, item.height() / 2)
        assert arrow() == ["Sales", "asc"], controller.statusMessage
        assert shown() == ["South", "North", "West"]
        assert len(controller._history.undo_steps) == steps + 1
        assert "▲" in str(header().property("text")), header().property("text")
        win.shots("oi269_sorted")
        assert controller.undo()
        win.settle(0.8)
        assert arrow() == [] and shown() == ["North", "South", "West"] and str(header().property("text")) == "Sales"
        assert controller.redo()
        win.settle(0.8)
        assert arrow() == ["Sales", "asc"] and shown() == ["South", "North", "West"] and "▲" in str(header().property("text"))
        steps = len(controller._history.undo_steps)
        controller.setVisualTableSort("v", "asc")  # changes nothing
        win.settle(0.5)
        assert len(controller._history.undo_steps) == steps
    finally:
        win.close()


# OI-282: the grouping field of a Multi-row card shows no aggregation; a counted or summed field still does
def _aggregation_buttons(win) -> list[str]:
    return sorted(str(i.property("text")) for i in ux85._items(win.window.contentItem())
                  if i.isVisible() and i.objectName() == "visualFieldAggregation")


def test_the_group_field_of_a_multi_row_card_has_no_count_label(tmp_path):
    controller = ux142._from_csv(tmp_path, "Region,City,Sales", [("North", "a", 40), ("South", "b", 20)], "m")
    _add(controller, "multiRowCard", "v", 40, 40, 300, 260, ("Fields", "Region"), ("Fields", "Sales"), ("Fields", "City"))
    win = _Win(controller)
    try:
        controller.selectVisual("v")
        win.settle(1.5)
        win.shots("oi282_wells")
        assert controller.visualCardData("v")["category"] == "Region"
        assert _aggregation_buttons(win) == ["Count", "Sum"]  # City is counted, Sales is summed, Region groups
    finally:
        win.close()
