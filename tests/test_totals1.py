from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF, QSettings, Qt, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio.controller import StudioController, _visual_measure_binding
from analytics_studio.file_import import parse_file
from analytics_studio.measures import MeasureError
from tests.hide_windows import hide_new_windows  # noqa: F401  (autouse)

QQuickStyle.setStyle("Basic")

MAIN_QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"
GROUPS = 60  # more than the 50 rows a Table shows
MEASURES = {
    "Sum amount": "SUM(sales[Amount])",
    "Avg amount": "AVERAGE(sales[Amount])",
    "Distinct categories": "DISTINCTCOUNT(sales[Category])",
    "Amount ratio": "DIVIDE(SUM(sales[Amount]), COUNTROWS(sales))",
    "All regions amount": "CALCULATE(SUM(sales[Amount]), ALL(sales[Region]))",
    "Selected amount": "CALCULATE(SUM(sales[Amount]), ALLSELECTED(sales))",
}
FILTERS = ["none", "slicer", "page", "visual", "cross"]


def _csv() -> str:
    lines = ["Category,Amount,Region"]
    for index in range(GROUPS):
        lines.append(f"C{index:02d},{index + 1},North")
        lines.append(f"C{index:02d},{2 * index + 5},South")
    return "\n".join(lines) + "\n"


@pytest.fixture(autouse=True)
def _no_dialogs(monkeypatch: pytest.MonkeyPatch) -> None:
    # Any confirmation or message box would block the offscreen run; answer them with the default.
    for name in ("question", "warning", "information", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes))


def _items(item: QQuickItem) -> Iterator[QQuickItem]:
    yield item
    for child in item.childItems():
        yield from _items(child)


