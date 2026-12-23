"""UX10.2: report canvas and charts: Export data on a visual, the marked bar, the Delete key, small rows.

The real app offscreen with real input. Values are plain Python on the synthetic rows. Pictures go to UX10_2_PNG_DIR.
"""

from __future__ import annotations

import csv
import os
import shutil
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from unittest import mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

import test_ux6_analytics as ux6
import test_ux8_tooltip_pages as ux85
from analytics_studio import controller as controller_module
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

PNG_DIR = Path(os.environ.get("UX10_2_PNG_DIR") or Path(tempfile.gettempdir()) / "ux10_2_png")
# 60 regions, so a chart has more rows than the 50 a table visual shows; one name starts with "="
FIXTURES = Path(__file__).resolve().parent / "fixtures"
MANY = [(f"R{i:02d}" if i else "=R00", ("Gadget", "Widget")[i % 2], i + 1) for i in range(60)]


def _controller(tmp: Path, rows=MANY) -> StudioController:
    source = tmp / "sales.csv"
    source.write_text("Region,Product,Sales\n" + "".join(f"{a},{b},{c}\n" for a, b, c in rows), encoding="utf-8")
    controller = StudioController(ux6._app(), QSettings(str(tmp / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source)), controller.statusMessage
    controller.setCurrentView("Report")
    return controller


def _column(controller: StudioController, title: str, field: str = "Region", x: int = 20, kind: str = "column") -> None:
    controller.add_visual(kind, title, x, 20, 420, 300)
    controller.add_field_to_well("Legend" if kind in ("pie", "donut") else "X-axis", field)
    controller.add_field_to_well("Y-axis", "Sales")


def _shot(win: "ux85._Win", name: str) -> None:
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    for palette in ("dark", "light"):  # the report canvas has one theme: both pictures are the same
        assert win.window.grabWindow().save(str(PNG_DIR / f"{name}_{palette}.png"))


def _menu_click(win: "ux85._Win", name: str) -> None:
    win.click("visualHeader_more")
    item = next(i for i in win.popup_items("visualHeader_menu") if i.objectName() == name)
    QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(item))
    win.settle(0.4)


def _read(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))


