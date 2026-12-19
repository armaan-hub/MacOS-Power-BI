"""VALUE1: chart value labels without a measure format follow the table and card rule.

Invented data only, offscreen Qt. The table and card rule is controller._format_report_number: integers with no
decimals, other numbers with exactly two decimals, half-even rounding on the decimal digits, en-US separators.
A formatted measure (item text) keeps its own label. Scatter ticks never overlap and never leave the canvas.
"""
from __future__ import annotations

import os
import time
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Q_ARG, Q_RETURN_ARG, QMetaObject, QObject, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import _format_report_number

QML_FILE = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "ChartCard.qml"

# (value sent to valueLabel, exact label). String(value) for non-finite values and for abs >= 1e21.
EXACT = [
    (0, "0"),
    (-0.0, "0"),
    (5, "5"),
    (-7, "-7"),
    (999, "999"),
    (1000, "1,000"),
    (1234567, "1,234,567"),
    (76.92307692307692, "76.92"),
    (1234567.891, "1,234,567.89"),
    (5.5, "5.50"),
    (-1234.5, "-1,234.50"),
    (0.004, "0.00"),
    (-0.004, "0.00"),
    (-0.001, "0.00"),
    (0.30000000000000004, "0.30"),
    (1e20, "100,000,000,000,000,000,000"),
    (1e21, "1e+21"),
    (-1e21, "-1e+21"),
    (1.5e-7, "0.00"),
    (0.125, "0.12"),
    (1.005, "1.00"),
    (1.015, "1.02"),
    (2.675, "2.68"),
    (1234.565, "1,234.56"),
    (0.005, "0.00"),
    (float("inf"), "Infinity"),
]

# Values where the chart must match the table text exactly (the table shows -0.00 for tiny negatives; the chart never does).
PARITY = [0.125, 1.005, 1.015, 2.675, 1234.565, 0.005, 76.92307692307692, 1234567.891, -1234.5, 5.5, 0.1 + 0.2, 1e20, 999, 1000]


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["value1 labels tests"])


def _call(root: QObject, name: str, *args):
    result = QMetaObject.invokeMethod(
        root, name, Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"),
        *[Q_ARG("QVariant", a) for a in args],
    )
    return result.toVariant() if hasattr(result, "toVariant") else result


def _settle(view: QQuickView, root: QObject) -> None:
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            QMetaObject.invokeMethod(child, "requestPaint")
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)
    view.grabWindow()


def _as_list(value) -> list[str]:
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    return [str(x) for x in (value or [])]


