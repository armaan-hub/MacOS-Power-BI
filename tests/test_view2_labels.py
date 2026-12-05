"""VIEW2: column category labels keep their own name, cut with an ellipsis to the slot, and never overlap.

Invented data only. Offscreen QQuickView on the real ChartCard.qml. Labels are checked through the recorded strings
(lastDrawnAxisLabels) and measured widths; no git history is used.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Q_ARG, Q_RETURN_ARG, QMetaObject, QObject, Qt, QUrl
from PySide6.QtGui import QFont, QFontMetricsF, QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtWidgets import QApplication

REPO = Path(__file__).resolve().parents[1]
CHART_QML = REPO / "analytics_studio" / "qml" / "ChartCard.qml"
ELLIPSIS = "…"
GAP = 7
NAMES = ["Abu Dhabi", "Dubai", "Ras Al Khaimah", "Sharjah", "Ajman", "Fujairah", "Umm Al Quwain", "Al Ain"]
VALUES = [40.0, 25.0, 18.0, 12.0, 9.0, 7.0, 5.0, 3.0]


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["view2 labels"])


def _measure(text: str) -> float:
    font = QFont("sans-serif")
    font.setPixelSize(10)
    return QFontMetricsF(font).horizontalAdvance(text)


def _settle(view: QQuickView, root: QObject) -> None:
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            QMetaObject.invokeMethod(child, "requestPaint")
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)


def _drawn(root: QObject) -> list[str]:
    value = root.property("lastDrawnAxisLabels")
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    return [str(text) for text in list(value or [])]


def _render(app, chart_type: str, names: list[str], values: list[float], width: int, height: int = 300):
    view = QQuickView(QUrl.fromLocalFile(str(CHART_QML)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(width, height)
    root = view.rootObject()
    assert root is not None, [str(e.toString()) for e in view.errors()]
    series = [{"label": name, "value": value} for name, value in zip(names, values)]
    props = {
        "width": float(width), "height": float(height), "chartType": chart_type, "series": series,
        "visualName": "View2Chart", "filterOnCategory": True, "showLegend": False,
        "showDataLabels": False, "showXAxis": True, "showYAxis": True,
        "categoryLabel": "Emirate", "seriesLabel": "Value",
    }
    for key, value in props.items():
        root.setProperty(key, value)
    view.show()
    _settle(view, root)
    return view, root


def _fitted_to(drawn_text: str, name: str) -> bool:
    if drawn_text == name:
        return True
    return drawn_text.endswith(ELLIPSIS) and name.startswith(drawn_text[:-1]) and drawn_text != ELLIPSIS


def test_every_category_keeps_its_own_label_when_slots_allow(app):
    view, root = _render(app, "column", NAMES, VALUES, width=520)
    try:
        drawn = _drawn(root)
        # One label per category, in category order, each under its own bar.
        assert len(drawn) == len(NAMES), drawn
        for text, name in zip(drawn, NAMES):
            assert _fitted_to(text, name), (text, name)
    finally:
        view.close()


def test_long_names_are_cut_with_an_ellipsis_and_never_overlap(app):
    view, root = _render(app, "column", NAMES, VALUES, width=420)
    try:
        drawn = _drawn(root)
        assert len(drawn) == len(NAMES), drawn
        canvas = next(c for c in root.findChildren(QQuickItem) if c.objectName() == "chartCanvas_View2Chart")
        # The plot is narrower than the canvas, so a label that fits one canvas slot less the gap cannot overlap.
        slot = float(canvas.width()) / len(NAMES) - GAP
        for text, name in zip(drawn, NAMES):
            assert _fitted_to(text, name), (text, name)
            assert _measure(text) <= slot, (text, slot)
        ras = drawn[NAMES.index("Ras Al Khaimah")]
        assert ras != "" and (ras == "Ras Al Khaimah" or ras.endswith(ELLIPSIS)), ras
    finally:
        view.close()


def test_narrow_chart_thins_labels_evenly_and_keeps_their_names(app):
    names = [f"Emirate {i:02d} name" for i in range(12)]
    values = [10.0 + i for i in range(12)]
    view, root = _render(app, "column", names, values, width=190)
    try:
        drawn = _drawn(root)
        assert 1 <= len(drawn) < len(names), drawn
        indexes = [names.index(next(n for n in names if _fitted_to(text, n))) for text in drawn]
        strides = {b - a for a, b in zip(indexes, indexes[1:])}
        assert len(strides) <= 1, indexes  # evenly spaced
        for text, index in zip(drawn, indexes):
            assert _fitted_to(text, names[index]), (text, names[index])
    finally:
        view.close()


def test_line_chart_date_axis_is_unchanged_by_the_category_rule(app):
    dates = [f"2026-01-{day:02d}" for day in range(1, 13)]
    view, root = _render(app, "line", dates, [float(i) for i in range(12)], width=420)
    try:
        drawn = _drawn(root)
        assert len(drawn) >= 1
        assert all(text for text in drawn)
    finally:
        view.close()


# ---- VIEW2 part 1: filter pane text stays inside its controls and the pane --------------------------------------------

WIDE_CSV = (
    "Order Date,Sales Region Name With A Very Long Column Header,Revenue,Product\n"
    "2026-08-01,East Coast Metropolitan Region,10,Widget Alpha\n"
    "2026-08-02,East Coast Metropolitan Region,20,Widget Beta\n"
    "2026-08-03,West,5,Gadget Gamma\n"
)


def _named(root: QObject, name: str):
    def walk(item):
        if item.property("objectName") == name:
            return item
        for child in item.childItems():
            found = walk(child)
            if found is not None:
                return found
        return None
    return walk(root.contentItem())


def _span(item, window) -> tuple[float, float]:
    from PySide6.QtCore import QPointF
    pos = item.mapToItem(window.contentItem(), QPointF(0, 0))
    return float(pos.x()), float(pos.x()) + float(item.property("width"))


def _texts(item, out):
    if item.isVisible() and item.metaObject().className().startswith(("QQuickText", "QQuickTextInput")):
        if str(item.property("text") or ""):
            out.append(item)
    for child in item.childItems():
        _texts(child, out)
    return out


def _assert_painted_inside_box(text) -> None:
    """A Text paints its elided or wrapped content; a longer text overprints its neighbours, so it must fit its box.
    A TextInput has no paintedWidth, so it must clip (the box shows what fits and nothing outside it)."""
    if text.metaObject().className().startswith("QQuickTextInput"):
        assert bool(text.property("clip")), ("TextInput without clip", str(text.property("text")))
        return
    painted = float(text.property("paintedWidth"))
    assert painted <= float(text.property("width")) + 0.5, (str(text.property("text")), painted, text.property("width"))


def test_filter_pane_text_and_combos_stay_inside_their_controls(app, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtTest import QTest
    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file

    source = tmp_path / "wide.csv"
    source.write_text(WIDE_CSV, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(controller, "_confirm_replace_project", lambda *args, **kwargs: True)  # no modal dialog
    assert controller._commit_import(source, parse_file(source))
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(REPO / "analytics_studio" / "qml" / "Main.qml")))
    assert not component.isError(), [e.toString() for e in component.errors()]
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None
    try:
        window.resize(1600, 900)
        window.show()
        controller.setCurrentView("Report")
        app.processEvents()
        QTest.qWait(100)
        window.setProperty("filtersExpanded", True)
        app.processEvents()
        QTest.qWait(200)
        _named(window, "filterScopeCombo").setProperty("currentIndex", 1)
        index = next(i for i, f in enumerate(controller.pageFilterFields) if "Order Date" in str(f.get("column")))
        _named(window, "pageFilterFieldCombo").setProperty("currentIndex", index)
        app.processEvents()
        QTest.qWait(50)
        _named(window, "pageFilterValueCombo").setProperty("editText", "East Coast Metropolitan Region")
        app.processEvents()
        QTest.qWait(100)

        pane = _named(window, "reportFiltersPane")
        pane_left, pane_right = _span(pane, window)
        texts = _texts(pane, [])
        assert len(texts) > 5
        for text in texts:
            left, right = _span(text, window)
            assert left >= pane_left and right <= pane_right, (str(text.property("text")), left, right, pane_right)
            _assert_painted_inside_box(text)

        for name in ("pageFilterFieldCombo", "pageFilterOperatorCombo", "pageFilterValueCombo", "filterScopeCombo"):
            combo = _named(window, name)
            assert combo is not None, name
            combo_left, combo_right = _span(combo, window)
            for text in _texts(combo, []):
                left, right = _span(text, window)
                assert left >= combo_left - 0.5 and right <= combo_right + 0.5, (name, str(text.property("text")), left, right, combo_right)
                _assert_painted_inside_box(text)
    finally:
        window.hide()  # close() would ask about unsaved changes in a modal dialog
