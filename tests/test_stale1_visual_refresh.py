from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, QSettings, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio.controller import StudioController, _visual_measure_binding
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")

MAIN_QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"
SALES_CSV = "Category,Amount,Region\nA,10,North\nB,25,South\nA,12,North\n"
REFRESHED_CSV = "Category,Amount,Region\nA,30,North\nB,50,South\n"


@pytest.fixture(autouse=True)
def _no_dialogs(monkeypatch: pytest.MonkeyPatch) -> None:
    # Any confirmation or message box would block the offscreen run; answer them with the default.
    for name in ("question", "warning", "information", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes))


def _items(item: QQuickItem) -> Iterator[QQuickItem]:
    yield item
    for child in item.childItems():
        yield from _items(child)


class _Scene:
    def __init__(self, tmp_path: Path, tag: str) -> None:
        self.app = QApplication.instance() or QApplication(["stale1 visual refresh"])
        self.dir = tmp_path / tag
        self.dir.mkdir()
        self.source = self.dir / "sales.csv"
        self.source.write_text(SALES_CSV, encoding="utf-8")
        self.controller = StudioController(
            self.app, QSettings(str(self.dir / "settings.ini"), QSettings.Format.IniFormat)
        )
        assert self.controller._commit_import(self.source, parse_file(self.source))
        assert self.controller.create_measure("Measure total", "SUM(sales[Amount])"), self.controller.statusMessage
        self._add_visuals()
        self.engine = QQmlEngine()
        self.component = QQmlComponent(self.engine)
        self.component.loadUrl(QUrl.fromLocalFile(str(MAIN_QML)))
        assert not self.component.isError(), "\n".join(error.toString() for error in self.component.errors())
        self.window = self.component.createWithInitialProperties({"studioController": self.controller})
        assert self.window is not None
        self.window.show()
        self.controller.setCurrentView("Report")
        self.pump()

    def _add_visuals(self) -> None:
        c = self.controller
        c.add_visual("card", "Total KPI", 14, 14, 120, 80)
        c.add_field_to_well("Fields", "Amount")
        c.add_visual("card", "Measure card", 600, 300, 120, 80)
        c.add_field_to_well("Fields", _visual_measure_binding("Measure total"))
        c.add_visual("table", "Sales table", 150, 14, 300, 200)
        c.add_field_to_well("Fields", "Category")
        c.add_field_to_well("Fields", "Amount")
        c.add_visual("matrix", "Sales matrix", 470, 14, 300, 200)
        c.add_field_to_well("Rows", "Category")
        c.add_field_to_well("Values", "Amount")
        c.add_visual("column", "Cat chart", 14, 300, 300, 200)
        c.add_field_to_well("X-axis", "Category")
        c.add_field_to_well("Y-axis", "Amount")
        c.add_visual("slicer", "Region slicer", 14, 500, 200, 200)
        c.add_field_to_well("Fields", "Region")

    def pump(self) -> None:
        for _ in range(3):
            self.app.processEvents()

    def item(self, object_name: str) -> QQuickItem:
        return next(item for item in _items(self.window.contentItem()) if item.objectName() == object_name)

    def texts_under(self, item: QQuickItem) -> list[str]:
        return [str(child.property("text")) for child in _items(item) if child.property("text") is not None]

    def displayed_problems(self) -> list[str]:
        """Compares what each visual draws (its bound data and its drawn text) with the controller."""
        problems: list[str] = []
        c = self.controller
        card_titles = ["Total KPI", "Measure card"]
        for title in card_titles:
            truth = c.visualCardData(title)
            card = self.item(f"cardVisual_{title}")
            if card.property("cardData") != truth:
                problems.append(f"card {title}: bound data {card.property('cardData')} != {truth}")
            value = str(truth["value"] or "—")
            if value not in self.texts_under(card):
                problems.append(f"card {title}: value {value} not drawn")
        for name, truth in (
            ("tableCard_Sales table", c.visualTableData("Sales table")),
            ("matrixCard_Sales matrix", c.visualMatrixData("Sales matrix")),
        ):
            shown = self.item(name).property("tableData")
            if shown.get("rows") != truth.get("rows") or shown.get("columns") != truth.get("columns"):
                problems.append(f"{name}: bound rows {shown.get('rows')} != {truth.get('rows')}")
        return problems


