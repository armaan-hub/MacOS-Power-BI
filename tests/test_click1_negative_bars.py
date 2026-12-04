"""CLICK1: a click selects the category whose drawn bar (or row) was clicked, with mixed, negative and positive data.

Invented data only. Real mouse clicks (QTest) on an offscreen QQuickView. The paint geometry is written out here from
the padding rules, not read back from the QML functions, so a test fails when paint and click disagree.
Bar charts: a click anywhere in a category's row across the plot width selects it. Column, combo, line and area
charts: a click inside the plot selects the category slot under it (x only), using the paint's padding.
"""
from __future__ import annotations

import math
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Q_ARG, Q_RETURN_ARG, QMetaObject, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

QML_FILE = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "ChartCard.qml"
WIDTH, HEIGHT = 420, 300
LABELS = ["North", "South", "East", "West"]
DATA = {
    "mixed": [-30.0, 12.0, -8.0, -20.0],
    "negative": [-30.0, -12.0, -8.0, -20.0],
    "positive": [30.0, 12.0, 8.0, 20.0],
    "zero-tiny": [0.0, 12.0, -0.1, -20.0],
}
CHARTS = ["bar", "column", "lineClusteredColumn", "line", "area"]
# (show X axis, show Y axis)
AXES = [(True, True), (False, True), (True, False), (False, False)]
AXES_IDS = ["both-shown", "x-hidden", "y-hidden", "both-hidden"]


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["click1 negative bars tests"])


def _settle(view: QQuickView, root: QObject) -> None:
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            QMetaObject.invokeMethod(child, "requestPaint")
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)
    view.grabWindow()