def _controller(tmp_path: Path, tag: str) -> StudioController:
    app = QApplication.instance() or QApplication(["totals1"])
    directory = tmp_path / tag
    directory.mkdir()
    source = directory / "sales.csv"
    source.write_text(_csv(), encoding="utf-8")
    controller = StudioController(app, QSettings(str(directory / "settings.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    for name, expression in MEASURES.items():
        assert controller.create_measure(name, expression), controller.statusMessage
    controller.add_visual("slicer", "Region slicer", 14, 500, 200, 200)
    controller.add_field_to_well("Fields", "Region")
    controller.add_visual("table", "Other table", 230, 500, 200, 200)
    controller.add_field_to_well("Fields", "Category")
    return controller


def _table(controller: StudioController, measure: str) -> str:
    """Adds one Table per measure: Category plus the measure (the first dimension is the total label)."""
    title = f"Table {measure}"
    controller.add_visual("table", title, 14, 14, 420, 260)
    controller.add_field_to_well("Fields", "Category")
    controller.add_field_to_well("Fields", _visual_measure_binding(measure))
    return title


def _card(controller: StudioController, measure: str) -> str:
    title = f"Card {measure}"
    controller.add_visual("card", title, 14, 14, 120, 80)
    controller.add_field_to_well("Fields", _visual_measure_binding(measure))
    return title


def _apply_filter(controller: StudioController, kind: str, table_title: str, card_title: str) -> None:
    table_id = controller._table_catalog[0]["id"]
    if kind == "slicer":
        controller.toggle_cross_filter("Region slicer", "North")
    elif kind == "page":
        assert controller.addPageFilter(table_id, "Region", "South")
    elif kind == "visual":
        # A visual filter belongs to one visual, so the card gets the same filter to compare with.
        assert controller.addVisualFilter(table_title, table_id, "Region", "North")
        assert controller.addVisualFilter(card_title, table_id, "Region", "North")
    elif kind == "cross":
        controller.toggle_cross_filter("Other table", "C01")


def _number(text: str) -> float:
    return float(text.replace(",", ""))


@pytest.mark.parametrize("kind", FILTERS)
@pytest.mark.parametrize("measure", list(MEASURES))
def test_total_equals_card_under_same_filters(tmp_path: Path, measure: str, kind: str) -> None:
    controller = _controller(tmp_path, f"{measure}-{kind}".replace(" ", "_"))
    table = _table(controller, measure)
    card = _card(controller, measure)
    _apply_filter(controller, kind, table, card)

    totals = controller.visualTableTotals(table)
    if controller.visualTableData(table)["total_rows"] == 0:
        assert totals == {}
        return
    assert totals["cells"][0] == "Total"
    assert totals["cells"][1] == controller.visualCardData(card)["value"]


def test_sum_total_covers_every_group_not_only_shown_rows(tmp_path: Path) -> None:
    controller = _controller(tmp_path, "sum_all")
    table = _table(controller, "Sum amount")
    card = _card(controller, "Sum amount")

    data = controller.visualTableData(table)
    totals = controller.visualTableTotals(table)
    assert data["total_rows"] == GROUPS
    assert len(data["rows"]) == 50
    # Every amount once: 1..60 plus 2i+5 for i in 0..59.
    assert _number(totals["cells"][1]) == sum(range(1, GROUPS + 1)) + sum(2 * i + 5 for i in range(GROUPS))
    assert totals["cells"][1] == controller.visualCardData(card)["value"]


def test_ratio_and_average_total_are_not_row_sums(tmp_path: Path) -> None:
    controller = _controller(tmp_path, "avg")
    avg_table = _table(controller, "Avg amount")
    totals = controller.visualTableTotals(avg_table)
    shown = [_number(row["values"][1]) for row in controller.visualTableData(avg_table)["rows"]]
    assert _number(totals["cells"][1]) != pytest.approx(sum(shown))
    assert _number(totals["cells"][1]) == pytest.approx(
        (sum(range(1, GROUPS + 1)) + sum(2 * i + 5 for i in range(GROUPS))) / (2 * GROUPS)
    )


def test_empty_result_has_no_total(tmp_path: Path) -> None:
    controller = _controller(tmp_path, "empty")
    table = _table(controller, "Sum amount")
    table_id = controller._table_catalog[0]["id"]
    assert controller.addPageFilter(table_id, "Region", "Nowhere")
    assert controller.visualTableData(table)["rows"] == []
    assert controller.visualTableTotals(table) == {}


def test_measure_only_table_has_no_total(tmp_path: Path) -> None:
    controller = _controller(tmp_path, "measure_only")
    controller.add_visual("table", "Only measure", 14, 14, 420, 260)
    controller.add_field_to_well("Fields", _visual_measure_binding("Sum amount"))
    assert controller.visualTableTotals("Only measure") == {}


def test_failing_measure_shows_card_error_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _controller(tmp_path, "failing")
    table = _table(controller, "Sum amount")
    card = _card(controller, "Sum amount")
    original = controller._measure_value_for_visual_group

    def broken(measure_name: str, *args: Any, **kwargs: Any) -> Any:
        if measure_name == "Sum amount":
            raise MeasureError("boom")
        return original(measure_name, *args, **kwargs)

    monkeypatch.setattr(controller, "_measure_value_for_visual_group", broken)
    assert controller.visualTableTotals(table)["cells"][1] == "Error"
    assert controller.visualCardData(card)["value"] == "Error"


def test_measure_edit_changes_total(tmp_path: Path) -> None:
    controller = _controller(tmp_path, "edit")
    table = _table(controller, "Sum amount")
    before = _number(controller.visualTableTotals(table)["cells"][1])
    assert controller.update_measure("Sum amount", "Sum amount", "SUM(sales[Amount]) * 2")
    assert _number(controller.visualTableTotals(table)["cells"][1]) == pytest.approx(before * 2)


def test_slicer_change_changes_total_with_card(tmp_path: Path) -> None:
    controller = _controller(tmp_path, "slicer_change")
    table = _table(controller, "Sum amount")
    card = _card(controller, "Sum amount")
    before = controller.visualTableTotals(table)["cells"][1]
    controller.toggle_cross_filter("Region slicer", "North")
    after = controller.visualTableTotals(table)["cells"][1]
    assert after != before
    assert after == controller.visualCardData(card)["value"]


# Drawn-text and click checks run through the real QML window (offscreen, no visible window).


class _Window:
    def __init__(self, controller: StudioController) -> None:
        self.engine = QQmlEngine()
        # Keep the component on self: a local one is freed and takes the window with it.
        self.component = QQmlComponent(self.engine)
        self.component.loadUrl(QUrl.fromLocalFile(str(MAIN_QML)))
        assert not self.component.isError(), "\n".join(error.toString() for error in self.component.errors())
        self.window = self.component.createWithInitialProperties({"studioController": controller})
        assert self.window is not None
        self.window.show()
        controller.setCurrentView("Report")
        self.app = QApplication.instance()
        self.pump()

    def pump(self) -> None:
        for _ in range(3):
            self.app.processEvents()

    def settle(self, root: QQuickItem, max_rounds: int = 50) -> None:
        # A size change reaches the layouts through a polish pass that a fixed number of processEvents calls
        # does not always run offscreen. Pump and polish every item under `root` until the geometry stops moving.
        def snapshot() -> list[tuple[float, float, float, float, bool]]:
            return [
                (item.x(), item.y(), item.width(), item.height(), bool(item.isVisible()))
                for item in _items(root)
            ]

        previous = None
        for _ in range(max_rounds):
            self.pump()
            for item in _items(root):
                item.ensurePolished()
            current = snapshot()
            if current == previous:
                return
            previous = current
        raise AssertionError(f"layout did not settle in {max_rounds} rounds")

    def item(self, object_name: str) -> QQuickItem:
        return next(item for item in _items(self.window.contentItem()) if item.objectName() == object_name)


@pytest.fixture()
def qml_scene(tmp_path: Path) -> tuple[StudioController, _Window, str]:
    controller = _controller(tmp_path, "qml")
    table = _table(controller, "Sum amount")
    controller.setCurrentView("Report")
    window = _Window(controller)
    # showTotal depends on titleRow.implicitHeight and the "Showing" line, both set by a polish pass that a
    # fixed pump() does not always complete under load (the same cause f0554a87 settled for the resize tests
    # below); settle the table's own holder so every test built on this fixture sees the row's final state.
    window.settle(window.item(f"tableCard_{table}").parentItem())
    return controller, window, table


def _drawn_texts(item: QQuickItem) -> list[str]:
    return [str(child.property("text")) for child in _items(item) if child.property("text") is not None]


def test_total_row_is_drawn_and_matches_controller(qml_scene: tuple[StudioController, _Window, str]) -> None:
    controller, window, table = qml_scene
    totals_row = window.item(f"tableTotal_{table}")
    assert totals_row.property("visible") is True
    drawn = _drawn_texts(totals_row)
    assert "Total" in drawn
    assert controller.visualTableTotals(table)["cells"][1] in drawn


def test_clicking_total_does_not_filter(qml_scene: tuple[StudioController, _Window, str]) -> None:
    controller, window, table = qml_scene
    totals_row = window.item(f"tableTotal_{table}")
    filters_before = dict(controller._cross_filters)
    before = controller.visualTableTotals(table)
    center = totals_row.mapToScene(QPointF(totals_row.width() / 2, totals_row.height() / 2))
    QTest.mouseClick(window.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center.toPoint())
    window.pump()
    assert dict(controller._cross_filters) == filters_before
    assert controller.visualTableTotals(table) == before


def test_total_updates_after_measure_edit_in_window(qml_scene: tuple[StudioController, _Window, str]) -> None:
    controller, window, table = qml_scene
    assert controller.update_measure("Sum amount", "Sum amount", "SUM(sales[Amount]) * 2")
    window.pump()
    expected = controller.visualTableTotals(table)["cells"][1]
    assert expected in _drawn_texts(window.item(f"tableTotal_{table}"))


def test_total_row_hidden_when_visual_too_small(qml_scene: tuple[StudioController, _Window, str]) -> None:
    _controller, window, table = qml_scene
    holder = window.item(f"tableCard_{table}").parentItem()
    total = window.item(f"tableTotal_{table}")
    assert total.property("visible") is True
    holder.setProperty("height", 140)  # the 330x140 card: header and one row would not fit
    holder.setProperty("width", 330)
    window.settle(holder)
    assert total.property("visible") is False
    holder.setProperty("height", 260)
    holder.setProperty("width", 420)
    window.settle(holder)
    assert total.property("visible") is True


def test_total_scroll_area_keeps_header_and_one_row(qml_scene: tuple[StudioController, _Window, str]) -> None:
    _controller, window, table = qml_scene
    holder = window.item(f"tableCard_{table}").parentItem()
    total = window.item(f"tableTotal_{table}")
    scroll = window.item(f"tableScroll_{table}")
    shown_at_least_once = False
    for height in range(120, 301, 10):
        holder.setProperty("height", height)
        window.settle(holder)
        if total.property("visible") is True:
            shown_at_least_once = True
            # Header (28) plus one full row (26) must fit in the scroll area.
            assert scroll.property("height") >= 54, f"height {height}: scroll area {scroll.property('height')}"
    assert shown_at_least_once


class _CallCounter:
    def __init__(self, controller: StudioController, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls = 0
        original = controller._measure_value_for_visual_group

        def counted(*args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(controller, "_measure_value_for_visual_group", counted)


def test_related_table_total_evaluates_no_measure(monkeypatch: pytest.MonkeyPatch) -> None:
    # Reuses the related-table fixture of the cross-table lifecycle tests (regions 2, orders 3).
    import test_cross_table_table_visual_lifecycle as cross

    case = cross.CrossTableTableVisualLifecycleTests(
        methodName="test_related_region_column_groups_qualified_measure_across_lifecycle"
    )
    cross.CrossTableTableVisualLifecycleTests.setUpClass()
    case.setUp()
    try:
        controller = case.controller("cross-totals.ini")
        case.import_sources(controller, case.regions_path, case.orders_path)
        regions_id = case.source_id(controller, case.regions_path.name)
        assert case.add_relationship(
            controller,
            from_source=case.regions_path.name,
            from_column="RegionID",
            to_source=case.orders_path.name,
            to_column="RegionID",
            cardinality="one_to_many",
            cross_filter="single",
        )
        case.add_order_amount_table_visual(controller, regions_source_id=regions_id)
        counter = _CallCounter(controller, monkeypatch)

        data = controller.visualTableData("Orders by region")
        assert len(data["rows"]) == 2
        assert counter.calls == 2  # the rows path evaluates one measure per group, as before

        counter.calls = 0
        assert controller.visualTableTotals("Orders by region") == {}
        assert counter.calls == 0  # a related-table total evaluates no measure at all
    finally:
        case.tearDown()
