"""AXIS2: side category labels (bar, stacked bar, 100% bar) show the category name, not its first 7 characters.

Invented data only. Offscreen QQuickView; real mouse clicks (QTest). Where a test needs geometry it is written out here
from the padding rules, and the base ChartCard.qml (git revision 2d64c3b) is the reference for identical output.
Set AXIS2_CHARTCARD to a file path to run these tests against another ChartCard.qml (used to show the base failures).
Set AXIS2_SHOT to a file path to save one offscreen screenshot of a bar chart with long names.
"""
from __future__ import annotations

import math
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from PySide6.QtCore import Q_ARG, Q_RETURN_ARG, QMetaObject, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QFont, QFontMetricsF, QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

REPO = Path(__file__).resolve().parents[1]
LIVE_QML = Path(os.environ.get("AXIS2_CHARTCARD", REPO / "analytics_studio" / "qml" / "ChartCard.qml"))
BASE_REV = "2d64c3b"
WIDTH, HEIGHT = 420, 300
ELLIPSIS = "…"
SHORT = [("Dubai", 40.0), ("Rak", 25.0), ("Kalba", -12.0), ("Dibba", 9.0)]
LONG = [("Abu Dhabi Emirate", 40.0), ("Dubai", 25.0), ("Ras Al Khaimah", -12.0), ("Umm Al Quwain", 9.0), ("Ajman", 5.0)]
LONG_NAMES = [name for name, _ in LONG]
CANVAS = "chartCanvas_Axis2Chart"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["axis2 side labels"])


def _measure(text: str) -> float:
    font = QFont("sans-serif")
    font.setPixelSize(10)
    return QFontMetricsF(font).horizontalAdvance(text)


def _live_or_base(tmp_path: Path, base: bool) -> Path:
    if not base:
        return LIVE_QML
    shown = subprocess.run(["git", "show", f"{BASE_REV}:analytics_studio/qml/ChartCard.qml"],
                           cwd=REPO, capture_output=True, check=True).stdout
    path = tmp_path / "ChartCard.qml"
    path.write_bytes(shown)
    return path


def _settle(view: QQuickView, root: QObject):
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            QMetaObject.invokeMethod(child, "requestPaint")
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)
    return view.grabWindow()