def _invoke(root: QObject, name: str, *args):
    qargs = [Q_ARG("QVariant", a) for a in args]
    res = QMetaObject.invokeMethod(root, name, Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"), *qargs)
    return res.toVariant() if hasattr(res, "toVariant") else res


def _open(chart_type: str, sign: str, axes: tuple[bool, bool], formatted: bool, rows=None):
    if rows is None:
        values = DATA[sign]
        rows = list(zip(LABELS, values))
    values = [value for _, value in rows]
    series = [
        {"label": name, "value": value, **({"text": f"{value:,.2f}"} if formatted else {})}
        for name, value in rows
    ]
    props = {
        "width": float(WIDTH), "height": float(HEIGHT), "chartType": chart_type,
        "showDataLabels": True, "showXAxis": axes[0], "showYAxis": axes[1],
        "visualName": "Click1Chart", "filterOnCategory": True, "series": series,
    }
    if chart_type == "lineClusteredColumn":
        props["lineSeries"] = [{"label": name, "value": -value / 2} for name, value in zip(LABELS, values)]
    view = QQuickView(QUrl.fromLocalFile(str(QML_FILE)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(WIDTH, HEIGHT)
    root = view.rootObject()
    assert root is not None, [str(e.toString()) for e in view.errors()]
    for key, value in props.items():
        root.setProperty(key, value)
    view.show()
    _settle(view, root)
    canvas = next(c for c in root.findChildren(QQuickItem) if c.objectName() == "chartCanvas_Click1Chart")
    return view, root, canvas, series


def _clicked(root: QObject) -> list[str]:
    seen: list[str] = []
    QObject.connect(root, "2categoryRequested(QString)", lambda name: seen.append(str(name)))
    return seen


def _local(canvas: QQuickItem, x: float, y: float) -> tuple[float, float]:
    """Canvas-local position the click really reaches: the window pixel is whole, the canvas origin may not be."""
    origin = canvas.mapToScene(QPointF(0, 0))
    return round(origin.x() + x) - origin.x(), round(origin.y() + y) - origin.y()


def _click(view: QQuickView, canvas: QQuickItem, x: float, y: float) -> None:
    origin = canvas.mapToScene(QPointF(0, 0))
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(round(origin.x() + x), round(origin.y() + y)))
    QGuiApplication.processEvents()


def _plot(chart_type: str, root: QObject, canvas: QQuickItem, series, axes: tuple[bool, bool]):
    """Plot rectangle as the paint draws it: left 38 or 8 (Y axis), top 20 (labels), bottom 25 or 8 (X axis)."""
    width, height = int(canvas.width()), int(canvas.height())
    left = 38 if axes[1] else 8
    top = 20
    bottom = 25 if axes[0] else 8
    right = float(_invoke(root, "barPadRight", series, width)) if chart_type == "bar" else 8
    return left, top, width - left - right, height - top - bottom


def _expect(view, canvas, clicked, x, y, expected) -> None:
    before = len(clicked)
    _click(view, canvas, x, y)
    got = clicked[before:]
    assert got == expected, f"click at ({x:.1f}, {y:.1f}) gave {got}, expected {expected}"


def _bar_extents(root: QObject, series, left: float, plot_w: float) -> list[tuple[float, float]]:
    """Painted extent of each bar along the value axis: zero line to bar end, 6 px minimum around a narrower bar."""
    ticks = [float(t) for t in _invoke(root, "computeValueTicks", "bar", series, [])]
    tick_min, tick_max = ticks[0], ticks[-1]
    span = tick_max - tick_min if tick_max - tick_min > 0 else 1.0
    zero = left + plot_w * (-tick_min / span)
    extents = []
    for row in series:
        end = zero + plot_w * float(row["value"]) / span
        start, stop = min(zero, end), max(zero, end)
        if stop - start < 6:
            middle = (start + stop) / 2
            start, stop = middle - 3, middle + 3
        extents.append((start, stop))
    return extents


def _check_outside(view, canvas, clicked, left, top, plot_w, plot_h) -> None:
    for x, y in [(left - 4, top + plot_h / 2), (left + plot_w / 2, top - 3),
                 (left + plot_w / 2, top + plot_h + 3), (left + plot_w + 3, top + plot_h / 2)]:
        _expect(view, canvas, clicked, x, y, [])


@pytest.mark.parametrize("formatted", [False, True], ids=["raw", "formatted"])
@pytest.mark.parametrize("axes", AXES, ids=AXES_IDS)
@pytest.mark.parametrize("sign", list(DATA))
@pytest.mark.parametrize("chart_type", CHARTS)
def test_clicks_select_the_category_whose_drawn_bar_or_row_was_clicked(
        app, chart_type: str, sign: str, axes: tuple[bool, bool], formatted: bool) -> None:
    view, root, canvas, series = _open(chart_type, sign, axes, formatted)
    try:
        clicked = _clicked(root)
        left, top, plot_w, plot_h = _plot(chart_type, root, canvas, series, axes)
        count = len(series)
        step_y = plot_h / count
        step_x = plot_w / count
        if chart_type == "bar":
            extents = _bar_extents(root, series, left, plot_w)
            for i, row in enumerate(series):
                start, stop = extents[i]
                for fraction_y in (0.1, 0.5, 0.9):
                    y = top + step_y * (i + fraction_y)
                    for fraction_x in (0.25, 0.5, 0.75):
                        _expect(view, canvas, clicked, start + (stop - start) * fraction_x, y, [row["label"]])
                    _expect(view, canvas, clicked, stop + 4, y, [])  # just past the bar end
                    _expect(view, canvas, clicked, start - 4, y, [])  # just before the zero line / bar start
            for k in range(17):  # a grid across the whole plot width, one row at a time
                x = round(left + plot_w * k / 16)
                for i, row in enumerate(series):
                    start, stop = extents[i]
                    expected = [row["label"]] if start <= x <= stop and x < left + plot_w else []  # plot edge is exclusive
                    _expect(view, canvas, clicked, x, top + step_y * (i + 0.5), expected)
            _check_outside(view, canvas, clicked, left, top, plot_w, plot_h)
        else:
            for i, row in enumerate(series):
                centre = left + step_x * (i + 0.5)
                for dx in (-0.2 * step_x, 0.0, 0.2 * step_x):
                    for y in (top + 2, top + plot_h / 2, top + plot_h - 2):
                        _expect(view, canvas, clicked, centre + dx, y, [row["label"]])
            _check_outside(view, canvas, clicked, left, top, plot_w, plot_h)
    finally:
        view.close()


@pytest.mark.parametrize("chart_type", ["column", "line", "area", "lineClusteredColumn"])
def test_with_data_labels_the_top_of_the_tallest_column_is_clickable_and_the_margin_above_the_plot_is_not(
        app, chart_type: str) -> None:
    view, root, canvas, series = _open(chart_type, "positive", (True, True), False)
    try:
        clicked = _clicked(root)
        left, top, plot_w, plot_h = _plot(chart_type, root, canvas, series, (True, True))
        ticks = [float(t) for t in _invoke(root, "computeValueTicks", chart_type, series, root.property("lineSeries"))]
        tick_min, tick_max = ticks[0], ticks[-1]
        tallest = max(range(len(series)), key=lambda i: series[i]["value"])  # North, value 30
        column_top = top + plot_h * (tick_max - series[tallest]["value"]) / (tick_max - tick_min)
        centre = left + plot_w / len(series) * (tallest + 0.5)
        _expect(view, canvas, clicked, round(centre), round(column_top) + 1, [series[tallest]["label"]])
        _expect(view, canvas, clicked, round(centre), round(top) - 2, [])  # just above the plot, in the label band
    finally:
        view.close()


DENSE_ROWS = 200


def _dense_rows(sign: str) -> list[tuple[str, float]]:
    offsets = [((i * 37) % 61) for i in range(DENSE_ROWS)]  # invented, deterministic
    if sign == "mixed":
        return [(f"R{i:03d}", offsets[i] - 30.0) for i in range(DENSE_ROWS)]
    return [(f"R{i:03d}", offsets[i] + 1.0) for i in range(DENSE_ROWS)]


@pytest.mark.parametrize("sign", ["mixed", "positive"])
def test_dense_bars_each_painted_pixel_selects_the_bar_painted_there(app, sign: str) -> None:
    rows = _dense_rows(sign)
    view, root, canvas, series = _open("bar", sign, (True, True), False, rows=rows)
    try:
        clicked = _clicked(root)
        left, top, plot_w, plot_h = _plot("bar", root, canvas, series, (True, True))
        ticks = [float(t) for t in _invoke(root, "computeValueTicks", "bar", series, [])]
        tick_min, tick_max = ticks[0], ticks[-1]
        span = tick_max - tick_min if tick_max - tick_min > 0 else 1.0
        zero = left + plot_w * (-tick_min / span)
        step = plot_h / len(rows)
        bar_h = max(3.0, step * 0.58)
        rects = []  # painted rectangle of every bar: x, width, top, height
        for i, (_, value) in enumerate(rows):
            bar_w = plot_w * value / span
            rects.append((min(zero, zero + bar_w), abs(bar_w), top + i * step + step * 0.2, bar_h))

        def containing(px: float, py: float) -> list[int]:
            return [j for j, (x0, w, y0, h) in enumerate(rects) if x0 <= px < x0 + w and y0 <= py < y0 + h]  # fillRect

        checked = 0
        for i, (x0, w, y0, h) in enumerate(rects):
            if w < 2:
                continue
            for fraction_x in (0.25, 0.5, 0.75):
                px, py = _local(canvas, x0 + w * fraction_x, y0 + h / 2)
                hits = containing(px, py)
                assert hits, f"bar {i} sample ({px}, {py}) lies in no painted rectangle"
                _expect(view, canvas, clicked, px, py, [rows[max(hits)][0]])
                checked += 1
        assert checked >= 300, checked

        # a clearly blank point: inside the plot, in no painted bar, and outside every row's 6 px fallback area
        def fallback(px: float, py: float) -> bool:
            k = math.floor((py - top) / step)
            if not 0 <= k < len(rows):
                return False
            x0, w, _, _ = rects[k]
            start, end = (x0, x0 + w) if w >= 6 else ((x0 + w / 2) - 3, (x0 + w / 2) + 3)
            return start <= px <= end

        blank = None
        for py in [top + 0.5 + 0.5 * n for n in range(int(plot_h * 2))]:
            for px in [left + plot_w * k / 40 for k in range(41)]:
                lx, ly = _local(canvas, px, py)
                if not containing(lx, ly) and not fallback(lx, ly):
                    blank = (lx, ly)
                    break
            if blank:
                break
        assert blank is not None
        _expect(view, canvas, clicked, blank[0], blank[1], [])
    finally:
        view.close()
