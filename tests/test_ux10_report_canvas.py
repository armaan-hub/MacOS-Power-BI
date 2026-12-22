"""UX10.2: report canvas and charts: Export data on a visual, the marked bar, the Delete key, small rows.

The real app offscreen with real input. Values are plain Python on the synthetic rows. Pictures go to UX10_2_PNG_DIR.
"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from unittest import mock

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
    controller.add_field_to_well("X-axis" if kind != "pie" else "Legend", field)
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
    assert sorted(got[1:]) == [["North", "1.5", "1000.25"], ["South", "2", "0"]]
