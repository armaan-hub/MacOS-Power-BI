"""UX18.3 chart rows. Expected values are plain Python on the rows below."""

from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import test_ux14_charts as charts  # noqa: E402

# OI-380: South has a blank first value (A) and B = 5, so no treemap tile is drawn for it
TREE = [("North", 10, 1), ("South", "", 5), ("West", 7, 4), ("West", 1, "")]


@pytest.mark.parametrize("vtype", ["treemap", "funnel", "waterfall", "ribbon"])
def test_export_keeps_a_category_with_a_blank_first_value(tmp_path, vtype) -> None:
    controller = charts._from_csv(tmp_path, "Region,A,B", TREE, "gaps")
    charts._add(controller, vtype, "v", 40, 40, 600, 420, ("X-axis", "Region"), ("Y-axis", "A"), ("Y-axis", "B"))
    target = tmp_path / "out.csv"
    assert controller.export_visual_data_path("v", target), controller.statusMessage
    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    got = {r[0]: r[1:] for r in rows[1:]}
    want = {}
    for region in ("North", "South", "West"):
        found = [[r[i] for r in TREE if r[0] == region and r[i] != ""] for i in (1, 2)]
        want[region] = [str(sum(v)) if v else "" for v in found]
    assert got == want, rows


# ------------------------------------------------------------------------------------------------ real app, both palettes

from test_ux17_charts import ROWS, _build, _labels_on, _nodes, app  # noqa: E402, F401


def _readout(session) -> dict:
    return next(n["chart_readout"] for n in _nodes(session) if n.get("chart_readout"))


def _canvas(session) -> list:
    return next(n["geometry"] for n in _nodes(session)
                if (n.get("objectName") or "").startswith("chartCanvas_") and n.get("visible", True))


def _width(text: str, px: int = 10) -> int:
    from PySide6.QtGui import QFont, QFontMetrics
    from PySide6.QtWidgets import QApplication
    _width.app = QApplication.instance() or QApplication([])
    font = QFont("sans-serif")
    font.setPixelSize(px)
    return QFontMetrics(font).horizontalAdvance(text)


@pytest.mark.parametrize("type_id", ["column", "line", "area", "lineClusteredColumn"])  # waterfall labels step up the bars
def test_value_labels_fit_side_by_side(app, type_id: str) -> None:
    """OI-325: labels that would lie on each other are left out, so what is drawn fits across the chart."""
    session, out = app
    _build(session, type_id, option="data labels")
    _labels_on(session)
    session.driver.shot(out / f"oi325_{type_id}.png")
    labels = _readout(session).get("value_labels") or []
    assert labels, "no label at all"
    rows = 2 if type_id == "lineClusteredColumn" else 1  # a column row and a line row
    assert sum(_width(t) for t in labels) <= rows * _canvas(session)[2], labels


def _drop(session, type_id: str, *pairs: tuple[str, str]) -> None:
    session.new_clean_page([])
    d = session.driver
    d.click("name=visualTab_build")
    d.wait("idle")
    d.click(f"name=visualTypeButton_{type_id}")
    d.wait("idle")
    for field, well in pairs:
        d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
        d.wait("idle")


@pytest.mark.parametrize("type_id", ["stackedArea", "area100", "stackedColumn", "ribbon", "column", "line", "lineClusteredColumn"])
def test_wrapped_legend_stays_above_the_plot(app, type_id: str) -> None:
    """OI-326: the plot, and the top tick label on it (5 px above), start under the last legend row."""
    session, out = app
    value = "Column_Y_axis" if type_id == "lineClusteredColumn" else "Y_axis"
    legend = "Column_legend" if type_id == "lineClusteredColumn" else "Legend"
    _drop(session, type_id, ("Category", "X_axis"), ("Value1", value), ("SubCategory", legend))
    session.driver.shot(out / f"oi326_{type_id}.png")
    readout = _readout(session)
    assert readout["legend_bottom"] > 20, readout["legend_bottom"]  # the legend did wrap
    assert readout["plot_top"] - 5 >= readout["legend_bottom"], (readout["plot_top"], readout["legend_bottom"])


@pytest.mark.parametrize("type_id", ["column", "stackedColumn", "line", "bar"])
def test_small_panels_can_be_told_apart(app, type_id: str) -> None:
    """OI-280: a panel too small for axis labels numbers its marks, and one key on the card names every number."""
    session, out = app
    _build(session, type_id, option="small multiples")
    session.driver.shot(out / f"oi280_{type_id}.png")
    nodes = _nodes(session)
    key = next(str(n["text"]) for n in nodes if n.get("objectName") == "smallMultiplesKey" and n.get("visible", True))
    assert key.startswith("1 Cat0") and "2 Cat0" in key, key  # the snapshot cuts a text at 60 characters
    marks = [n for n in nodes if (n.get("objectName") or "").startswith("smallMultipleMark_") and n.get("visible", True)]
    assert marks and {str(n["text"]) for n in marks} <= {str(i) for i in range(1, 9)}