def _edit(scene: _Scene, action: Callable[[_Scene], Any]) -> None:
    action(scene)
    scene.pump()


EVENTS: dict[str, Callable[[_Scene], Any]] = {
    "slicer_click": lambda s: s.controller.toggle_cross_filter("Region slicer", "North"),
    "page_filter_add": lambda s: s.controller.addPageFilter(s.controller._table_catalog[0]["id"], "Region", "North"),
    "page_filter_clear": lambda s: (
        s.controller.addPageFilter(s.controller._table_catalog[0]["id"], "Region", "North"),
        s.pump(),
        s.controller.clear_filters(),
    ),
    "visual_filter_add": lambda s: s.controller.addVisualFilter(
        "Sales table", s.controller._table_catalog[0]["id"], "Region", "North"
    ),
    "cross_filter_chart": lambda s: s.controller.toggle_cross_filter("Cat chart", "A"),
    "cross_filter_table": lambda s: s.controller.toggle_cross_filter("Sales table", "A"),
    "measure_edit": lambda s: s.controller.update_measure("Measure total", "Measure total", "SUM(sales[Amount])*10"),
    "measure_create": lambda s: s.controller.create_measure("Measure double", "SUM(sales[Amount])*2"),
    "calculated_column_change": lambda s: s.controller.add_field_to_well("Fields", "Region"),
    "field_well_change": lambda s: (s.controller.selectVisual("Sales table"), s.controller.add_field_to_well("Fields", "Region")),
    "format_change": lambda s: (s.controller.selectVisual("Total KPI"), s.controller.set_visual_property("color", "#FF0000")),
    "page_switch": lambda s: (s.controller.add_page(), s.controller.setActivePage(0)),
    "refresh": lambda s: (s.source.write_text(REFRESHED_CSV, encoding="utf-8"), s.controller.refresh_source()),
}


@pytest.mark.parametrize("event", sorted(EVENTS))
def test_visuals_show_controller_data_after_event(tmp_path: Path, event: str) -> None:
    scene = _Scene(tmp_path, event)
    assert scene.displayed_problems() == []
    _edit(scene, EVENTS[event])
    assert scene.displayed_problems() == []


def test_project_open_over_open_project_refreshes_visuals(tmp_path: Path) -> None:
    scene = _Scene(tmp_path, "project_open")
    saved = scene.dir / "saved.npa"
    assert scene.controller._save_to(saved)
    scene.source.write_text(REFRESHED_CSV, encoding="utf-8")
    scene.controller.refresh_source()
    scene.pump()
    assert scene.displayed_problems() == []
    assert scene.controller.open_project_path(saved)
    scene.pump()
    assert scene.displayed_problems() == []


def test_card_value_changes_on_slicer_click_and_refresh(tmp_path: Path) -> None:
    scene = _Scene(tmp_path, "value_moves")
    assert scene.controller.visualCardData("Total KPI")["value"] == "47"
    scene.controller.toggle_cross_filter("Region slicer", "North")
    scene.pump()
    assert scene.controller.visualCardData("Total KPI")["value"] == "22"
    assert scene.item("cardVisual_Total KPI").property("cardData")["value"] == "22"
    scene.controller.toggle_cross_filter("Region slicer", "North")
    scene.pump()
    assert scene.item("cardVisual_Total KPI").property("cardData")["value"] == "47"


def test_unchanged_table_keeps_scroll_position_and_rows(tmp_path: Path) -> None:
    scene = _Scene(tmp_path, "unchanged_table")
    controller = scene.controller
    table = scene.item("tableCard_Sales table")
    flick = next(item for item in _items(table) if item.property("contentHeight") is not None)
    flick.setProperty("contentY", 12.0)
    scene.pump()
    row = scene.item("tableRow_Sales table_0")
    controller.selectVisual("Total KPI")  # a selection does not change the table's data
    scene.pump()
    assert flick.property("contentY") == 12.0
    assert scene.item("tableRow_Sales table_0") is row
    assert scene.displayed_problems() == []
