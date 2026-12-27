"""UX24.B4 words and look: OI-564, OI-439, OI-467, OI-475."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest

import test_ux6_analytics as ux6
from analytics_studio.controller import StudioController
from tests import test_ux20_b3_interactions as interactions
from test_ux7_drill_through import _build_report, _controller


def test_the_page_that_takes_the_field_is_not_said_to_be_missing(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)  # page 2 "Detail" is the only drill-through page, and it takes Region
    controller.setActivePage(1)
    controller.add_visual("column", "here by region", 460, 20, 300, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller._set_status("")
    assert controller.drillThroughTargets("here by region", "North") == []
    assert controller.statusMessage == ""


def test_another_page_still_says_that_no_page_takes_the_field(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller._set_status("")
    assert controller.drillThroughTargets("product slicer", "A") == []  # Product is on no page's drill-through well
    assert controller.statusMessage == "No drill-through page takes Product."


# ---- OI-439: the empty text of a table stands below its header -------------------------------------------------------

SHOTS = Path(os.environ.get("UX24_SHOTS", Path(tempfile.gettempdir()) / "ux24_shots"))
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml"


def _items(item):
    yield item
    for child in item.childItems():
        yield from _items(child)


def _grab_both(view, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication.instance()
    for scheme, colours in (("dark", Qt.ColorScheme.Dark), ("light", Qt.ColorScheme.Light)):
        app.styleHints().setColorScheme(colours)
        QTest.qWait(60)
        assert view.grabWindow().save(str(SHOTS / f"{name}_{scheme}.png"))
    app.styleHints().unsetColorScheme()


@pytest.mark.parametrize("width,height", [(320, 220), (640, 400)])
def test_the_no_rows_text_stands_below_the_header(width, height) -> None:
    ux6._app()
    view = QQuickView()
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.setSource(QUrl.fromLocalFile(str(QML / "TableCard.qml")))
    view.resize(width, height)
    root = view.rootObject()
    root.setProperty("title", "t")
    root.setProperty("tableData", {"columns": ["City", "Sales"], "rows": [], "total_rows": 0})
    view.show()
    QTest.qWait(150)
    empty = next(i for i in _items(root) if i.property("text") == "No rows match the current filters.")
    header = next(i for i in _items(root) if i.objectName() == "tableHeaderCell_t_0")
    text_box = empty.mapRectToItem(root, empty.boundingRect())
    header_box = header.mapRectToItem(root, header.boundingRect())
    assert empty.isVisible() and not text_box.intersects(header_box), (text_box, header_box)
    assert text_box.top() >= header_box.bottom() and text_box.bottom() <= height, (text_box, header_box)
    _grab_both(view, f"b4_439_{width}x{height}")
    view.close()


# ---- OI-467: two long titles that differ only in the middle read differently --------------------------------------

def test_titles_that_differ_only_in_the_middle_read_differently(tmp_path: Path) -> None:
    head, tail = "Stacked column chart of net sales by region and product ", " category for the whole year and every store"
    names = [head + "LY" + tail, head + "PY" + tail, "Card"]
    controller, _e, component, window, titles, modes = interactions._open(tmp_path, names)
    QTest.qWait(150)
    shown = [t.property("text") for t in titles]
    assert shown[0] != shown[1] and "LY" in shown[0] and "PY" in shown[1], shown
    assert shown[2] == "Card"
    for title, mode in zip(titles, modes):
        assert not title.property("truncated"), title.property("text")
        assert title.mapToScene(QPointF(0, title.height())).y() <= mode.mapToScene(QPointF(0, 0)).y()
    _grab_both(window, "b4_467")
    interactions._close(controller, component, window)


def test_equal_pairs_of_middle_different_titles_read_differently(tmp_path: Path) -> None:
    head, tail = "Stacked column chart of net sales by region and product ", " category for the whole year and every store"
    names = [head + middle + tail for middle in ("LY", "PY", "LY", "PY")]
    controller, _e, component, window, titles, _modes = interactions._open(tmp_path, ["a", "b", "c", "d"])
    for visual, name in zip(controller._active_page()["visuals"][1:], names):
        visual["title"] = name  # set directly: add_visual numbers an equal title
    controller.stateChanged.emit()
    QTest.qWait(200)
    titles = interactions.panes._all_named(window.contentItem(), "visualInteractionTitle")
    shown = [t.property("text") for t in titles]
    assert len(shown) == 4 and len(set(shown)) == 4, shown
    interactions._close(controller, component, window)


# ---- OI-475: a copy of a shape keeps its outline ------------------------------------------------------------------

def _glyph(name: str):
    view = QQuickView()
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.setSource(QUrl.fromLocalFile(str(QML / "ShapeGlyph.qml")))
    view.rootObject().setProperty("shapeName", name)
    view.resize(120, 100)
    view.show()
    QTest.qWait(150)
    image = view.grabWindow()
    view.close()
    return image


def test_a_pasted_duplicated_and_reopened_oval_is_drawn_as_an_oval(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("shape", "Oval", 100, 100, 100, 100)
    controller.selectVisual("Oval")
    controller.copy_selected_visual()
    controller.paste_visual()
    controller.paste_visual()
    controller.duplicate_page(controller._active_page_id)
    saved = tmp_path / "shapes.npa"
    assert controller._save_to(saved), controller.statusMessage
    other = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert other.open_project_path(saved), other.statusMessage
    pages = other._project["report"]["pages"]
    titles = [str(v["title"]) for page in pages for v in page["visuals"]]
    assert len(titles) == 6 and "Oval (2)" in titles, titles
    oval, rectangle = _glyph("Oval"), _glyph("Rectangle")
    assert oval != rectangle
    for title in titles:
        assert _glyph(title) == oval, title
    SHOTS.mkdir(parents=True, exist_ok=True)
    for scheme in ("dark", "light"):  # the glyph has its own colours: one picture for both
        assert _glyph("Oval (2)").save(str(SHOTS / f"b4_475_oval_copy_{scheme}.png"))
