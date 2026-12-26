from __future__ import annotations

import time
from pathlib import Path

import pytest
from PySide6.QtCore import QByteArray, QMetaObject, QObject, QUrl, Qt, Q_ARG, Q_RETURN_ARG, QtMsgType, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtWidgets import QApplication

QML_FILE = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "ChartCard.qml"

# Fake measure for the pure functions: 6 px per character.
FIT_WRAPPER = b"""
import QtQml
QtObject {
    property var chart
    property int calls: 0
    function measure(s) { calls += 1; return String(s).length * 6 }
    function fit(text, maxWidth) {
        return chart.fitText(text, maxWidth, measure)
    }
    function fitCounted(text, maxWidth) {
        calls = 0
        const result = chart.fitText(text, maxWidth, measure)
        return [result, calls]
    }
}
"""


@pytest.fixture(scope="module")
def qapp():
    app = QGuiApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture
def chart_fixture(qapp):
    engine = QQmlEngine()
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_FILE)))
    assert component.status() == QQmlComponent.Status.Ready, component.errorString()
    item = component.create()
    assert item is not None
    yield {"engine": engine, "component": component, "chart": item}


def _invoke(item, method: str, *args):
    qargs = [Q_ARG("QVariant", a) for a in args]
    res = QMetaObject.invokeMethod(
        item,
        method,
        Qt.ConnectionType.DirectConnection,
        Q_RETURN_ARG("QVariant"),
        *qargs,
    )
    if hasattr(res, "toVariant"):
        return res.toVariant()
    return res


def _wrapper(chart_fixture):
    engine = chart_fixture["engine"]
    wrapper_component = QQmlComponent(engine)
    wrapper_component.setData(QByteArray(FIT_WRAPPER), QUrl())
    assert wrapper_component.status() == QQmlComponent.Status.Ready, wrapper_component.errorString()
    wrapper = wrapper_component.create()
    assert wrapper is not None
    wrapper.setProperty("chart", chart_fixture["chart"])
    chart_fixture.setdefault("keep_alive", []).append(wrapper_component)
    return wrapper


def _fit(chart_fixture, text, max_width):
    return _invoke(_wrapper(chart_fixture), "fit", text, max_width)


def _spans(layout, widths_by_index, centres):
    spans = []
    for entry in layout:
        index = int(entry["index"])
        half = widths_by_index[index] / 2
        spans.append((float(entry["x"]) - half, float(entry["x"]) + half, index))
    return spans


def _assert_no_overlap(spans, gap=6):
    ordered = sorted(spans)
    for a, b in zip(ordered, ordered[1:]):
        assert a[1] + gap <= b[0] + 1e-9, (a, b)


# ---- fitText -------------------------------------------------------------

def test_fit_text_keeps_text_that_fits(chart_fixture):
    assert _fit(chart_fixture, "abc", 100) == "abc"
    assert _fit(chart_fixture, "abcd", 24) == "abcd"


def test_fit_text_cuts_with_longest_prefix_and_ellipsis(chart_fixture):
    # 60 px allows 10 chars: 9 chars of text plus the ellipsis.
    assert _fit(chart_fixture, "Abu Dhabi Mainland", 60) == "Abu Dhabi…"
    assert _fit(chart_fixture, "Abu Dhabi Mainland", 6) == "…"


def test_fit_text_returns_empty_when_ellipsis_does_not_fit(chart_fixture):
    assert _fit(chart_fixture, "Abu Dhabi", 5) == ""


def test_fit_text_bounded_measure_calls_on_a_very_long_label(chart_fixture):
    wrapper = _wrapper(chart_fixture)
    long_text = "x" * 1000
    for _ in range(200):
        result, calls = _invoke(wrapper, "fitCounted", long_text, 120)
        assert calls <= 15, calls
    assert result == "x" * 19 + "\u2026"


def test_fit_text_never_splits_a_surrogate_pair(chart_fixture):
    # "ab" + U+1F600 (two UTF-16 units) + "cd": 24 px allows the cut to land inside the pair.
    assert _fit(chart_fixture, "ab\U0001F600cd", 24) == "ab\u2026"


# ---- layoutAxisLabels ----------------------------------------------------