def _paint(chart_type: str, props: dict, width: int = 640, height: int = 360):
    view = QQuickView(QUrl.fromLocalFile(str(QML_FILE)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(width, height)
    root = view.rootObject()
    assert root is not None, [str(e.toString()) for e in view.errors()]
    root.setProperty("width", float(width))
    root.setProperty("height", float(height))
    root.setProperty("chartType", chart_type)
    root.setProperty("showDataLabels", True)
    root.setProperty("showXAxis", True)
    root.setProperty("showYAxis", True)
    for key, value in props.items():
        root.setProperty(key, value)
    view.show()
    _settle(view, root)
    return view, root


def _rows(*names: str, values) -> list[dict]:
    return [{"label": name, "value": values[index]} for index, name in enumerate(names)]


def _drawn(root: QObject) -> list[str]:
    return _as_list(root.property("lastDrawnValueLabels"))


@pytest.mark.parametrize("value, text", EXACT)
def test_value_label_text_matches_the_table_rule(app: QApplication, value, text: str) -> None:
    view, root = _paint("column", {"series": _rows("A", values=[1])})
    try:
        assert _call(root, "valueLabel", value) == text
    finally:
        view.close()


@pytest.mark.parametrize("value", PARITY)
def test_value_label_matches_the_table_function(app: QApplication, value) -> None:
    view, root = _paint("column", {"series": _rows("A", values=[1])})
    try:
        assert _call(root, "valueLabel", value) == _format_report_number(Decimal(repr(value)))
    finally:
        view.close()


@pytest.mark.parametrize("chart_type", ["column", "bar", "line", "area"])
def test_plain_value_labels_use_the_table_rule_in_each_chart_type(app: QApplication, chart_type: str) -> None:
    view, root = _paint(chart_type, {"series": _rows("A", "B", values=[1234.5, 7])})
    try:
        assert _drawn(root) == ["1,234.50", "7"]  # 7 is whole: no decimals
    finally:
        view.close()


@pytest.mark.parametrize("chart_type", ["stackedBar", "stackedColumn"])
def test_plain_segment_labels_use_the_table_rule(app: QApplication, chart_type: str) -> None:
    rows = [{"label": "R0", "value": 1934.5, "segments": [{"label": "p", "value": 1234.5}, {"label": "q", "value": 700}]}]
    view, root = _paint(chart_type, {"series": rows})
    try:
        drawn = _drawn(root)
        assert "1,234.50" in drawn and "700" in drawn  # wide enough segments; a segment too narrow is not drawn (as before)
    finally:
        view.close()


def test_donut_total_uses_the_table_rule(app: QApplication) -> None:
    view, root = _paint("donut", {"series": _rows("A", "B", values=[1234.5, 7])})
    try:
        assert "1,241.50" in _drawn(root)
    finally:
        view.close()


def test_integers_below_one_thousand_keep_their_raw_labels(app: QApplication) -> None:
    view, root = _paint("column", {"series": _rows("A", "B", "C", values=[5, 999, 12])})
    try:
        assert _drawn(root) == ["5", "999", "12"]
    finally:
        view.close()


def test_a_formatted_measure_label_still_wins(app: QApplication) -> None:
    series = [{"label": "A", "value": 1234.5, "text": "$1,234.50"}, {"label": "B", "value": 7, "text": "7.00"}]
    view, root = _paint("column", {"series": series})
    try:
        assert _drawn(root) == ["$1,234.50", "7.00"]
    finally:
        view.close()


def test_a_plain_bar_label_is_widened_for_the_right_pad_and_drawn_whole(app: QApplication) -> None:
    series = _rows("A", "B", values=[1234567.891, 5])
    view, root = _paint("bar", {"series": series}, width=420, height=300)
    try:
        pad = float(_call(root, "barPadRight", series, 420))
        assert pad >= float(_call(root, "barLabelWidth", "1,234,567.89")) + 6
        assert "1,234,567.89" in _drawn(root)
    finally:
        view.close()


def test_a_plain_bar_label_past_the_forty_percent_floor_is_not_drawn(app: QApplication) -> None:
    series = _rows("A", "B", values=[9999999999999999, 1])
    view, root = _paint("bar", {"series": series}, width=240, height=200)
    try:
        canvas_w = 240
        pad = float(_call(root, "barPadRight", series, canvas_w))
        assert canvas_w - 38 - pad == pytest.approx(0.4 * canvas_w)  # plot kept at 40% of the width
        assert _drawn(root) == ["1"]  # "9,999,999,999,999,999" cannot fit before the edge: not drawn, never clipped
    finally:
        view.close()


def _canvas_size(root: QObject) -> tuple[float, float]:
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            return child.width(), child.height()
    raise AssertionError("no chart canvas")


def test_scatter_left_room_fits_the_widest_y_tick(app: QApplication) -> None:
    points = [{"x": 0, "y": 1234567.891, "id": "a", "label": "a", "group": "G"},
              {"x": 1, "y": 5, "id": "b", "label": "b", "group": "G"}]
    view, root = _paint("scatter", {"scatterPoints": points})
    try:
        canvas_w, canvas_h = _canvas_size(root)
        layout = _call(root, "scatterLayout", points, canvas_w, canvas_h)
        # UX6.2 NEW-11: the ticks are round numbers, so the widest is the widest of the layout's own tick texts
        values = _call(root, "scatterTickValues", layout["minY"], layout["maxY"], True)
        texts = _call(root, "scatterTickTexts", values)
        widest = max(float(_call(root, "tickTextWidth", str(text))) for text in texts)
        assert float(layout["plotLeft"]) - 5 - widest >= 0
    finally:
        view.close()


def test_scatter_x_ticks_recorded_are_the_ones_that_fit(app: QApplication) -> None:
    points = [{"x": 1234567.5, "y": 1, "id": "a", "label": "a", "group": "G"},
              {"x": 9999999.5, "y": 2, "id": "b", "label": "b", "group": "G"}]
    view, root = _paint("scatter", {"scatterPoints": points}, width=200, height=200)
    try:
        canvas_w, canvas_h = _canvas_size(root)
        layout = _call(root, "scatterLayout", points, canvas_w, canvas_h)
        plot_left = float(layout["plotLeft"])
        plot_width = float(layout["plotWidth"])
        texts = []
        centres = []
        for tick in range(5):
            value = float(layout["minX"]) + (float(layout["maxX"]) - float(layout["minX"])) * tick / 4
            texts.append(str(_call(root, "valueLabel", value)))
            centres.append(plot_left + plot_width * tick / 4)
        kept = [int(i) for i in _call(root, "fittingTickIndexes", texts, centres, canvas_w)]
        recorded = _as_list(root.property("lastDrawnTickLabels"))
        assert recorded == [texts[i] for i in kept]
        spans = []
        for i in kept:
            half = float(_call(root, "tickTextWidth", texts[i])) / 2
            spans.append((centres[i] - half, centres[i] + half))
        for (left, right), (next_left, _) in zip(spans, spans[1:]):
            assert next_left >= right + 4  # no two X ticks overlap
        for left, right in spans:
            assert left >= 0 and right <= canvas_w  # no tick leaves the canvas
    finally:
        view.close()