def _invoke(root: QObject, name: str, *args):
    qargs = [Q_ARG("QVariant", a) for a in args]
    res = QMetaObject.invokeMethod(root, name, Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"), *qargs)
    return res.toVariant() if hasattr(res, "toVariant") else res


def _property_list(root: QObject, name: str) -> list:
    value = root.property(name)
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    return list(value or [])


def _drawn(root: QObject) -> list[str]:
    return [str(text) for text in _property_list(root, "lastDrawnAxisLabels")]


@contextmanager
def _chart(qml: Path, chart_type: str, series, width: int = WIDTH, height: int = HEIGHT, **props):
    view = QQuickView(QUrl.fromLocalFile(str(qml)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(width, height)
    root = view.rootObject()
    assert root is not None, [str(e.toString()) for e in view.errors()]
    values = {
        "width": float(width), "height": float(height), "chartType": chart_type, "series": series,
        "visualName": "Axis2Chart", "filterOnCategory": True, "showLegend": False,
        "showDataLabels": False, "showXAxis": True, "showYAxis": True,
        "categoryLabel": "Emirate", "seriesLabel": "Value", **props,
    }
    for key, value in values.items():
        root.setProperty(key, value)
    view.show()
    shot = _settle(view, root)
    canvas = next(c for c in root.findChildren(QQuickItem) if c.objectName() == CANVAS)
    clicked: list[str] = []
    QObject.connect(root, "2categoryRequested(QString)", lambda name: clicked.append(str(name)))
    try:
        yield view, root, canvas, shot, clicked
    finally:
        view.close()


def _click(view: QQuickView, canvas: QQuickItem, x: float, y: float) -> None:
    origin = canvas.mapToScene(QPointF(0, 0))
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(round(origin.x() + x), round(origin.y() + y)))
    QGuiApplication.processEvents()


def _select(view, canvas, clicked: list[str], x: float, y: float) -> list[str]:
    before = len(clicked)
    _click(view, canvas, x, y)
    return clicked[before:]


def _bars(rows):
    return [{"label": name, "value": value} for name, value in rows]


def _stacked(names):
    return [
        {"label": name, "value": 30.0 + 7 * i,
         "segments": [{"label": "Owned", "value": 20.0 + 3 * i}, {"label": "Leased", "value": 10.0 + 4 * i}]}
        for i, name in enumerate(names)
    ]


def _row_centres(count: int, height: float, top: float, bottom: float, lead: float, thick: float) -> list[float]:
    step = (height - top - bottom) / count
    bar_h = max(3.0, step * thick)
    return [top + i * step + step * lead + bar_h / 2 for i in range(count)]


def _bar_centres(count: int, height: float) -> list[float]:
    # bar: top 9 (no data labels, no legend), bottom 25 (X axis shown), row band starts 20% into the row
    return _row_centres(count, height, 9, 25, 0.2, 0.58)


def _stacked_centres(count: int, height: float) -> list[float]:
    return _row_centres(count, height, 9, 25, 0.18, 0.64)


def _bar_mid_x(root: QObject, series, left: float, plot_w: float) -> list[float]:
    """Middle of each painted bar along the value axis: zero line to bar end (a click there lands on the bar)."""
    ticks = [float(t) for t in _invoke(root, "computeValueTicks", "bar", series, [])]
    tick_min, tick_max = ticks[0], ticks[-1]
    span = tick_max - tick_min if tick_max - tick_min > 0 else 1.0
    zero = left + plot_w * (-tick_min / span)
    mids = []
    for row in series:
        end = zero + plot_w * float(row["value"]) / span
        mids.append((zero + end) / 2)
    return mids


def _expected_left(names: list[str], width: float, right: float, base: float, title_pad: float) -> float:
    widest = max(_measure(name) for name in names)
    need = math.ceil(widest) + 8 + title_pad
    return max(base, min(need, 0.35 * width, 0.6 * width - right))


# Short labels: every label at most 7 characters and no wider than 30 px, so the base padding of 38 already fits them.
SHORT_CASES = [
    ("bar", True, False), ("bar", True, True), ("bar", False, False),
    ("stackedBar", True, False), ("bar100", True, False),
]


@pytest.mark.parametrize("chart_type, show_y, title", SHORT_CASES,
                         ids=["bar", "bar-title", "bar-no-y", "stacked", "bar100"])
def test_short_labels_paint_identically_to_base(app, tmp_path, chart_type, show_y, title):
    assert max(_measure(name) for name, _ in SHORT) <= 30
    stacked = chart_type != "bar"
    series = _stacked([name for name, _ in SHORT]) if stacked else _bars(SHORT)
    images = []
    for base in (True, False):
        qml = _live_or_base(tmp_path, base)
        with _chart(qml, chart_type, series, showYAxis=show_y, showYTitle=title) as (_, _, _, shot, _):
            images.append(shot)
    assert images[0] == images[1]


@pytest.mark.parametrize("chart_type, show_y, title", SHORT_CASES[:3] + SHORT_CASES[3:4],
                         ids=["bar", "bar-title", "bar-no-y", "stacked"])
def test_short_labels_clicks_identical_to_base(app, tmp_path, chart_type, show_y, title):
    stacked = chart_type != "bar"
    series = _stacked([name for name, _ in SHORT]) if stacked else _bars(SHORT)
    results = []
    for base in (True, False):
        qml = _live_or_base(tmp_path, base)
        grid = []
        with _chart(qml, chart_type, series, showYAxis=show_y, showYTitle=title) as (view, _, canvas, _, clicked):
            for y in range(4, HEIGHT, 30):
                for x in range(4, WIDTH, 35):
                    grid.append(_select(view, canvas, clicked, x, y))
        results.append(grid)
    assert results[0] == results[1]


@pytest.mark.parametrize("chart_type", ["bar", "stackedBar", "bar100"])
def test_full_name_when_it_fits(app, tmp_path, chart_type):
    series = _bars(LONG) if chart_type == "bar" else _stacked(LONG_NAMES)
    with _chart(LIVE_QML, chart_type, series) as (_, root, _, _, _):
        assert _drawn(root) == LONG_NAMES


def test_title_on_full_name_when_it_fits(app):
    with _chart(LIVE_QML, "bar", _bars(LONG), showYTitle=True) as (_, root, _, _, _):
        assert _drawn(root) == LONG_NAMES


def test_ellipsis_when_the_name_does_not_fit_and_plot_keeps_forty_percent(app):
    width = 200
    with _chart(LIVE_QML, "bar", _bars(LONG), width=width) as (_, root, _, _, _):
        right = 8.0
        left = float(_invoke(root, "sideBarPadLeft", width))
        assert left == pytest.approx(0.35 * width)
        assert width - left - right >= 0.4 * width
        drawn = _drawn(root)
        assert drawn, "no side labels drawn"
        assert any(text.endswith(ELLIPSIS) for text in drawn)
        for text, name in zip(drawn, LONG_NAMES):
            if text == name:
                continue
            assert text.endswith(ELLIPSIS) and name.startswith(text[:-1])
            assert _measure(text) <= left - 8 + 1


@pytest.mark.parametrize("width", [200, 300, 420])
def test_plot_never_under_forty_percent_and_left_matches_formula(app, width):
    with _chart(LIVE_QML, "bar", _bars(LONG), width=width) as (_, root, _, _, _):
        right = float(_invoke(root, "barPadRight", _bars(LONG), width))
        left = float(_invoke(root, "sideBarPadLeft", width))
        assert left == pytest.approx(_expected_left(LONG_NAMES, width, right, 38, 0), abs=1.5)
        assert width - left - right >= 0.4 * width - 1


def test_many_categories_draw_every_stride_label(app):
    names = [f"Category {i:02d} long" for i in range(40)]
    rows = [(name, 10.0 + i) for i, name in enumerate(names)]
    with _chart(LIVE_QML, "bar", _bars(rows), height=300) as (_, root, canvas, _, _):
        step = (int(canvas.height()) - 9 - 25) / len(rows)
        stride = max(1, math.ceil(12 / step))
        drawn = _drawn(root)
        assert len(drawn) == math.ceil(len(rows) / stride)
        assert drawn[0] == names[0] and drawn[1] == names[stride]


@pytest.mark.parametrize("chart_type", ["bar", "stackedBar"])
@pytest.mark.parametrize("width", [60, 100, 119])
def test_narrow_card_does_not_crash_or_invert(app, chart_type, width):
    series = _bars(LONG) if chart_type == "bar" else _stacked(LONG_NAMES)
    with _chart(LIVE_QML, chart_type, series, width=width, height=120) as (_, root, _, _, _):
        assert root is not None
        right = float(_invoke(root, "barPadRight", _bars(LONG), width)) if chart_type == "bar" else 8.0
        left = float(_invoke(root, "sideBarPadLeft", width))
        assert left >= 38
        assert width - left - right >= 12


def test_formatted_value_labels_on_the_right_with_long_names(app):
    series = [{"label": n, "value": v, "text": f"{v:,.2f}"} for n, v in LONG]
    with _chart(LIVE_QML, "bar", series, showDataLabels=True) as (_, root, _, _, _):
        assert _drawn(root) == LONG_NAMES
        assert sorted(str(t) for t in _property_list(root, "lastDrawnValueLabels")) == sorted(s["text"] for s in series)


@pytest.mark.parametrize("chart_type, show_y, highlight", [
    ("stackedBar", True, False), ("bar100", True, True), ("stackedBar", False, False),
    ("bar", True, True), ("bar", False, False),
])
def test_stacked_bar_highlight_and_hidden_y_axis(app, chart_type, show_y, highlight):
    series = _bars(LONG) if chart_type == "bar" else _stacked(LONG_NAMES)
    props = {"showYAxis": show_y}
    if highlight:
        props["highlightSeries"] = [{"label": "Dubai", "value": 10.0}]
    with _chart(LIVE_QML, chart_type, series, **props) as (_, root, _, _, _):
        drawn = _drawn(root)
        if chart_type == "bar" and not show_y:
            assert drawn == []
        else:
            assert drawn == LONG_NAMES


def test_bar_negative_values_click_the_row_with_long_names(app):
    rows = [("Abu Dhabi Emirate", -30.0), ("Dubai", 12.0), ("Ras Al Khaimah", -8.0), ("Umm Al Quwain", -20.0)]
    with _chart(LIVE_QML, "bar", _bars(rows)) as (view, root, canvas, _, clicked):
        width, height = int(canvas.width()), int(canvas.height())
        right = float(_invoke(root, "barPadRight", _bars(rows), width))
        left = float(_invoke(root, "sideBarPadLeft", width))
        plot_w = width - left - right
        mids = _bar_mid_x(root, _bars(rows), left, plot_w)
        for i, y in enumerate(_bar_centres(len(rows), height)):
            assert _select(view, canvas, clicked, mids[i], y) == [rows[i][0]]


@pytest.mark.parametrize("row", [0, 3])
def test_stacked_click_just_left_and_right_of_the_painted_plot(app, row):
    with _chart(LIVE_QML, "stackedBar", _stacked(LONG_NAMES)) as (view, root, canvas, _, clicked):
        width, height = int(canvas.width()), int(canvas.height())
        left = float(_invoke(root, "sideBarPadLeft", width))
        assert left > 38
        y = _stacked_centres(len(LONG), height)[row]
        assert _select(view, canvas, clicked, left - 3, y) == []
        assert _select(view, canvas, clicked, left + 3, y) == [LONG_NAMES[row]]


def test_axis_title_paint_and_click_agree_and_labels_clear_the_title(app):
    with _chart(LIVE_QML, "bar", _bars(LONG), showYTitle=True) as (view, root, canvas, _, clicked):
        width, height = int(canvas.width()), int(canvas.height())
        right = 8.0
        left = float(_invoke(root, "sideBarPadLeft", width))
        assert left >= 54
        assert _expected_left(LONG_NAMES, width, right, 54, 16) == pytest.approx(left, abs=1.5)
        for text in _drawn(root):
            assert _measure(text) <= left - 16 - 8 + 1
        plot_w = width - left - right
        y = _bar_centres(len(LONG), height)[0]
        assert _select(view, canvas, clicked, _bar_mid_x(root, _bars(LONG), left, plot_w)[0], y) == [LONG_NAMES[0]]
        assert _select(view, canvas, clicked, left - 3, y) == []


def test_stacked_legend_keeps_its_base_position_with_long_names(app):
    legend = {"showLegend": True}
    with _chart(LIVE_QML, "stackedBar", _stacked([n for n, _ in SHORT]), **legend) as (_, _, _, short_shot, _):
        pass
    with _chart(LIVE_QML, "stackedBar", _stacked(LONG_NAMES), **legend) as (_, _, _, long_shot, _):
        strip = 26
        assert short_shot.copy(0, 0, short_shot.width(), strip) == long_shot.copy(0, 0, long_shot.width(), strip)


def test_save_screenshot_when_requested(app):
    target = os.environ.get("AXIS2_SHOT")
    if not target:
        pytest.skip("AXIS2_SHOT not set")
    rows = [("Abu Dhabi Emirate", 40.0), ("Dubai", 25.0), ("Ras Al Khaimah", -12.0), ("Umm Al Quwain", 9.0)]
    with _chart(LIVE_QML, "bar", _bars(rows), showYTitle=True) as (_, _, _, shot, _):
        assert shot.save(target), target
