"""FMT2: chart, gauge and KPI value labels use the measure's number format.

Invented data only. The Python side adds a "text" key (the FMT1 display text of the exact Decimal) to
each formatted point and segment; the QML side draws it through labelFor only when the number is the
item's own value. lastDrawnValueLabels records each value label as drawn (axis ticks are not recorded).
"""
from __future__ import annotations

import time
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtCore import QMetaObject, QObject, QPointF, QSettings, QUrl, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController, _chart_value_text
from analytics_studio.file_import import parse_file

QML_FILE = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "ChartCard.qml"
TOTAL = "__dax_measure__:Total"
OTHER = "__dax_measure__:Other"
FLOOR = "__dax_measure__:Floor"
TOTAL_FORMAT = "#,0.00"
WHOLE_FORMAT = "#,0"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["fmt2 chart labels tests"])


def _without_text(series: list[dict]) -> list[dict]:
    clean = []
    for item in series:
        point = {key: value for key, value in item.items() if key != "text"}
        if "segments" in point:
            point["segments"] = [{k: v for k, v in s.items() if k != "text"} for s in point["segments"]]
        clean.append(point)
    return clean


def _texts(series: list[dict]) -> dict[str, str]:
    return {str(item["label"]): item["text"] for item in series if "text" in item}


