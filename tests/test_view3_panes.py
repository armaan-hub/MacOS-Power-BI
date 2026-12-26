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


def _mapped_box(item: QQuickItem, root: QQuickItem) -> tuple[float, float, float, float]:
    origin = item.mapToItem(root, QPointF(0, 0))
    return origin.x(), origin.y(), origin.x() + item.width(), origin.y() + item.height()


def _elide_mode(item: QQuickItem) -> str:
    """Return "middle" or "right" from the item's own QML elide value."""
    from PySide6.QtQml import QQmlEngine, QQmlExpression

    context = QQmlEngine.contextForObject(item)
    expression = QQmlExpression(context, item, "elide === Text.ElideMiddle")
    value, _ok = expression.evaluate()  # PySide returns (value, ok)
    assert not expression.hasError(), "Could not read the elide mode."
    return "middle" if value is True else "right"


def _elided(item: QQuickItem) -> str:
    from PySide6.QtGui import QFontMetrics

    mode = Qt.TextElideMode.ElideMiddle if _elide_mode(item) == "middle" else Qt.TextElideMode.ElideRight
    return QFontMetrics(item.property("font")).elidedText(
        item.property("text"), mode, round(item.width())
    )


def test_ten_interaction_targets_keep_mode_boxes_inside_window(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller._active_page()["visuals"] = []
    for index in range(11):
        controller.add_visual(
            "bar", f"Net Sales Region Breakdown Chart Number {index:02d}", 40, 40 + index, 300, 200
        )
    controller.selectVisual("Net Sales Region Breakdown Chart Number 00")
    controller.setCurrentView("Report")
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    root = window.contentItem()
    titles = _all_named(root, "visualInteractionTitle")
    modes = _all_named(root, "visualInteractionMode")
    assert len(titles) == 10 and len(modes) == 10
    # UX20.B3 OI-324: the name is on its own line, so the rows are taller than before; all ten must
    # still be reachable by scrolling the pane.
    flick = _all_named(root, "visualizationsScroll")[0]
    for mode in modes:
        offset = mode.mapToItem(flick, QPointF(0, 0)).y() + flick.property("contentY")
        end = max(0.0, flick.property("contentHeight") - flick.property("height"))
        flick.setProperty("contentY", min(end, max(0.0, offset - 40)))
        _app().processEvents()
        _, top, right, bottom = _mapped_box(mode, root)
        _, view_top, _, view_bottom = _mapped_box(flick, root)
        assert view_top <= top and bottom <= view_bottom and right <= window.width(), (top, bottom)
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_highlight_mode_text_is_not_cut_and_title_is_middle_elided(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller._active_page()["visuals"] = []
    title = "Net Sales Region Breakdown Chart Number Zero Long Title"
    controller.add_visual("column", "Net Margin Ratio Target Chart", 40, 40, 300, 200)
    controller.add_visual("bar", title, 420, 40, 300, 200)
    controller.selectVisual("Net Margin Ratio Target Chart")
    controller.setCurrentView("Report")
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    root = window.contentItem()
    title_items = _all_named(root, "visualInteractionTitle")
    mode_items = _all_named(root, "visualInteractionMode")
    assert title_items and mode_items
    mode = mode_items[0]
    mode.setProperty("currentIndex", 1)  # Highlight, the longest mode label
    _app().processEvents()
    from PySide6.QtGui import QFontMetrics

    shown = mode.property("contentItem")  # the text field that draws the mode label
    assert shown is not None
    highlight = QFontMetrics(shown.property("font")).horizontalAdvance("Highlight")
    # The text item draws inside its own padding, so only the remaining width shows the word.
    room = shown.width() - shown.property("leftPadding") - shown.property("rightPadding")
    assert highlight <= room, f"Highlight needs {highlight}px, text area is {room}px."
    # Title: full text kept for the tooltip, cut in the middle so the end of the name survives.
    title_item = title_items[0]
    # UX20.B3 OI-324: two lines over the pane width, then cut in the middle; the drop-down stands under it.
    shown_title = title_item.property("text")
    assert title_item.property("lineCount") <= 2
    assert "\u2026" in shown_title and shown_title.endswith("Title"), shown_title
    _, _, _, title_bottom = _mapped_box(title_item, root)
    _, mode_top, _, _ = _mapped_box(mode, root)
    assert title_bottom <= mode_top, "The mode box is not under the name."
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_well_rows_tell_a_measure_from_a_column_with_the_same_name(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    regions = tmp_path / "Regions.csv"
    regions.write_text("Region,Net Sales Total\nNorth,1\n", encoding="utf-8")
    from analytics_studio.file_import import parse_file

    assert controller._commit_import(regions, parse_file(regions))
    controller.expandAllTables()
    controller.add_visual("table", "Totals", 40, 40, 360, 240)
    controller.selectVisual("Totals")
    column = next(
        node["binding"]
        for node in controller.fieldTreeFlatNodes
        if isinstance(node, dict) and node.get("binding") == "Net Sales Total"
    )
    measure = _binding_for(controller, "Net Sales Total")
    assert column != measure
    controller.add_field_to_well("Fields", column)
    controller.add_field_to_well("Fields", measure)
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    root = window.contentItem()
    texts = sorted(str(item.property("text")) for item in _all_named(root, "visualWellField"))
    # The column keeps its label exactly as visualFieldLabel gives it; the measure reads "fx ...".
    assert "Regions · Net Sales Total" in texts and "fx Net Sales Total" in texts, texts
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_other_table_column_keeps_table_name_in_data_view(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    regions = tmp_path / "Regions.csv"
    regions.write_text("Region,Net Sales Total\nNorth,1\n", encoding="utf-8")
    from analytics_studio.file_import import parse_file

    assert controller._commit_import(regions, parse_file(regions))
    controller.expandAllTables()
    controller.setCurrentView("Data")
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    root = window.contentItem()
    amount = _named(root, "dataFieldName_Amount")
    assert amount is not None
    assert amount.property("text") == "Sales · Amount"
    region = _named(root, "dataFieldName_Region")
    assert region is not None and region.property("text") == "Region"
    measure = _named(root, "dataFieldName_" + _binding_for(controller, "Net Sales Total"))
    assert measure is not None
    assert measure.property("text") == "Net Sales Total"
    controller._dirty = False
    component.deleteLater()
    window.close()


def test_measure_rows_elide_by_view_and_stay_different(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    # Report Data pane: names that differ at the end need middle elision.
    quarter_one = "Net Sales Forecast Adjusted For Seasonal Variance Quarter One"
    quarter_two = "Net Sales Forecast Adjusted For Seasonal Variance Quarter Two"
    # Data view: names that differ near the start need right elision.
    last_year = "Avg Order LY Gross Amount"
    prior_year = "Avg Order PY Gross Amount"
    for name in (quarter_one, quarter_two, last_year, prior_year):
        assert controller.create_measure(name, "SUM(Sales[Amount])")
    controller.expandAllTables()
    cases = (
        ("Data", "dataFieldName_", "right", (last_year, prior_year)),
        ("Report", "reportFieldName_", "middle", (quarter_one, quarter_two)),
    )
    for view, prefix, mode, names in cases:
        controller.setCurrentView(view)
        _engine, component, window = _load_main(controller)
        _app().processEvents()
        root = window.contentItem()
        drawn = []
        for name in names:
            item = _named(root, prefix + _binding_for(controller, name))
            assert item is not None, f"{view} row for {name!r} has no drawn name."
            assert _elide_mode(item) == mode, f"{view} measure row is not {mode}-elided."
            drawn.append(_elided(item))
        assert drawn[0] != drawn[1], f"{view} rows draw the same text: {drawn}"
        if view == "Report":
            # Middle elision keeps the distinguishing end of each name.
            assert drawn[0].endswith("One") and drawn[1].endswith("Two"), drawn
        controller._dirty = False
        component.deleteLater()
        window.close()


def _qml(item: QQuickItem, source: str):
    """Evaluate QML in the item's scope (PySide cannot hand a Popup object to Python)."""
    from PySide6.QtQml import QQmlExpression

    expression = QQmlExpression(QQmlEngine.contextForObject(item), item, source)
    value, _ok = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return value


def test_open_mode_list_shows_highlight_whole_inside_window(tmp_path: Path) -> None:
    from PySide6.QtGui import QFont

    controller = _controller(tmp_path)
    controller._active_page()["visuals"] = []
    controller.add_visual("column", "Net Margin Ratio Target Chart", 40, 40, 300, 200)
    controller.add_visual("bar", "Net Sales Region Breakdown Chart", 420, 40, 300, 200)
    controller.selectVisual("Net Margin Ratio Target Chart")
    controller.setCurrentView("Report")
    _engine, component, window = _load_main(controller)
    _app().processEvents()
    root = window.contentItem()
    mode = _all_named(root, "visualInteractionMode")[0]
    # Index 1 draws Highlight bold as the current item; index 0 draws it in the normal weight.
    for current in (1, 0):
        mode.setProperty("currentIndex", current)
        _app().processEvents()
        _click(window, mode)
        assert _qml(mode, "popup.opened") is True, "The mode list did not open."
        # The closed box draws its mode in a TextField, which has no "truncated"; this is the list row.
        labels = [
            item for item in _items(root)
            if item.property("text") == "Highlight" and item.property("truncated") is not None
        ]
        assert len(labels) == 1, "Highlight is not drawn once in the open list."
        label = labels[0]
        weight = label.property("font").weight()
        assert (weight > QFont.Weight.Normal) == (current == 1), "The current item should be the bold one."
        assert label.property("truncated") is False, f"Highlight is cut in the open list (current={current})."
        left = _qml(mode, "popup.contentItem.mapToItem(null, 0, 0).x")
        top = _qml(mode, "popup.contentItem.mapToItem(null, 0, 0).y")
        right = left + _qml(mode, "popup.contentItem.width")
        bottom = top + _qml(mode, "popup.contentItem.height")
        assert left >= 0 and top >= 0 and right <= window.width() and bottom <= window.height(), (
            f"The open list leaves the window: {(left, top, right, bottom)}"
        )
        _qml(mode, "popup.close()")
        _app().processEvents()
    controller._dirty = False
    component.deleteLater()
    window.close()

