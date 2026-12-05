"""Offscreen QML checks: the Report Data pane field check box is Power BI-sized, so names get the room."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPoint, QPointF, QSettings, QUrl, Qt
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQml import QQmlExpression
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")

QML_PATH = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"
LONG_COLUMN = "Customer Segment Description Long Name For Quarterly Review"
VAT = "Output VAT"
VAT_LONGER = "Output VAT less recorded input VAT"


def _items(root: QQuickItem):
    yield root
    for child in root.childItems():
        yield from _items(child)


def _named(root: QQuickItem, name: str) -> QQuickItem | None:
    return next((item for item in _items(root) if item.objectName() == name), None)


def _app() -> QApplication:
    return QApplication.instance() or QApplication(["view4 checkbox tests"])


def _controller(tmp_path: Path) -> StudioController:
    app = _app()
    csv_path = tmp_path / "Sales.csv"
    csv_path.write_text(f"{LONG_COLUMN},Amount\nNorth,10\nSouth,20\n", encoding="utf-8")
    controller = StudioController(
        app, QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    )
    assert controller._commit_import(csv_path, parse_file(csv_path))
    assert controller.create_measure(VAT, "SUM(Sales[Amount])")
    assert controller.create_measure(VAT_LONGER, "SUM(Sales[Amount])")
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


def _under(item: QQuickItem, object_name: str) -> bool:
    parent = item.parentItem()
    while parent is not None:
        if parent.objectName() == object_name:
            return True
        parent = parent.parentItem()
    return False


def _report_check(root: QQuickItem, binding: str) -> QQuickItem:
    """The check box drawn in the Report Data pane field list (not the Data view copy)."""
    boxes = [
        item
        for item in _items(root)
        if item.objectName() == "fieldCheck_" + binding
        and item.isVisible()
        and _under(item, "reportFieldsList")
    ]
    assert len(boxes) == 1, f"expected one drawn Report check box for {binding}, got {len(boxes)}"
    return boxes[0]


def _report_name(root: QQuickItem, binding: str) -> QQuickItem:
    name = _named(root, "reportFieldName_" + binding)
    assert name is not None and name.isVisible(), f"no drawn Report name for {binding}"
    return name


def _indicator_color(box: QQuickItem) -> str:
    return str(box.property("indicator").property("color").name())


def _qml(item: QQuickItem, source: str):
    """Evaluate QML in the item's scope."""
    expression = QQmlExpression(QQmlEngine.contextForObject(item), item, source)
    value, _ok = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return value


def test_report_check_box_indicator_is_power_bi_sized(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _engine, component, window = _load_main(controller)
    root = window.contentItem()
    box = _report_check(root, _binding_for(controller, VAT))
    indicator = box.property("indicator")
    assert 12 <= indicator.width() <= 16, indicator.width()
    assert 12 <= indicator.height() <= 16, indicator.height()
    assert box.width() <= 18, box.width()
    # The click area stays as tall as the field row (the Select button is 28 px).
    row_button = _report_name(root, _binding_for(controller, VAT)).parentItem().parentItem()
    assert box.height() >= row_button.height() >= 28, (box.height(), row_button.height())
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_report_name_column_is_wider_and_output_vat_shows_whole(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    root = window.contentItem()
    short = _report_name(root, _binding_for(controller, VAT))
    longer = _report_name(root, _binding_for(controller, VAT_LONGER))
    # Before the change the name column was 51 px; "Output VAT" needs about 53 px.
    assert short.width() > 51, short.width()
    assert not short.property("truncated"), "Output VAT is cut"
    assert short.property("text") == VAT
    assert longer.property("text") == VAT_LONGER
    assert short.property("text") != longer.property("text")
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_report_check_box_states_and_click_add_remove(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("column", "Output VAT Chart", 40, 40, 300, 200)
    controller.selectVisual("Output VAT Chart")
    binding = _binding_for(controller, VAT)
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    root = window.contentItem()
    box = _report_check(root, binding)
    assert box.isEnabled()
    assert not controller.isFieldInVisual(binding)
    _click(window, box)
    assert controller.isFieldInVisual(binding), "clicking the box did not add the field"
    checked_box = _report_check(window.contentItem(), binding)
    assert checked_box.property("checked") is True
    _click(window, checked_box)
    assert not controller.isFieldInVisual(binding), "clicking the box did not remove the field"
    controller._dirty = False
    component.deleteLater()
    window.close()



def test_report_check_box_checked_unchecked_and_disabled_look_different(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    binding = _binding_for(controller, VAT)
    controller.add_visual("column", "Output VAT Chart", 40, 40, 300, 200)
    controller.selectVisual("Output VAT Chart")
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    unchecked = _indicator_color(_report_check(window.contentItem(), binding))
    _click(window, _report_check(window.contentItem(), binding))
    checked = _indicator_color(_report_check(window.contentItem(), binding))
    assert checked != unchecked, "checked box looks the same as unchecked"
    controller._dirty = False
    component.deleteLater()
    window.close()
    # Disabled: no visual selected, so the box cannot add the field.
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    controller = _controller(second_dir)
    binding = _binding_for(controller, VAT)
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    disabled_box = _report_check(window.contentItem(), binding)
    assert not disabled_box.isEnabled()
    assert _indicator_color(disabled_box) not in (checked, unchecked)
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_report_check_box_shows_keyboard_focus_ring(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    binding = _binding_for(controller, VAT)
    controller.add_visual("column", "Output VAT Chart", 40, 40, 300, 200)
    controller.selectVisual("Output VAT Chart")
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    box = _report_check(window.contentItem(), binding)
    indicator = box.property("indicator")
    unfocused_width = _qml(indicator, "border.width")
    assert not box.property("visualFocus")
    box.forceActiveFocus(Qt.FocusReason.TabFocusReason)
    _app().processEvents()
    assert box.property("visualFocus"), "Tab focus does not reach the check box"
    assert _qml(indicator, "border.width") == 2 and unfocused_width == 1
    assert str(_qml(indicator, "border.color").name()) == "#0078d4"
    assert not controller.isFieldInVisual(binding)
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_report_check_box_shows_mouse_press(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    binding = _binding_for(controller, VAT)
    controller.add_visual("column", "Output VAT Chart", 40, 40, 300, 200)
    controller.selectVisual("Output VAT Chart")
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    box = _report_check(window.contentItem(), binding)
    resting = _indicator_color(box)
    point = box.mapToScene(QPointF(box.width() / 2, box.height() / 2))
    QTest.mousePress(
        window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        QPoint(round(point.x()), round(point.y())),
    )
    _app().processEvents()
    assert box.property("down"), "pressed check box is not down"
    assert _indicator_color(box) != resting, "press shows no shading"
    QTest.mouseRelease(
        window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        QPoint(round(point.x()), round(point.y())),
    )
    _app().processEvents()
    assert controller.isFieldInVisual(binding), "release did not toggle the field"
    controller._dirty = False
    component.deleteLater()
    window.close()