def test_layout_ten_labels_all_kept_when_they_fit(chart_fixture):
    chart = chart_fixture["chart"]
    labels = [f"L{i}" for i in range(10)]
    widths = [30] * 10
    centres = [25 + 50 * i for i in range(10)]
    layout = _invoke(chart, "layoutAxisLabels", labels, widths, centres, 500)
    assert [int(e["index"]) for e in layout] == list(range(10))
    assert [e["text"] for e in layout] == labels
    _assert_no_overlap(_spans(layout, widths, centres))


def test_layout_single_label(chart_fixture):
    chart = chart_fixture["chart"]
    layout = _invoke(chart, "layoutAxisLabels", ["only"], [40], [100], 200)
    assert [int(e["index"]) for e in layout] == [0]
    assert float(layout[0]["x"]) == pytest.approx(100)


def test_layout_empty_input(chart_fixture):
    chart = chart_fixture["chart"]
    assert list(_invoke(chart, "layoutAxisLabels", [], [], [], 200)) == []


def test_layout_two_hundred_labels_do_not_overlap(chart_fixture):
    chart = chart_fixture["chart"]
    count = 200
    labels = [f"c{i}" for i in range(count)]
    widths = [10] * count
    centres = [2.5 * (i + 0.5) for i in range(count)]
    layout = _invoke(chart, "layoutAxisLabels", labels, widths, centres, 500)
    indices = [int(e["index"]) for e in layout]
    assert 2 <= len(indices) < count
    assert indices[0] == 0 and indices[-1] == count - 1
    _assert_no_overlap(_spans(layout, widths, centres))


def test_layout_long_label_among_short_ones_does_not_overlap(chart_fixture):
    chart = chart_fixture["chart"]
    labels = ["a", "b", "a very long label", "d", "e"]
    widths = [10, 10, 300, 10, 10]
    centres = [20, 60, 100, 140, 180]
    layout = _invoke(chart, "layoutAxisLabels", labels, widths, centres, 200)
    indices = [int(e["index"]) for e in layout]
    assert indices[0] == 0 and indices[-1] == 4
    assert 2 not in indices
    for entry in layout:
        assert 0 <= float(entry["x"]) <= 200
    _assert_no_overlap(_spans(layout, widths, centres))


def test_layout_first_and_last_near_edges_stay_inside_canvas(chart_fixture):
    chart = chart_fixture["chart"]
    labels = ["first", "middle", "last"]
    widths = [40, 40, 40]
    centres = [5, 100, 195]
    layout = _invoke(chart, "layoutAxisLabels", labels, widths, centres, 200)
    assert [int(e["index"]) for e in layout] == [0, 1, 2]
    for entry in layout:
        x = float(entry["x"])
        assert 20 - 1e-9 <= x <= 180 + 1e-9
    _assert_no_overlap(_spans(layout, widths, [5, 100, 195]))


def test_layout_last_label_kept_by_removing_overlapping_earlier_label(chart_fixture):
    chart = chart_fixture["chart"]
    labels = ["a", "b", "c", "d"]
    widths = [20, 20, 20, 20]
    centres = [10, 30, 50, 58]
    layout = _invoke(chart, "layoutAxisLabels", labels, widths, centres, 100)
    assert [int(e["index"]) for e in layout] == [0, 3]


def test_layout_drops_last_label_when_it_overlaps_first(chart_fixture):
    chart = chart_fixture["chart"]
    layout = _invoke(chart, "layoutAxisLabels", ["first", "second"], [40, 40], [20, 25], 100)
    assert [int(e["index"]) for e in layout] == [0]


# ---- wiring into the chart canvas ----------------------------------------

_warnings: list = []


def _collect_message(msg_type, context, message):
    if msg_type in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        _warnings.append((str(context.category or ""), message))


def _iso_dates(count: int) -> list[str]:
    return [f"2026-{(i % 12) + 1:02d}-{(i * 3) % 27 + 1:02d}" for i in range(count)]


def _drawn(root, name: str = "lastDrawnAxisLabels") -> list[str]:
    value = root.property(name)
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    return [str(x) for x in (value or [])]


