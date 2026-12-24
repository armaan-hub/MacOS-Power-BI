from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, QPointF, QSettings, Qt, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtTest import QTest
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


_SCENES: list["_Scene"] = []


@pytest.fixture(autouse=True)
def _close_scenes() -> Iterator[None]:
    """OI-097: every scene shows the real window; one still shown after its test sat above the windows of later tests."""
    yield
    while _SCENES:
        scene = _SCENES.pop()
        scene.window.close()
        scene.window.deleteLater()
        scene.app.processEvents()


def _items(item: QQuickItem) -> Iterator[QQuickItem]:
    yield item
    for child in item.childItems():
        yield from _items(child)


class _Scene:
    def __init__(self, tmp_path: Path, tag: str, csv_text: str = SALES_CSV) -> None:
        self.app = QApplication.instance() or QApplication(["stale1 visual refresh"])
        self.dir = tmp_path / tag
        self.dir.mkdir()
        self.source = self.dir / "sales.csv"
        self.source.write_text(csv_text, encoding="utf-8")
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
        _SCENES.append(self)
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
        c.add_visual("slicer", "Category slicer", 230, 500, 200, 200)
        c.add_field_to_well("Fields", "Category")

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



def _click_slicer(scene: _Scene, slicer_title: str, label: str) -> None:
    """Sends a real left click to the slicer row that shows label."""
    slicer = next(
        item for item in _items(scene.window.contentItem())
        if item.property("visualTitle") == slicer_title
    )
    text = next(
        item for item in _items(slicer)
        if item.property("text") == label and item.isVisible()
    )
    point = text.mapToScene(QPointF(text.width() / 2, text.height() / 2)).toPoint()
    QTest.mouseClick(scene.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    scene.pump()


def _drawn_texts(scene: _Scene, object_name: str) -> list[str]:
    return scene.texts_under(scene.item(object_name))


BLANK_AMOUNT_CSV = "Category,Amount,Region\nA,,North\nB,25,South\nA,,South\nB,,North\n"


def test_blank_measure_after_slicer_clicks_draws_dash_everywhere(tmp_path: Path) -> None:
    scene = _Scene(tmp_path, "blank_measure", BLANK_AMOUNT_CSV)
    controller = scene.controller
    controller.add_visual("table", "Measure table", 150, 260, 300, 120)
    controller.add_field_to_well("Fields", _visual_measure_binding("Measure total"))
    scene.pump()
    _click_slicer(scene, "Region slicer", "South")
    assert controller.visualTableData("Measure table")["rows"][0]["values"] == ["25"]
    assert "25" in _drawn_texts(scene, "tableCard_Measure table")
    # South with Category A holds only blank amounts: the measure is blank, as the card draws it.
    _click_slicer(scene, "Category slicer", "A")
    assert scene.displayed_problems() == []
    assert controller.visualTableData("Measure table")["rows"][0]["values"] == [""]
    assert "25" not in _drawn_texts(scene, "tableCard_Measure table")
    assert "—" in _drawn_texts(scene, "cardVisual_Measure card")


def test_matrix_after_slicer_clicks_draws_no_old_value(tmp_path: Path) -> None:
    scene = _Scene(tmp_path, "matrix_blank", BLANK_AMOUNT_CSV)
    controller = scene.controller
    controller.add_visual("matrix", "Region matrix", 150, 260, 300, 120)
    controller.add_field_to_well("Rows", "Category")
    controller.add_field_to_well("Columns", "Region")
    controller.add_field_to_well("Values", "Amount")
    scene.pump()
    _click_slicer(scene, "Region slicer", "South")
    assert "25" in _drawn_texts(scene, "matrixCard_Region matrix")
    _click_slicer(scene, "Category slicer", "A")
    # Category A has no South row left: the matrix cell has no group and draws blank.
    assert controller.visualMatrixData("Region matrix")["rows"][0]["values"] == ["A", ""]
    assert "25" not in _drawn_texts(scene, "matrixCard_Region matrix")


def _wait_for_revision_change(scene: _Scene, before: int, max_pumps: int = 200) -> None:
    """Pumps until mainWindow.visualRevision (Main.qml's Qt.callLater-coalesced counter) moves from
    `before`, then once more for the card/table/matrix bindings that depend on it (re-evaluated on the
    same notify) to run, and stops there. A fixed pump count either stops too soon under load, before the
    coalesced change has run, or, pumped more to be safe, risks draining an event still queued from a
    neighbouring test in the same worker process and moving the revision again by coincidence.
    """
    for _ in range(max_pumps):
        scene.app.processEvents()
        if int(scene.window.property("visualRevision")) != before:
            scene.app.processEvents()
            return
    raise AssertionError("visualRevision did not move")


def test_each_visual_reads_its_data_once_per_action(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    counts: dict[str, int] = {"visualCardData": 0, "visualTableData": 0, "visualMatrixData": 0}

    def counted(name: str) -> None:
        original = getattr(StudioController, name)

        def wrapper(self: StudioController, *args: Any, **kwargs: Any) -> Any:
            counts[name] += 1
            return original(self, *args, **kwargs)

        monkeypatch.setattr(StudioController, name, wrapper)

    for name in counts:
        counted(name)
    scene = _Scene(tmp_path, "call_count")
    scene.pump()
    # The scene has two card visuals, one table and one matrix. One controller action moves the
    # revision once, so each visual reads its data once.
    for name in counts:
        counts[name] = 0
    revision = int(scene.window.property("visualRevision"))
    scene.controller.toggle_cross_filter("Region slicer", "North")
    _wait_for_revision_change(scene, revision)
    assert counts == {"visualCardData": 2, "visualTableData": 1, "visualMatrixData": 1}
    for name in counts:
        counts[name] = 0
    revision = int(scene.window.property("visualRevision"))
    scene.controller.selectVisual("Sales table")
    _wait_for_revision_change(scene, revision)
    assert counts == {"visualCardData": 2, "visualTableData": 1, "visualMatrixData": 1}
    # A mouse click on a slicer can move the revision twice (an asynchronous refresh reports a
    # second change), so it reads at most twice per visual.
    for name in counts:
        counts[name] = 0
    _click_slicer(scene, "Region slicer", "South")
    assert counts["visualCardData"] <= 4 and counts["visualTableData"] <= 2 and counts["visualMatrixData"] <= 2


def test_measure_only_table_with_no_source_rows_draws_dash(tmp_path: Path) -> None:
    scene = _Scene(tmp_path, "no_source_rows")
    controller = scene.controller
    controller.add_visual("table", "Measure table", 150, 260, 300, 120)
    controller.add_field_to_well("Fields", _visual_measure_binding("Measure total"))
    scene.pump()
    assert controller.addPageFilter(controller._table_catalog[0]["id"], "Region", "Nowhere")
    scene.pump()
    table = controller.visualTableData("Measure table")
    assert "error" not in table
    assert table["rows"][0]["values"] == [""]
    assert scene.displayed_problems() == []


def test_failing_slot_never_leaves_old_numbers_drawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scene = _Scene(tmp_path, "failing_slot")
    controller = scene.controller
    assert "47" in _drawn_texts(scene, "cardVisual_Total KPI")
    original_card = StudioController.visualCardData
    original_table = StudioController.visualTableData
    failing = {"on": False}

    def card(self: StudioController, name: str) -> dict[str, object]:
        if failing["on"] and name == "Total KPI":
            raise KeyError("simulated slot failure")
        return original_card(self, name)

    def table(self: StudioController, name: str) -> dict[str, object]:
        if failing["on"] and name == "Sales table":
            raise KeyError("simulated slot failure")
        return original_table(self, name)

    monkeypatch.setattr(StudioController, "visualCardData", card)
    monkeypatch.setattr(StudioController, "visualTableData", table)
    failing["on"] = True
    controller.toggle_cross_filter("Region slicer", "North")
    scene.pump()
    assert "47" not in _drawn_texts(scene, "cardVisual_Total KPI")
    assert "Error" in _drawn_texts(scene, "cardVisual_Total KPI")
    assert "could not be read" in " ".join(_drawn_texts(scene, "tableCard_Sales table"))
    assert "22" not in _drawn_texts(scene, "tableCard_Sales table")
