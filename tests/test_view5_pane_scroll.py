"""Offscreen QML checks: the Visualizations pane scrolls its Build content, so lower controls stay reachable."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QPointingDevice, QWheelEvent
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


def _under(item: QQuickItem, ancestor: QQuickItem) -> bool:
    parent = item.parentItem()
    while parent is not None:
        if parent is ancestor:
            return True
        parent = parent.parentItem()
    return False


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


def _load(controller: StudioController, width: int = 1600, height: int = 900):
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(QML_PATH)))
    assert not component.isError(), "\n".join(e.toString() for e in component.errors())
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None, "\n".join(e.toString() for e in component.errors())
    window.setProperty("dataPaneExpanded", True)
    window.resize(width, height)
    window.show()
    QTest.qWaitForWindowExposed(window)
    _app().processEvents()
    return engine, component, window


def _close(engine, component, window, controller: StudioController) -> None:
    controller._dirty = False
    window.close()
    window.deleteLater()
    component.deleteLater()
    engine.deleteLater()
    _app().processEvents()


def _settle(flick: QQuickItem) -> None:
    """Let the Flickable wheel animation finish (bounded)."""
    last = None
    for _ in range(100):
        QTest.qWait(20)
        value = flick.property("contentY")
        if value == last:
            return
        last = value


def _wheel(window, scene_point: QPointF, dy: int) -> None:
    event = QWheelEvent(
        scene_point,
        scene_point,
        QPoint(0, 0),
        QPoint(0, dy),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
        Qt.MouseEventSource.MouseEventNotSynthesized,
        QPointingDevice.primaryPointingDevice(),
    )
    QApplication.sendEvent(window, event)
    _app().processEvents()


def _wheel_pane(window, pane: QQuickItem, dy: int) -> None:
    _wheel(window, pane.mapToScene(QPointF(pane.width() / 2, 200)), dy)


def _scroll_to_bottom(window, pane: QQuickItem, flick: QQuickItem) -> None:
    for _ in range(300):
        before = flick.property("contentY")
        _wheel_pane(window, pane, -120)
        _settle(flick)
        if flick.property("contentY") == before:
            return
    raise AssertionError("wheel did not reach the bottom of the pane")


def _click(window, item: QQuickItem) -> None:
    point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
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


def _drag_field(window, root: QQuickItem, binding: str, target: QPointF) -> None:
    """Press on a Data pane field, move in steps, release at target (scene coordinates)."""
    source = _named(root, "reportFieldName_" + binding)
    start = source.mapToScene(QPointF(source.width() / 2, source.height() / 2))
    QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(round(start.x()), round(start.y())))
    for step in range(1, 9):
        frac = step / 8
        QTest.mouseMove(window, QPoint(
            round(start.x() + (target.x() - start.x()) * frac),
            round(start.y() + (target.y() - start.y()) * frac),
        ))
        QTest.qWait(10)
    QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                       QPoint(round(target.x()), round(target.y())))
    _app().processEvents()


def test_last_interaction_box_scrolls_into_view_and_pick_applies(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        root = window.contentItem()
        pane = _named(root, "visualizationsPane")
        flick = _named(root, "visualizationsScroll")
        assert flick.property("contentHeight") > flick.property("height")

        _scroll_to_bottom(window, pane, flick)
        assert flick.property("contentY") > 0

        modes = _interaction_modes(root)
        assert len(modes) == 10
        last = modes[-1]
        point = last.mapToItem(root, 0, 0)
        assert 0 <= point.y() and point.y() + last.height() <= window.height(), (
            "last interaction box is not inside the window after scrolling"
        )

        # A real press lands on the scrolled combo (pressed is set). Offscreen the ComboBox popup does
        # not open from synthetic events, so the pick runs the function the combo calls when a row is chosen.
        center = last.mapToScene(QPointF(last.width() / 2, last.height() / 2))
        QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(round(center.x()), round(center.y())))
        _app().processEvents()
        assert last.property("pressed"), "real press did not reach the scrolled interaction box"
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           QPoint(round(center.x()), round(center.y())))
        _app().processEvents()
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
                if item.isVisible()
                and item.objectName() in ("visualInteractionMode", "visualizationsScroll", "visualTab_build")
            ]
            return [
                (round(spot.mapToItem(pane, 0, 0).x(), 2), round(spot.mapToItem(pane, 0, 0).y(), 2))
                for spot in spots
            ]

        before = positions()
        _wheel_pane(window, pane, -120)
        _settle(flick)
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


def test_tab_row_stays_fixed_while_content_scrolls(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        root = window.contentItem()
        pane = _named(root, "visualizationsPane")
        flick = _named(root, "visualizationsScroll")
        tab = _named(root, "visualTab_build")
        before = tab.mapToItem(pane, 0, 0).y()
        _scroll_to_bottom(window, pane, flick)
        assert tab.mapToItem(pane, 0, 0).y() == before
    finally:
        _close(engine, component, window, controller)


def test_selecting_another_visual_starts_the_pane_at_the_top(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        pane = _named(window.contentItem(), "visualizationsPane")
        flick = _named(window.contentItem(), "visualizationsScroll")
        _scroll_to_bottom(window, pane, flick)
        assert flick.property("contentY") > 0

        controller.selectVisual("Visual 03")
        _app().processEvents()
        assert flick.property("contentY") == 0
    finally:
        _close(engine, component, window, controller)


def test_first_state_change_keeps_scroll_when_a_visual_is_already_selected(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        pane = _named(window.contentItem(), "visualizationsPane")
        flick = _named(window.contentItem(), "visualizationsScroll")
        _scroll_to_bottom(window, pane, flick)
        scrolled = flick.property("contentY")
        assert scrolled > 0

        controller.setCurrentView("Report")
        _app().processEvents()
        assert flick.property("contentY") == scrolled
    finally:
        _close(engine, component, window, controller)


def test_left_drag_on_empty_pane_space_does_not_pan(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        root = window.contentItem()
        pane = _named(root, "visualizationsPane")
        flick = _named(root, "visualizationsScroll")
        start = pane.mapToScene(QPointF(pane.width() / 2, 300))
        QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(round(start.x()), round(start.y())))
        for step in range(1, 11):
            QTest.mouseMove(window, QPoint(round(start.x()), round(start.y() - step * 12)))
            QTest.qWait(10)
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           QPoint(round(start.x()), round(start.y() - 120)))
        _settle(flick)
        assert flick.property("contentY") == 0
    finally:
        _close(engine, component, window, controller)


def test_field_drops_onto_well_after_scrolling(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        root = window.contentItem()
        pane = _named(root, "visualizationsPane")
        flick = _named(root, "visualizationsScroll")
        _scroll_to_bottom(window, pane, flick)
        _wheel_pane(window, pane, 120)
        _settle(flick)
        assert flick.property("contentY") > 0

        well = _named(root, "visualFieldDrop_Legend")
        center = well.mapToScene(QPointF(well.width() / 2, well.height() / 2))
        assert 0 <= center.y() <= window.height()
        _drag_field(window, root, "Region", center)

        legend = next(
            well_entry for well_entry in controller.activeVisualWells
            if well_entry.get("name") == "Legend"
        )
        assert "Region" in str(legend)
    finally:
        _close(engine, component, window, controller)


def test_drop_above_scrolled_pane_is_refused(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    controller.add_field_to_well("Legend", "Category")
    engine, component, window = _load(controller, 1280, 650)
    try:
        root = window.contentItem()
        pane = _named(root, "visualizationsPane")
        flick = _named(root, "visualizationsScroll")
        _scroll_to_bottom(window, pane, flick)
        before = str(next(e for e in controller.activeVisualWells if e.get("name") == "Legend"))

        # The Legend well has scrolled above the Build content but its own rectangle still sits in the
        # pane header area. Releasing on it must not add the field.
        well = _named(root, "visualFieldDrop_Legend")
        well_center = well.mapToScene(QPointF(well.width() / 2, well.height() / 2))
        flick_top = flick.mapToScene(QPointF(0, 0)).y()
        assert well_center.y() < flick_top, "the Legend well should be scrolled above the pane body"
        _drag_field(window, root, "Region", well_center)

        after = str(next(e for e in controller.activeVisualWells if e.get("name") == "Legend"))
        assert "Region" not in after
        assert after == before
    finally:
        _close(engine, component, window, controller)


def test_scroll_bar_drag_still_scrolls_the_pane(tmp_path: Path) -> None:
    controller = _controller(tmp_path, 11)
    engine, component, window = _load(controller)
    try:
        root = window.contentItem()
        flick = _named(root, "visualizationsScroll")
        bar = next(
            item for item in _items(flick)
            if item.metaObject().className().startswith("ScrollBar") and item.isVisible()
        )
        handle = bar.property("contentItem")
        center = handle.mapToScene(QPointF(handle.width() / 2, handle.height() / 2))
        QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(round(center.x()), round(center.y())))
        for step in range(1, 9):
            QTest.mouseMove(window, QPoint(round(center.x()), round(center.y() + step * 10)))
            QTest.qWait(10)
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           QPoint(round(center.x()), round(center.y() + 80)))
        _settle(flick)
        assert flick.property("contentY") > 0
    finally:
        _close(engine, component, window, controller)


def test_gallery_sits_right_under_tab_row_with_and_without_visuals(tmp_path: Path) -> None:
    gaps = []
    tab_tops = []
    for count in (0, 1, 2, 11):
        folder = tmp_path / str(count)
        folder.mkdir()
        controller = _controller(folder, count)
        engine, component, window = _load(controller, 1600, 1000)
        try:
            root = window.contentItem()
            tab = _named(root, "visualTab_build")
            tile = _named(root, "visualTypeTile_bar")
            tab_top = tab.mapToItem(root, 0, 0).y()
            tab_tops.append(tab_top)
            gaps.append(tile.mapToItem(root, 0, 0).y() - (tab_top + tab.height()))
        finally:
            _close(engine, component, window, controller)

    assert max(gaps) - min(gaps) <= 1, f"gap between tab row and gallery changes: {gaps}"
    assert 0 <= max(gaps) <= 20, f"blank band between tab row and gallery: {gaps}"
    assert max(tab_tops) - min(tab_tops) <= 1, f"tab row moves with the content: {tab_tops}"


def test_header_separator_does_not_cross_the_pane_title(tmp_path: Path) -> None:
    for count in (0, 2):
        folder = tmp_path / str(count)
        folder.mkdir()
        controller = _controller(folder, count)
        engine, component, window = _load(controller)
        try:
            pane = _named(window.contentItem(), "visualizationsPane")
            title = next(
                item for item in _items(pane)
                if item.property("text") == "Visualizations" and item.isVisible() and item.rotation() == 0
            )
            header = title.parentItem()
            rows = header.parentItem().childItems()
            separator = rows[rows.index(header) + 1]
            assert separator.height() == 1
            # The title has no descenders, so its drawn text ends at the baseline, not at the item's box.
            baseline = title.mapToScene(QPointF(0, title.property("baselineOffset"))).y()
            line = separator.mapToScene(QPointF(0, 0)).y()
            assert line >= baseline + 1, f"separator at {line} crosses the title (baseline {baseline})"
        finally:
            _close(engine, component, window, controller)
