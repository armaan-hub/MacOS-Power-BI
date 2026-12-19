"""VALUE1 fix: scatter ticks and the bar pad.

Invented data only, offscreen Qt. The largest X tick is drawn (shifted inside the canvas when needed). An axis whose
ticks are all integers below 1000 keeps the base layout: left pad 48, right pad 12, five evenly spaced X ticks drawn.
Scatter tick texts gain decimals until they differ. The left pad is capped at 40%.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Q_ARG, Q_RETURN_ARG, QMetaObject, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtWidgets import QApplication

QML_FILE = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "ChartCard.qml"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["value1 scatter tick tests"])


def _call(root: QObject, name: str, *args):
    result = QMetaObject.invokeMethod(
        root, name, Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"),
        *[Q_ARG("QVariant", a) for a in args],
    )
    return result.toVariant() if hasattr(result, "toVariant") else result


def _as_list(value) -> list[str]:
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    return [str(x) for x in (value or [])]


def _canvas(root: QObject) -> QQuickItem:
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            return child
    raise AssertionError("no chart canvas")


def _open(qml: Path, chart_type: str, props: dict, width: int, height: int):
    view = QQuickView(QUrl.fromLocalFile(str(qml)))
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
    _canvas(root).requestPaint()
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)
    return view, root


def _scatter(points: list[dict], width: int = 640, height: int = 360):
    return _open(QML_FILE, "scatter", {"scatterPoints": points}, width, height)


def _points(xs: list[float], ys: list[float]) -> list[dict]:
    return [{"x": x, "y": y, "id": f"p{i}", "label": f"p{i}", "group": "G"} for i, (x, y) in enumerate(zip(xs, ys))]


@pytest.mark.parametrize("width", [640, 1600])
def test_the_largest_x_tick_is_drawn(app: QApplication, width: int) -> None:
    view, root = _scatter(_points([1.5, 87.3], [2, 9]), width=width, height=360)
    try:
        # UX6.2 NEW-11: the axis runs 0 to 100 in steps of 25 (round steps, min 0 when no value is negative; Power BI's axis uses round
        # steps, from docs, not measured), so the largest tick drawn is 100 and holds 87.3; it was 87.30 on the old min-to-max axis
        assert _as_list(root.property("lastDrawnTickLabels")) == ["0", "25", "50", "75", "100"]
    finally:
        view.close()


@pytest.mark.parametrize("width", [150, 170])
def test_integer_scatter_keeps_the_base_layout(app: QApplication, width: int) -> None:
    points = _points([0, 400], [0, 800])
    view, root = _scatter(points, width=width, height=200)
    try:
        canvas = _canvas(root)
        layout = _call(root, "scatterLayout", points, canvas.width(), canvas.height())
        assert float(layout["plotLeft"]) == 48
        assert float(layout["plotLeft"]) + float(layout["plotWidth"]) == pytest.approx(canvas.width() - 12)  # base right pad 12
        assert _as_list(root.property("lastDrawnTickLabels")) == ["0", "100", "200", "300", "400"]
        centres = [float(c) for c in root.property("lastDrawnTickCentres").toVariant()]
        assert len(centres) == 5
        steps = [b - a for a, b in zip(centres, centres[1:])]
        assert max(steps) - min(steps) == pytest.approx(0, abs=1e-9)  # evenly spaced
        assert centres[0] == pytest.approx(48) and centres[-1] == pytest.approx(canvas.width() - 12)
    finally:
        view.close()


def test_last_x_tick_is_centred_on_the_plot_right_edge_and_the_max_point_is_clicked(app: QApplication) -> None:
    points = _points([1.5, 87.3], [2, 9])
    view, root = _open(QML_FILE, "scatter", {"scatterPoints": points, "filterOnCategory": True}, 640, 360)
    clicked: list[str] = []
    QObject.connect(root, "2categoryRequested(QString)", lambda name: clicked.append(str(name)))
    try:
        canvas = _canvas(root)
        layout = _call(root, "scatterLayout", points, canvas.width(), canvas.height())
        right_edge = float(layout["plotLeft"]) + float(layout["plotWidth"])
        centres = [float(c) for c in root.property("lastDrawnTickCentres").toVariant()]
        assert centres[-1] == pytest.approx(right_edge)
        max_point = next(p for p in layout["points"] if float(p["valueX"]) == 87.3)
        origin = canvas.mapToScene(QPointF(0, 0))
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(round(origin.x() + float(max_point["x"])), round(origin.y() + float(max_point["y"]))))
        QGuiApplication.processEvents()
        assert clicked == [str(max_point["label"])]
    finally:
        view.close()


def test_scatter_tick_texts_gain_decimals_until_they_differ(app: QApplication) -> None:
    view, root = _scatter(_points([0.001, 0.004], [1, 2]), width=640, height=360)
    try:
        # UX6.2 NEW-11: round steps from 0 (0.001 apart), still with as many decimals as it takes to tell the ticks apart (from docs, not measured)
        assert _as_list(root.property("lastDrawnTickLabels")) == ["0", "0.001", "0.002", "0.003", "0.004"]
    finally:
        view.close()


def test_left_pad_is_capped_at_forty_percent_and_every_point_stays_on_the_canvas(app: QApplication) -> None:
    points = _points([0, 1, 2], [1, 9e19, 5])
    view, root = _scatter(points, width=150, height=200)
    try:
        canvas = _canvas(root)
        layout = _call(root, "scatterLayout", points, canvas.width(), canvas.height())
        assert float(layout["plotLeft"]) == pytest.approx(0.4 * canvas.width())
        for point in layout["points"]:
            assert 0 <= float(point["x"]) <= canvas.width()
            assert 0 <= float(point["y"]) <= canvas.height()
    finally:
        view.close()


def test_bar_chart_asks_for_the_right_pad_once_per_paint(app: QApplication) -> None:
    series = [{"label": "A", "value": 1234567.891}, {"label": "B", "value": 5}]
    view, root = _open(QML_FILE, "bar", {"series": series}, 420, 300)
    try:
        assert int(root.property("barPadRightCalls")) == 1
    finally:
        view.close()
