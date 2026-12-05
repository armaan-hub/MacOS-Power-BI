"""Offscreen QML checks: names in the Data and Visualizations panes stay tell-apart-able."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPoint, QPointF, QSettings, QUrl, Qt
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")

QML_PATH = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"
LONG_COLUMN = "Customer Segment Description Long Name For Quarterly Review"


def _items(root: QQuickItem):
    yield root
    for child in root.childItems():
        yield from _items(child)


def _named(root: QQuickItem, name: str) -> QQuickItem | None:
    return next((item for item in _items(root) if item.objectName() == name), None)


def _all_named(root: QQuickItem, name: str) -> list[QQuickItem]:
    return [item for item in _items(root) if item.objectName() == name]


def _app() -> QApplication:
    return QApplication.instance() or QApplication(["view3 pane tests"])


def _controller(tmp_path: Path) -> StudioController:
    app = _app()
    csv_path = tmp_path / "Sales.csv"
    csv_path.write_text(
        f"{LONG_COLUMN},Amount\nNorth,10\nSouth,20\n", encoding="utf-8"
    )
    controller = StudioController(
        app, QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    )
    assert controller._commit_import(csv_path, parse_file(csv_path))
    assert controller.create_measure("Net Sales Total", "SUM(Sales[Amount])")
    assert controller.create_measure("Net Margin Ratio", "DIVIDE(SUM(Sales[Amount]), 2)")
    controller._active_page()["visuals"] = []
    controller.setCurrentView("Report")
    return controller


def _load_main(controller: StudioController):  # returns engine, component, window
    app = _app()
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(QML_PATH)))
    assert not component.isError(), "\n".join(e.toString() for e in component.errors())
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None, "\n".join(e.toString() for e in component.errors())
    window.resize(1600, 900)
    window.setProperty("dataPaneExpanded", True)
    window.show()
    app.processEvents()
    return engine, component, window


def _click(window, item: QQuickItem) -> None:
    point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    QTest.mouseClick(
        window,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(round(point.x()), round(point.y())),
    )
    _app().processEvents()


def _binding_for(controller: StudioController, dax_name: str) -> str:
    return next(
        node["binding"]
        for node in controller.fieldTreeFlatNodes
        if isinstance(node, dict) and node.get("daxName") == dax_name
    )


def test_measure_rows_show_their_own_names_not_the_prefix(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _engine, component, window = _load_main(controller)
    root = window.contentItem()
    shown = []
    for dax_name in ("Net Sales Total", "Net Margin Ratio"):
        binding = _binding_for(controller, dax_name)
        name_item = _named(root, "reportFieldName_" + binding)
        assert name_item is not None, f"Measure row {dax_name!r} has no drawn name."
        assert name_item.property("text") == dax_name
        shown.append(name_item.property("text"))
    assert shown[0] != shown[1]
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_long_column_names_keep_full_text_in_row(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _engine, component, window = _load_main(controller)
    root = window.contentItem()
    name_item = _named(root, "reportFieldName_" + LONG_COLUMN)
    assert name_item is not None, "Long column row has no drawn name."
    assert name_item.property("text") == LONG_COLUMN
    assert isinstance(name_item.property("truncated"), bool)
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_measure_row_add_button_still_adds_measure_to_visual(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _engine, component, window = _load_main(controller)
    controller.add_visual("table", "Totals", 40, 40, 360, 240)
    controller.selectVisual("Totals")
    _app().processEvents()
    root = window.contentItem()
    binding = _binding_for(controller, "Net Sales Total")
    add_button = _named(root, "reportFieldAdd_" + binding)
    assert add_button is not None
    _click(window, add_button)
    option = _named(root, "reportFieldWell_Fields")
    assert option is not None, "The Fields well option did not open."
    _click(window, option)
    fields = next(w for w in controller.activeVisualWells if w["name"] == "Fields")["fields"]
    assert any(binding in str(field) for field in fields)
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_visual_interaction_titles_fit_inside_visualizations_pane(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller._active_page()["visuals"] = []
    controller.add_visual("bar", "Net Sales Region Breakdown Chart", 40, 40, 360, 240)
    controller.add_visual("column", "Net Margin Ratio Target Chart", 420, 40, 360, 240)
    controller.selectVisual("Net Sales Region Breakdown Chart")
    controller.setCurrentView("Report")
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    root = window.contentItem()
    pane = _named(root, "visualizationsPane")
    assert pane is not None
    titles = _all_named(root, "visualInteractionTitle")
    modes = _all_named(root, "visualInteractionMode")
    assert titles, "Visual interactions list is not shown."
    assert len(titles) == len(modes)
    for item in titles + modes:
        mapped = item.mapToItem(pane, QPointF(0, 0))
        assert mapped.x() >= 0, f"{item.objectName()} sticks out on the left."
        assert mapped.x() + item.width() <= pane.width(), (
            f"{item.objectName()} sticks out of the pane."
        )
    title = titles[0]
    assert title.property("text") == "Net Margin Ratio Target Chart"
    controller._dirty = False
    component.deleteLater()
    window.close()