def _controller(app: QApplication, tmp_path: Path, csv_text: str | None = None) -> StudioController:
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text(
        csv_text or "Category,Amount,Month\nA,10,Jan\nB,25,Feb\nA,12,Feb\n", encoding="utf-8"
    )
    controller = StudioController(app, QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(csv_path, parse_file(csv_path))
    assert controller.create_measure("Total", "SUM([Amount])")
    assert controller.create_measure("Other", "MAX([Amount])")
    assert controller.create_measure("Floor", "MIN([Amount])")
    return controller


# ----------------------------------------------------------------- the Python series and values

def test_the_display_helper_refuses_guards_and_keeps_int64_digits() -> None:
    assert _chart_value_text(Decimal("47"), None) is None
    assert _chart_value_text(True, WHOLE_FORMAT) is None
    assert _chart_value_text(False, WHOLE_FORMAT) is None
    assert _chart_value_text("47", WHOLE_FORMAT) is None
    assert _chart_value_text(None, WHOLE_FORMAT) is None
    assert _chart_value_text(Decimal("NaN"), WHOLE_FORMAT) is None
    assert _chart_value_text(Decimal("Infinity"), WHOLE_FORMAT) is None
    assert _chart_value_text(Decimal("47"), TOTAL_FORMAT) == "47.00"
    assert _chart_value_text(Decimal("9007199254740993"), WHOLE_FORMAT) == "9,007,199,254,740,993"


def test_a_formatted_bar_series_adds_text_and_keeps_every_other_key(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    controller.add_visual("bar", "Total bars", 14, 14, 300, 200)
    controller.add_field_to_well("X-axis", "Category")
    controller.add_field_to_well("Y-axis", TOTAL)
    before = controller.visualSeries("Total bars")
    assert before and all("text" not in item for item in before)
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    after = controller.visualSeries("Total bars")
    assert _texts(after) == {"A": "22.00", "B": "25.00"}
    assert _without_text(after) == before
    assert [list(item) for item in _without_text(after)] == [list(item) for item in before]


def test_a_measure_without_a_format_gives_identical_dictionaries(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    controller.add_visual("bar", "Plain bars", 14, 14, 300, 200)
    controller.add_field_to_well("X-axis", "Category")
    controller.add_field_to_well("Y-axis", TOTAL)
    series = controller.visualSeries("Plain bars")
    assert series == [{"label": "B", "value": 25.0}, {"label": "A", "value": 22.0}]  # UX5.5 CG-001: largest first (Learn, from docs, not measured)
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    assert controller.setMeasureFormat("Total", "")  # cleared again: General, no text key
    assert controller.visualSeries("Plain bars") == series


def test_a_formatted_large_store_free_series_keeps_the_exact_int64_digits(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(
        app, tmp_path, "Category,Amount,Month\nA,9007199254740993,Jan\nB,1,Feb\n"
    )
    controller.add_visual("bar", "Big bars", 14, 14, 300, 200)
    controller.add_field_to_well("X-axis", "Category")
    controller.add_field_to_well("Y-axis", TOTAL)
    assert controller.setMeasureFormat("Total", WHOLE_FORMAT)
    series = controller.visualSeries("Big bars")
    assert _texts(series) == {"A": "9,007,199,254,740,993", "B": "1"}


def test_stacked_segments_and_totals_carry_text(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    controller.add_visual("stackedColumn", "Stacked", 14, 14, 300, 200)
    controller.add_field_to_well("X-axis", "Category")
    controller.add_field_to_well("Legend", "Month")
    controller.add_field_to_well("Y-axis", TOTAL)
    before = controller.visualSeries("Stacked")
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    after = controller.visualSeries("Stacked")
    assert _without_text(after) == before
    by_label = {item["label"]: item for item in after}
    assert by_label["A"]["text"] == "22.00" and by_label["B"]["text"] == "25.00"
    segment_texts = {
        (item["label"], segment["label"]): segment["text"]
        for item in after for segment in item["segments"]
    }
    assert segment_texts == {("A", "Jan"): "10.00", ("A", "Feb"): "12.00", ("B", "Feb"): "25.00"}


def test_a_combo_with_two_formats_keeps_each_measure_format(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    controller.add_visual("lineClusteredColumn", "Combo", 14, 14, 300, 200)
    controller.add_field_to_well("X-axis", "Category")
    controller.add_field_to_well("Column Y-axis", TOTAL)
    controller.add_field_to_well("Line Y-axis", OTHER)
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    assert controller.setMeasureFormat("Other", WHOLE_FORMAT)
    assert _texts(controller.visualSeries("Combo")) == {"A": "22.00", "B": "25.00"}
    assert _texts(controller.visualLineSeries("Combo")) == {"A": "12", "B": "25"}


def test_gauge_value_minimum_and_target_text_default_maximum_has_none(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    controller.add_visual("gauge", "Gauge", 14, 14, 300, 200)
    controller.add_field_to_well("Value", TOTAL)
    controller.add_field_to_well("Minimum", FLOOR)
    controller.add_field_to_well("Target", OTHER)
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    assert controller.setMeasureFormat("Floor", WHOLE_FORMAT)
    assert controller.setMeasureFormat("Other", WHOLE_FORMAT)
    data = controller.visualGaugeData("Gauge")
    assert data["value"] == 47.0 and data["value_text"] == "47.00"
    assert data["minimum"] == 10.0 and data["minimum_text"] == "10"
    assert data["target"] == 25.0 and data["target_text"] == "25"
    # UX5.5 CG-013: with no Max the gauge maximum is twice the value (Learn, gauge charts; from docs, not measured)
    assert data["maximum"] == 94.0 and "maximum_text" not in data  # default maximum: raw label


def test_gauge_without_a_format_has_no_text_keys(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    controller.add_visual("gauge", "Plain gauge", 14, 14, 300, 200)
    controller.add_field_to_well("Value", TOTAL)
    data = controller.visualGaugeData("Plain gauge")
    assert data["value"] == 47.0
    assert not [key for key in data if key.endswith("_text")]


def _kpi(controller: StudioController, name: str) -> None:
    controller.add_visual("kpi", name, 14, 14, 300, 200)
    controller.add_field_to_well("Indicator", TOTAL)
    controller.add_field_to_well("Trend axis", "Category")
    controller.add_field_to_well("Target goals", OTHER)


def test_kpi_value_target_and_trend_text_come_from_the_source_items(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    _kpi(controller, "Status")
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    assert controller.setMeasureFormat("Other", WHOLE_FORMAT)
    data = controller.visualKpiData("Status")
    assert data["has_value"] and data["label"] == "B"
    assert data["value"] == 25.0 and data["value_text"] == "25.00"
    assert data["target"] == 25.0 and data["target_text"] == "25"
    assert [item["label"] for item in data["trend"]] == ["A", "B"]
    assert [item["text"] for item in data["trend"]] == ["22.00", "25.00"]
    assert [item["target_text"] for item in data["trend"]] == ["12", "25"]


def test_kpi_highlight_text_is_the_highlighted_item_text_not_a_float(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = _controller(app, tmp_path)
    _kpi(controller, "Status")
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    monkeypatch.setattr(controller, "visualHighlightSeries", lambda name: [{"label": "B", "value": 1.0}])
    data = controller.visualKpiData("Status")
    assert data["highlight_value"] == 25.0
    assert data["highlight_text"] == "25.00"


# ----------------------------------------------------------------- the QML paint

def _settle(view: QQuickView, root: QObject) -> None:
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            QMetaObject.invokeMethod(child, "requestPaint")
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)
    view.grabWindow()


def _drawn(root: QObject) -> list[str]:
    value = root.property("lastDrawnValueLabels")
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


def _cats(*names: str, values=None, texts=None) -> list[dict]:
    rows = []
    for index, name in enumerate(names):
        row = {"label": name, "value": values[index]}
        if texts is not None:
            row["text"] = texts[index]
        rows.append(row)
    return rows


@pytest.mark.parametrize("chart_type", ["column", "bar", "line", "area"])
def test_value_labels_use_the_item_text(qapp_fixture, chart_type: str) -> None:
    series = _cats("A", "B", values=[1234.5, 7], texts=["1,234.50", "7.00"])
    view, root = _paint(chart_type, {"series": series})
    try:
        assert _drawn(root) == ["1,234.50", "7.00"]
    finally:
        view.close()


def test_a_chart_without_a_format_keeps_the_raw_labels(qapp_fixture) -> None:
    series = _cats("A", "B", values=[7, 12])
    view, root = _paint("column", {"series": series})
    try:
        assert _drawn(root) == ["7", "12"]
    finally:
        view.close()


def test_format_set_then_cleared_repaints_the_raw_label(qapp_fixture) -> None:
    view, root = _paint("column", {"series": _cats("A", "B", values=[7, 12], texts=["7.00", "12.00"])})
    try:
        assert _drawn(root) == ["7.00", "12.00"]
        root.setProperty("series", _cats("A", "B", values=[7, 12]))
        _settle(view, root)
        assert _drawn(root) == ["7", "12"]
    finally:
        view.close()


def test_stacked_segments_show_their_text_and_totals_are_not_labelled(qapp_fixture) -> None:
    series = [{
        "label": "A", "value": 30, "text": "30.00",
        "segments": [
            {"label": "p", "value": 10, "text": "10.00"},
            {"label": "q", "value": 20, "text": "20.00"},
        ],
    }]
    view, root = _paint("stackedColumn", {"series": series})
    try:
        assert sorted(_drawn(root)) == ["10.00", "20.00"]
    finally:
        view.close()


def test_a_hundred_percent_chart_still_shows_shares_and_never_the_raw_value(qapp_fixture) -> None:
    # Each row totals exactly 100, so a share equals its raw value: labelFor must not run here.
    series = [
        {"label": "A", "value": 100, "text": "100.00", "segments": [
            {"label": "p", "value": 25, "text": "25.00"}, {"label": "q", "value": 75, "text": "75.00"}]},
        {"label": "B", "value": 100, "text": "100.00", "segments": [
            {"label": "p", "value": 40, "text": "40.00"}, {"label": "q", "value": 60, "text": "60.00"}]},
    ]
    view, root = _paint("column100", {"series": series})
    try:
        drawn = _drawn(root)
        assert sorted(drawn) == ["25%", "40%", "60%", "75%"], drawn
    finally:
        view.close()


def test_treemap_tiles_use_the_item_text(qapp_fixture) -> None:
    series = _cats("A", "B", values=[60, 40], texts=["60.00", "40.00"])
    view, root = _paint("treemap", {"series": series})
    try:
        assert sorted(_drawn(root)) == ["40.00", "60.00"]
    finally:
        view.close()


def test_a_clamped_funnel_value_is_not_mislabelled_and_a_zero_width_segment_draws_no_number(qapp_fixture) -> None:
    series = _cats("A", "B", values=[-5, 10], texts=["-5.00", "10.00"])
    view, root = _paint("funnel", {"series": series})
    try:
        # A is clamped to a zero-width segment: its number would not fit, so no number (never "-5.00" or a wrong "0")
        assert _drawn(root) == ["10.00"]
    finally:
        view.close()


def test_waterfall_deltas_use_the_item_text(qapp_fixture) -> None:
    series = _cats("A", "B", values=[10, -4], texts=["10.00", "-4.00"])
    view, root = _paint("waterfall", {"series": series})
    try:
        assert _drawn(root) == ["10.00", "-4.00"]
    finally:
        view.close()


def test_ribbon_segments_use_their_own_text(qapp_fixture) -> None:
    series = [
        {"label": "A", "value": 100, "segments": [
            {"label": "p", "value": 60, "text": "60.00"}, {"label": "q", "value": 40, "text": "40.00"}]},
        {"label": "B", "value": 100, "segments": [
            {"label": "p", "value": 60, "text": "60.00"}, {"label": "q", "value": 40, "text": "40.00"}]},
    ]
    view, root = _paint("ribbon", {"series": series})
    try:
        assert sorted(_drawn(root)) == ["40.00", "40.00", "60.00", "60.00"]
    finally:
        view.close()


def test_a_combo_draws_each_series_with_its_own_text(qapp_fixture) -> None:
    columns = _cats("A", "B", values=[12, 25], texts=["12.00", "25.00"])
    lines = _cats("A", "B", values=[12, 25], texts=["12", "25"])
    view, root = _paint("lineClusteredColumn", {"series": columns, "lineSeries": lines})
    try:
        assert _drawn(root) == ["12.00", "25.00", "12", "25"]
    finally:
        view.close()


def test_gauge_labels_use_text_and_a_computed_maximum_keeps_the_raw_label(qapp_fixture) -> None:
    gauge = {
        "has_value": True, "value": 5, "value_text": "5.00",
        "minimum": 10, "minimum_text": "10.00", "maximum": 10, "maximum_text": "10.00",
        "target": None,
    }
    view, root = _paint("gauge", {"gaugeData": gauge})
    try:
        # maximum is not above minimum, so the drawn maximum is minimum + 1 and keeps the raw label
        assert _drawn(root) == ["5.00", "10.00", "11"]
    finally:
        view.close()


def test_kpi_value_target_and_highlight_use_their_text(qapp_fixture) -> None:
    kpi = {
        "has_value": True, "field": "F", "label": "B",
        "value": 25, "value_text": "25.00", "target": 25, "target_text": "25",
        "highlight_value": 20, "highlight_text": "20.00",
        "trend": [
            {"label": "A", "value": 22, "text": "22.00", "target": 12, "target_text": "12"},
            {"label": "B", "value": 25, "text": "25.00", "target": 25, "target_text": "25"},
        ],
    }
    view, root = _paint("kpi", {"kpiData": kpi})
    try:
        assert _drawn(root) == ["25.00", "25", "20.00"]
    finally:
        view.close()


@pytest.fixture
def qapp_fixture(app: QApplication) -> QApplication:
    return app


# ----------------------------------------------------------------- bar labels: no clipping, one padding for paint and clicks

def _invoke_value(root: QObject, name: str, *args):
    from PySide6.QtCore import Q_ARG, Q_RETURN_ARG, Qt as _Qt
    qargs = [Q_ARG("QVariant", a) for a in args]
    res = QMetaObject.invokeMethod(root, name, _Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"), *qargs)
    return res.toVariant() if hasattr(res, "toVariant") else res


def test_the_longest_formatted_bar_label_is_not_squeezed(qapp_fixture) -> None:
    series = _cats("A", "B", values=[30000000, 20000000], texts=["30,000,000.00", "20,000,000.00"])
    view, root = _paint("bar", {"series": series}, width=420, height=300)
    try:
        assert _drawn(root) == ["30,000,000.00", "20,000,000.00"]
        pad = float(_invoke_value(root, "barPadRight", series, _canvas(root).width()))
        assert pad >= float(_invoke_value(root, "barLabelWidth", "30,000,000.00")) + 6
    finally:
        view.close()


def test_a_label_past_the_forty_percent_floor_is_not_drawn_and_the_plot_stays_forty_percent(qapp_fixture) -> None:
    long_text = "9,999,999,999,999,999.00"
    series = _cats("A", "B", values=[100, 1], texts=[long_text, "1.00"])
    view, root = _paint("bar", {"series": series}, width=240, height=200)
    try:
        canvas_w = _canvas(root).width()
        pad = float(_invoke_value(root, "barPadRight", series, canvas_w))
        assert canvas_w - 38 - pad == pytest.approx(0.4 * canvas_w)  # plot kept at 40% of the width
        assert _drawn(root) == ["1.00"]  # the long label cannot fit before the edge: not drawn
    finally:
        view.close()


def _canvas(root: QObject) -> QQuickItem:
    return next(c for c in root.findChildren(QQuickItem) if c.objectName().startswith("chartCanvas_"))


def _categories_clicked(root: QObject) -> list[str]:
    from PySide6.QtCore import QObject as _QObject
    seen: list[str] = []
    _QObject.connect(root, "2categoryRequested(QString)", lambda name: seen.append(str(name)))
    return seen


@pytest.mark.parametrize("formatted", [True, False])
def test_clicks_near_the_far_end_of_the_longest_and_shortest_bars_select_their_rows(qapp_fixture, formatted: bool) -> None:
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtTest import QTest
    texts = ["30,000,000.00", "10,000,000.00"] if formatted else None
    series = _cats("A", "B", values=[30000000, 10000000], texts=texts)
    view, root = _paint("bar", {"series": series, "filterOnCategory": True, "visualName": "Bars"}, 420, 300)
    try:
        clicked = _categories_clicked(root)
        canvas = next(c for c in root.findChildren(QQuickItem) if c.objectName() == "chartCanvas_Bars")
        origin = canvas.mapToScene(QPointF(0, 0))
        width, height = int(canvas.width()), int(canvas.height())  # the paint and the click use the canvas size
        pad = float(_invoke_value(root, "barPadRight", series, width))
        plot_left = 38.0
        plot_w = width - plot_left - pad
        plot_top, plot_h = 20.0, height - 20.0 - 25.0
        step = plot_h / 2
        row_a_y = plot_top + step * 0.5
        row_b_y = plot_top + step * 1.5
        longest_end = plot_left + plot_w  # A is the largest value: its bar ends at the plot's right edge
        shortest_end = plot_left + plot_w * 10000000 / 30000000
        def click(x: float, y: float) -> None:
            QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             QPoint(int(origin.x() + x), int(origin.y() + y)))
            QGuiApplication.processEvents()
        click(longest_end - 3, row_a_y)
        assert clicked[-1:] == ["A"], clicked
        click(shortest_end - 3, row_b_y)
        assert clicked[-1:] == ["B"], clicked
        before = len(clicked)
        click(shortest_end + 8, row_b_y)  # empty space past the shortest bar: no row selected
        assert len(clicked) == before, clicked
    finally:
        view.close()


# ----------------------------------------------------------------- whole numbers only: stacked and funnel segments

def _named(root: QObject, name: str) -> list[str]:
    value = root.property(name)
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    return [str(x) for x in (value or [])]


def _stacked_rows(count: int, total: float, p_text: str, q_text: str) -> list[dict]:
    rows = []
    for index in range(count):
        rows.append({"label": f"R{index}", "value": total, "segments": [
            {"label": "p", "value": total / 3, "text": p_text},
            {"label": "q", "value": total * 2 / 3, "text": q_text},
        ]})
    return rows


def test_a_stacked_column_segment_too_wide_for_its_bar_is_not_drawn(qapp_fixture) -> None:
    # 14 columns in a 420 px chart: each bar is about 14 px wide, far narrower than the formatted number
    series = _stacked_rows(14, 30, "12,345,678,901.00", "98,765,432,109.00")
    view, root = _paint("stackedColumn", {"series": series}, 420, 300)
    try:
        assert _drawn(root) == []
    finally:
        view.close()


def test_unformatted_stacked_column_labels_are_unchanged(qapp_fixture) -> None:
    series = [{"label": f"R{i}", "value": 30, "segments": [
        {"label": "p", "value": 10}, {"label": "q", "value": 20}]} for i in range(14)]
    view, root = _paint("stackedColumn", {"series": series}, 420, 300)
    try:
        assert len(_drawn(root)) == 28  # every segment is labelled, squeezed as before
    finally:
        view.close()


def test_a_stacked_column_segment_that_fits_is_drawn_whole(qapp_fixture) -> None:
    series = _stacked_rows(2, 30, "10.00", "20.00")
    view, root = _paint("stackedColumn", {"series": series}, 420, 300)
    try:
        assert sorted(_drawn(root)) == ["10.00", "10.00", "20.00", "20.00"]
    finally:
        view.close()


def test_a_stacked_bar_segment_too_wide_for_its_bar_is_not_drawn_and_a_fitting_one_is(qapp_fixture) -> None:
    # Row A: the 9% segment is about 31 px long, too short for the formatted number; the rest fit
    series = [
        {"label": "A", "value": 100, "segments": [
            {"label": "p", "value": 9, "text": "123,456,789.00"}, {"label": "q", "value": 91, "text": "91.00"}]},
        {"label": "B", "value": 100, "segments": [
            {"label": "p", "value": 60, "text": "60.00"}, {"label": "q", "value": 40, "text": "40.00"}]},
    ]
    view, root = _paint("stackedBar", {"series": series}, 420, 300)
    try:
        assert sorted(_drawn(root)) == ["40.00", "60.00", "91.00"]
    finally:
        view.close()


def test_a_funnel_number_too_wide_for_its_segment_is_not_drawn_and_the_name_is_kept(qapp_fixture) -> None:
    # C's segment is about 20 px wide at its text line: the name fits, the 19-digit number does not
    series = [
        {"label": "A", "value": 1000, "text": "1,000.00"},
        {"label": "B", "value": 58, "text": "58.00"},
        {"label": "C", "value": 58, "text": "1,234,567,890,123.00"},
    ]
    view, root = _paint("funnel", {"series": series}, 420, 300)
    try:
        assert _named(root, "lastDrawnFunnelLabels") == ["A  1,000.00", "B  58.00", "C"]
        assert _drawn(root) == ["1,000.00", "58.00"]  # the skipped number is not recorded as drawn
    finally:
        view.close()


def _inside_funnel_check(series: list[dict], width: int, height: int) -> int:
    """Checks every drawn formatted number against the segment as painted; returns how many were drawn."""
    view, root = _paint("funnel", {"series": series}, width, height)
    try:
        image = view.grabWindow()
        ratio = image.devicePixelRatio()
        canvas = _canvas(root)
        origin = canvas.mapToScene(QPointF(0, 0))
        lines = _named(root, "lastDrawnFunnelLabels")
        recorded = _drawn(root)
        font = QFont()  # resolve "sans-serif" the way the Canvas does
        font.setStyleHint(QFont.StyleHint.SansSerif)
        font.setFamily(font.defaultFamily())
        font.setPixelSize(10)
        metrics = QFontMetricsF(font)
        # the funnel's layout in ChartCard.onPaint: pads 38 / 8 / 20 / 25
        plot_w, plot_h = canvas.width() - 46, canvas.height() - 45
        step = plot_h / len(series)
        segment_h = max(5, step * 0.76)
        centre = 38 + plot_w / 2
        biggest = max(item["value"] for item in series)
        shown = []
        for index, (item, line) in enumerate(zip(series, lines)):
            number = item["text"]
            if number not in line:
                assert not any(c.isdigit() for c in line), line  # never a shortened number
                continue
            assert line == number or line.endswith("  " + number), line
            shown.append(number)
            right = centre + metrics.horizontalAdvance(line) / 2
            left = right - metrics.horizontalAdvance(number)
            top = 20 + index * step + (step - segment_h) / 2
            top_w = plot_w * series[max(index - 1, 0)]["value"] / biggest
            bottom_w = plot_w * item["value"] / biggest
            for offset in (-4, 2):  # near the top and bottom ink rows of the 10px digits
                y = top + segment_h / 2 + offset
                half = (top_w + (bottom_w - top_w) * (y - top) / segment_h) / 2
                where = (width, height, line, offset)
                assert centre - half <= left and right <= centre + half, where
                for x in (left - 0.5, right + 0.5):  # painted pixels beside the number are the segment, not the page
                    colour = image.pixelColor(int((origin.x() + x) * ratio), int((origin.y() + y) * ratio))
                    assert min(colour.red(), colour.green(), colour.blue()) < 200, where
        assert recorded == shown
        return len(shown)
    finally:
        view.close()


@pytest.mark.parametrize("width,height", [(160, 200), (160, 360), (240, 200), (320, 240), (640, 360)])
@pytest.mark.parametrize("scale", [1, 1000, 1_000_000])
@pytest.mark.parametrize("values", [[1000, 810, 540, 270], [810, 540, 270], [270, 540, 810, 1000]])
def test_a_formatted_funnel_number_is_painted_wholly_inside_its_segment(
        qapp_fixture, width: int, height: int, scale: int, values: list[int]) -> None:
    series = [{"label": name, "value": value * scale, "text": f"{value * scale:,.2f}"}
              for name, value in zip(["North", "South", "East", "West"], values)]
    drawn = _inside_funnel_check(series, width, height)
    if width >= 320 and scale == 1:
        assert drawn == len(series)  # not passing by drawing nothing


def test_a_funnel_segment_lower_than_the_text_draws_no_formatted_number(qapp_fixture) -> None:
    series = [{"label": f"R{i}", "value": 100, "text": "100.00"} for i in range(20)]
    view, root = _paint("funnel", {"series": series}, 420, 200)
    try:
        assert _drawn(root) == []
        assert _named(root, "lastDrawnFunnelLabels") == [f"R{i}" for i in range(20)]
    finally:
        view.close()
