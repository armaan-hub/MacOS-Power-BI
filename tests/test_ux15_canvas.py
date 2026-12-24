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
