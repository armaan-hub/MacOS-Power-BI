"""Offscreen QML checks: the Visualizations pane scrolls its Build content, so lower controls stay reachable."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")

QML_PATH = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"


def _app() -> QApplication:
    return QApplication.instance() or QApplication(["view5 pane scroll tests"])


def _items(root: QQuickItem):
    yield root
    for child in root.childItems():
        yield from _items(child)


def _named(root: QQuickItem, name: str) -> QQuickItem:
    found = [item for item in _items(root) if item.objectName() == name]
    assert len(found) == 1, f"expected one {name}, got {len(found)}"
    return found[0]


def _controller(tmp_path: Path, visual_count: int) -> StudioController:
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text("Category,Amount,Region\nA,10,North\nA,20,South\nB,50,East\n", encoding="utf-8")
    controller = StudioController(
        _app(), QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    )
    assert controller._commit_import(csv_path, parse_file(csv_path))
    controller._active_page()["visuals"] = []
    for index in range(visual_count):
        controller.add_visual("column", f"Visual {index:02d}", 40, 40 + index * 10, 360, 240)
        controller.add_field_to_well("X-axis", "Category")
        controller.add_field_to_well("Y-axis", "Amount")
    controller.selectVisual("Visual 00")
    controller._dirty = False
    controller.setCurrentView("Report")
    return controller


def _load(controller: StudioController):
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(QML_PATH)))
    assert not component.isError(), "\n".join(e.toString() for e in component.errors())
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None, "\n".join(e.toString() for e in component.errors())
    window.resize(1600, 900)
    window.show()
    _app().processEvents()
    return engine, component, window


def _close(engine, component, window, controller: StudioController) -> None:
    controller._dirty = False
    window.close()
    window.deleteLater()
    component.deleteLater()
    engine.deleteLater()
    _app().processEvents()


def _scroll_to(flick: QQuickItem, y: float) -> None:
    """Move the pane's scroll position, as a wheel or scroll bar drag would."""
    limit = max(0.0, float(flick.property("contentHeight")) - float(flick.property("height")))
    flick.setProperty("contentY", min(y, limit))
    _app().processEvents()


def _click(window, item: QQuickItem, *, local: QPointF | None = None) -> None:
    point = item.mapToScene(local or QPointF(item.width() / 2, item.height() / 2))
    QTest.mouseClick(
        window,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(round(point.x()), round(point.y())),
    )
    _app().processEvents()


def _interaction_modes(root: QQuickItem) -> list[QQuickItem]:
    return [
        item for item in _items(root)
        if item.objectName() == "visualInteractionMode" and item.isVisible()
    ]


def test_last_interaction_box_scrolls_into_view_and_pick_applies(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        root = window.contentItem()
        pane = _named(root, "visualizationsPane")
        flick = _named(root, "visualizationsScroll")
        assert flick.property("contentHeight") > flick.property("height")

        _scroll_to(flick, float(flick.property("contentHeight")))
        assert flick.property("contentY") > 0

        modes = _interaction_modes(root)
        assert len(modes) == 10
        last = modes[-1]
        point = last.mapToItem(window.contentItem(), 0, 0)
        assert 0 <= point.y() and point.y() + last.height() <= window.height(), (
            "last interaction box is not inside the window after scrolling"
        )

        # Offscreen, a synthetic click never reaches a ComboBox (the overlay takes it), so the pick
        # runs through the same function the combo calls when the user chooses a row.
        pick = QQmlExpression(engine.rootContext(), last, "chooseInteraction(1)")
        pick.evaluate()
        assert not pick.hasError(), pick.error().toString()
        _app().processEvents()

        title = next(
            item for item in last.parentItem().childItems()
            if item.objectName() == "visualInteractionTitle"
        )
        picked = [
            entry for entry in controller.activeVisualInteractions
            if entry["title"] == title.property("text")
        ]
        assert picked and picked[0]["mode"] == "highlight"
        assert last.property("currentIndex") == 1
    finally:
        _close(engine, component, window, controller)


def test_pane_does_not_scroll_when_content_fits(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 2)
    engine, component, window = _load(controller)
    try:
        root = window.contentItem()
        pane = _named(root, "visualizationsPane")
        flick = _named(root, "visualizationsScroll")
        assert flick.property("contentHeight") <= flick.property("height")

        def positions() -> list[tuple[float, float]]:
            spots = [
                item for item in _items(pane)
                if item.isVisible() and item.objectName() in ("visualInteractionMode", "visualizationsScroll")
            ]
            return [
                (round(spot.mapToItem(pane, 0, 0).x(), 2), round(spot.mapToItem(pane, 0, 0).y(), 2))
                for spot in spots
            ]

        before = positions()
        _scroll_to(flick, 400.0)
        assert flick.property("contentY") == 0
        assert positions() == before

        scroll_bars = [
            item for item in _items(flick)
            if item.metaObject().className().startswith("ScrollBar")
        ]
        assert scroll_bars, "scroll bar item missing"
        assert all(not bar.isVisible() for bar in scroll_bars)
    finally:
        _close(engine, component, window, controller)


def test_field_drops_onto_well_after_scrolling(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        root = window.contentItem()
        pane = _named(root, "visualizationsPane")
        flick = _named(root, "visualizationsScroll")
        _scroll_to(flick, float(flick.property("contentHeight")))
        _scroll_to(flick, flick.property("contentY") - 120.0)
        assert flick.property("contentY") > 0

        binding = next(
            node["binding"]
            for node in controller.fieldTreeFlatNodes
            if isinstance(node, dict) and node.get("binding") == "Region"
        )
        well = _named(root, "visualFieldDrop_Legend")
        center = well.mapToScene(QPointF(well.width() / 2, well.height() / 2))
        assert 0 <= center.y() <= window.height()

        for code in (
            f'beginFieldDrag("{binding}", "Region", {center.x()}, {center.y()})',
            f'finishFieldDrag("{binding}")',
        ):
            expression = QQmlExpression(engine.rootContext(), window, code)
            expression.evaluate()
            assert not expression.hasError(), expression.error().toString()
        _app().processEvents()

        legend = next(
            well_entry for well_entry in controller.activeVisualWells
            if well_entry.get("name") == "Legend"
        )
        assert "Region" in str(legend)
    finally:
        _close(engine, component, window, controller)


def test_selecting_another_visual_starts_the_pane_at_the_top(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        flick = _named(window.contentItem(), "visualizationsScroll")
        _scroll_to(flick, float(flick.property("contentHeight")))
        assert flick.property("contentY") > 0

        controller.selectVisual("Visual 03")
        _app().processEvents()
        assert flick.property("contentY") == 0
    finally:
        _close(engine, component, window, controller)