# ---- B1: Export data on a visual --------------------------------------------------------------------------------------
def test_b1_export_data_writes_every_row_of_the_chart_with_the_slicer_applied(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _column(controller, "by region")
    controller.add_visual("slicer", "Product slicer", 700, 20, 160, 200)
    controller.add_field_to_well("Fields", "Product")
    controller.selectVisual("by region")
    want: dict[str, int] = defaultdict(int)
    for region, _product, sales in MANY:
        want[region] += sales
    win = ux85._Win(controller)
    try:
        target = tmp_path / "chart.csv"
        with mock.patch.object(controller_module.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            _menu_click(win, "visualHeader_exportData")
        rows = _read(target)
        assert rows[0][0].endswith("Region") and rows[0][-1].endswith("Sales"), rows[0]
        assert {r[0]: r[-1] for r in rows[1:]} == {k: str(v) for k, v in want.items()}
        assert len(rows) == 61 and "=R00" in [r[0] for r in rows], "all rows, text written as the table export writes it"
        _shot(win, "b1_exported")

        controller.toggle_cross_filter("Product slicer", "Gadget")
        controller.selectVisual("by region")
        win.settle(0.4)
        with mock.patch.object(controller_module.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            _menu_click(win, "visualHeader_exportData")
        picked = {a: str(c) for a, b, c in MANY if b == "Gadget"}
        assert {r[0]: r[-1] for r in _read(target)[1:]} == picked
    finally:
        win.close()


def test_b1_legend_chart_exports_one_column_per_legend_value_with_dot_decimals(tmp_path: Path) -> None:
    rows = [("North", "Gadget", "1.5"), ("North", "Widget", "1000.25"), ("South", "Gadget", "2")]
    controller = _controller(tmp_path, rows)
    _column(controller, "stacked", kind="stackedColumn")
    controller.add_field_to_well("Legend", "Product")
    target = tmp_path / "legend.csv"
    assert controller.export_visual_data_path("stacked", target), controller.statusMessage
    got = _read(target)
    assert got[0][1:] == ["Gadget", "Widget"]
    assert sorted(got[1:]) == [["North", "1.5", "1000.25"], ["South", "2", ""]]  # OI-249: South has no Widget row


# ---- B2: the picked bar, slice and line point of the source chart are outlined -----------------------------------------
FEW = [("North", "Gadget", 40), ("South", "Gadget", 30), ("East", "Widget", 20), ("West", "Widget", 10)]


def _dark_pixels(win: "ux85._Win", item) -> int:
    """Pixels of the outline colour (the title colour, #283746) inside the card."""
    image = win.window.grabWindow()
    ratio = image.width() / win.window.width()
    top = win.point(item, 0.0, 0.15)
    bottom = win.point(item, 1.0, 1.0)
    count = 0
    for y in range(int(top.y() * ratio), int(bottom.y() * ratio) - 1):
        for x in range(int(top.x() * ratio), int(bottom.x() * ratio) - 1):
            colour = image.pixelColor(x, y)
            count += abs(colour.red() - 0x28) <= 30 and abs(colour.green() - 0x37) <= 30 and abs(colour.blue() - 0x46) <= 30
    return count


def test_b2_the_picked_item_is_outlined_on_the_source_chart_only(tmp_path: Path) -> None:
    controller = _controller(tmp_path, FEW)
    kinds = {"column": "column", "bar": "bar", "line": "line", "pie": "pie", "donut": "donut", "stacked": "stackedColumn"}
    for n, (title, kind) in enumerate(kinds.items()):
        _column(controller, title, kind=kind)
        visual = next(v for v in controller._active_page()["visuals"] if v["title"] == title)
        visual.update(x=20 + (n % 3) * 430, y=20 + (n // 3) * 320)
    controller._refresh_report()
    controller.stateChanged.emit()
    controller.selectVisual("")
    win = ux85._Win(controller)
    try:
        for title in kinds:
            card = win.find(f"chartCard_{title}")
            before = _dark_pixels(win, card)
            assert list(card.property("lastPickMarks").toVariant()) == []
            controller.toggle_cross_filter(title, "South")
            win.settle(0.6)
            card = win.find(f"chartCard_{title}")
            assert list(card.property("lastPickMarks").toVariant()) == ["South"], title
            assert _dark_pixels(win, card) > before + 10, title  # a point ring is small (about 17 px)
            others = [t for t in kinds if t != title]
            assert all(list(win.find(f"chartCard_{t}").property("lastPickMarks").toVariant()) == [] for t in others)
            _shot(win, f"b2_{title}")
            controller.toggle_cross_filter(title, "South")  # cleared: the outline goes
            win.settle(0.6)
            card = win.find(f"chartCard_{title}")
            assert list(card.property("lastPickMarks").toVariant()) == [], title
    finally:
        win.close()


def test_b2_a_real_click_on_a_column_marks_it(tmp_path: Path) -> None:
    controller = _controller(tmp_path, FEW)
    _column(controller, "by region")
    controller.selectVisual("")
    win = ux85._Win(controller)
    try:
        labels = [row["label"] for row in controller.visualSeries("by region")]
        point = win.column_point("chartCard_by region", 0, len(labels))
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        win.settle(0.6)
        card = win.find("chartCard_by region")
        assert list(card.property("lastPickMarks").toVariant()) == [labels[0]]
    finally:
        win.close()


# ---- B3: Delete and Backspace remove the clicked visual, never while a text box has the focus -----------------------------
@pytest.mark.parametrize("key", [Qt.Key.Key_Delete, Qt.Key.Key_Backspace])
def test_b3_a_key_edits_the_text_box_until_a_visual_is_clicked(tmp_path: Path, key) -> None:
    controller = _controller(tmp_path, FEW)
    _column(controller, "by region")
    controller.selectVisual("by region")
    win = ux85._Win(controller)
    try:
        box = next(i for i in ux85._items(win.window.contentItem()) if i.objectName() == "reportFieldSearch" and i.isVisible())
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(box))
        win.settle(0.3)
        QTest.keyClick(win.window, key)
        win.settle(0.3)
        assert len(controller.activeVisualObjects) == 1, "the text box has the focus: the visual stays"
        card = win.find("chartCard_by region")
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(card, 0.5, 0.1))
        win.settle(0.4)
        QTest.keyClick(win.window, key)
        win.settle(0.4)
        assert controller.activeVisualObjects == []
        _shot(win, f"b3_removed_{'delete' if key == Qt.Key.Key_Delete else 'backspace'}")
    finally:
        win.close()


# ---- B4: deleting a page removes its id from the slicers' sync lists --------------------------------------------------------
def _sync_lists(controller: StudioController) -> list[object]:
    return [v.get("sync") for p in controller._project["report"]["pages"] for v in p["visuals"] if v.get("type") == "slicer"]


def test_b4_delete_page_prunes_sync_lists_and_a_file_with_dead_ids_is_pruned_on_open(tmp_path: Path) -> None:
    controller = _controller(tmp_path, FEW)
    controller.add_visual("slicer", "Product slicer", 10, 10, 160, 200)
    controller.add_field_to_well("Fields", "Product")
    first = controller._active_page_id
    others = []
    for _ in range(2):
        controller.add_page()
        others.append(controller._project["report"]["pages"][-1]["id"])
    controller.setActivePage(0)
    for page_id in others:
        assert controller.setSlicerSync("Product slicer", page_id, True), controller.statusMessage
    assert _sync_lists(controller) == [[first, *others]]
    controller.delete_page(others[1])
    assert _sync_lists(controller) == [[first, others[0]]]
    controller.delete_page(others[0])
    assert _sync_lists(controller) == [None], "one page left is no group"

    slicer = controller._project["report"]["pages"][0]["visuals"][0]
    slicer["sync"] = [first, "page-gone"]
    project = tmp_path / "dead.npa"
    assert controller._save_to(project)
    other = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert other.open_project_path(project), other.statusMessage
    assert _sync_lists(other) == [None]


# ---- B5: a new button or navigator covers no visual; "Applied ..." goes when a button changes the page --------------------------
def _overlaps(a: dict, b: dict) -> bool:
    return (a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"]
            and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"])


def test_b5_buttons_and_navigators_are_placed_clear_and_the_status_line_is_forgotten(tmp_path: Path) -> None:
    controller = _controller(tmp_path, FEW)
    _column(controller, "by region")
    controller.add_visual("card", "Total", 100, 100, 200, 100)
    controller.add_field_to_well("Fields", "Sales")
    for kind in ("blank", "back", "bookmark"):
        assert controller.insertReportButton(kind)
    assert controller.insertNavigator("page")
    visuals = controller._active_page()["visuals"]
    for i, a in enumerate(visuals[2:], start=2):
        assert not any(_overlaps(a, b) for j, b in enumerate(visuals) if j != i), (a["title"], a["x"], a["y"])
        assert a["x"] + a["width"] <= 1280 and a["y"] + a["height"] <= 720

    first = controller._active_page_id
    controller.add_page()
    second = controller._project["report"]["pages"][-1]["id"]
    controller.setActivePage(0)
    controller._set_status("Applied West")
    assert controller.runNavigatorItem("page", second)
    assert controller._active_page_id == second != first
    assert controller.statusMessage != "Applied West"


# ---- B6: the column chart reports one rectangle per bar, two bars with the same label keep two --------------------------------
def test_b6_bar_rectangles_are_one_per_bar_also_for_equal_labels(tmp_path: Path) -> None:
    controller = _controller(tmp_path, FEW)
    _column(controller, "by region")
    controller.selectVisual("")
    win = ux85._Win(controller)
    try:
        card = win.find("chartCard_by region")
        chart = next(i for i in ux85._items(card) if i.objectName() == "chartCanvas_by region")
        assert sorted(r["label"] for r in chart.property("barRects").toVariant()) == ["East", "North", "South", "West"]
        card.setProperty("series", [{"label": "Same", "value": 2.0}, {"label": "Same", "value": 1.0}])
        win.settle(0.6)
        rects = chart.property("barRects").toVariant()
        assert [r["label"] for r in rects] == ["Same", "Same"] and rects[0]["x"] < rects[1]["x"]
    finally:
        win.close()


# ---- old projects: a file written by fix37 code opens with the same values and visuals ----------------------------------------
def test_an_old_project_from_fix37_opens_with_the_same_values_and_visuals(tmp_path: Path) -> None:
    for name in ("ux102_old_project.npa", "ux102_old_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux102_old_project.npa"), controller.statusMessage
    controller.setCurrentView("Report")
    visuals = controller._active_page()["visuals"]
    assert [(v["type"], v["title"], v["x"], v["y"]) for v in visuals] == [
        ("column", "by region", 20, 20), ("pie", "pie by region", 470, 20), ("slicer", "Product slicer", 20, 340)]
    want = {region: sales for region, product, sales in FEW if product == "Gadget"}  # the saved slicer choice
    for title in ("by region", "pie by region"):
        assert {row["label"]: row["value"] for row in controller.visualSeries(title)} == want