def _paint_chart(chart_type: str, categories: list[str], extra: dict | None = None,
                 width: int = 640, height: int = 360):
    view = QQuickView(QUrl.fromLocalFile(str(QML_FILE)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(width, height)
    root = view.rootObject()
    assert root is not None, [str(e.toString()) for e in view.errors()]
    root.setProperty("width", float(width))
    root.setProperty("height", float(height))
    root.setProperty("chartType", chart_type)
    root.setProperty("showXAxis", True)
    root.setProperty("showYAxis", True)
    values = [{"label": c, "value": 10 + i * 7} for i, c in enumerate(categories)]
    if chart_type == "stackedColumn":
        values = [
            {"label": c, "value": 30 + i, "segments": [
                {"label": "p", "value": 10 + i}, {"label": "q", "value": 20},
            ]}
            for i, c in enumerate(categories)
        ]
    root.setProperty("series", values)
    for key, value in (extra or {}).items():
        root.setProperty(key, value)
    view.show()
    # Ask every Canvas to paint, then run the event loop so onPaint runs before grabbing.
    for child in root.findChildren(QQuickItem):
        if "Canvas" in child.metaObject().className():
            QMetaObject.invokeMethod(child, "requestPaint")
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)
    view.grabWindow()
    return view, root


@pytest.mark.parametrize(
    "chart_type,extra",
    [
        ("column", {}),
        ("line", {}),
        ("area", {}),
        ("stackedColumn", {}),
        ("lineClusteredColumn", {"lineSeries": [{"label": "x", "value": 1}]}),
    ],
)
def test_chart_types_draw_full_iso_dates_without_warnings(qapp, chart_type, extra):
    dates = _iso_dates(6)
    assert len(set(dates)) == 6
    _warnings.clear()
    previous = qInstallMessageHandler(_collect_message)
    try:
        view, root = _paint_chart(chart_type, dates, extra)
        drawn = _drawn(root)
    finally:
        qInstallMessageHandler(previous)
        view.close()
    assert drawn, f"no labels drawn for {chart_type}"
    assert all(len(d) == 10 and d[4] == "-" for d in drawn), drawn
    assert len(set(drawn)) == len(drawn) >= 2
    assert not [w for w in _warnings if "qml" in w[0].lower() or "ChartCard" in w[1]], _warnings


def test_long_category_is_ellipsised_and_short_one_is_not(qapp):
    long_name = "Abu Dhabi Mainland Trading Enterprise Operations Division Northern Region"
    categories = ["Abu Dhabi", long_name, "2026-03-05"]
    _warnings.clear()
    previous = qInstallMessageHandler(_collect_message)
    try:
        view, root = _paint_chart("column", categories)
        drawn = _drawn(root)
    finally:
        qInstallMessageHandler(previous)
        view.close()
    assert "Abu Dhabi" in drawn
    cut = [d for d in drawn if d.endswith("…")]
    assert cut and all(len(d) < len(long_name) for d in cut), drawn
    assert not [w for w in _warnings if "qml" in w[0].lower() or "ChartCard" in w[1]], _warnings


def test_many_categories_on_a_column_chart_do_not_overlap(qapp):
    categories = [f"Name {i:03d}" for i in range(200)]
    view, root = _paint_chart("column", categories)
    try:
        drawn = _drawn(root)
    finally:
        view.close()
    assert 2 <= len(drawn) < len(categories)
    assert drawn[0] == categories[0]
    assert drawn[-1] == categories[-1]


def test_column_axis_labels_keep_top_baseline_after_data_labels(qapp):
    dates = _iso_dates(8)
    view, root = _paint_chart("column", dates, {"showDataLabels": True}, 560, 300)
    try:
        drawn = _drawn(root)
        baselines = _drawn(root, "lastAxisTextBaselines")
    finally:
        view.close()
    assert len(drawn) >= 2
    assert baselines == ["top"] * len(drawn), baselines


def test_funnel_keeps_a_name_that_fits_the_segment_average(qapp):
    names = ["Abu Dhabi", "Sharjah", "Dubai", "Ajman"]
    values = [1234567.25, 640000.5, 210000.75, 9000.0]
    view, root = _paint_chart("funnel", names, {"showDataLabels": True}, 360, 240)
    try:
        root.setProperty("series", [{"label": n, "value": v} for n, v in zip(names, values)])
        QMetaObject.invokeMethod(root, "update")
        deadline = time.time() + 1.0
        while time.time() < deadline:
            QGuiApplication.processEvents()
            time.sleep(0.01)
        drawn = _drawn(root, "lastDrawnFunnelLabels")
    finally:
        view.close()
    assert any(d.startswith("Dubai") and "\u2026" not in d for d in drawn), drawn
