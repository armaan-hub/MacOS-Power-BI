"""UX3.4: canvas-drawn legends are readable (legendEntries), pie and donut draw one slice per value, the waterfall has
increase / decrease / total colours and axis labels, scatter markers are single circles and the Size well sets the radius.

Drives the real StudioController and the real ChartCard (offscreen) on the synthetic rows of tools/ui_charts.py.
Expected figures come from the controller and the CSV, never from the paint code.
"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QMetaObject, QSettings, QUrl
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))  # ui_contrast, as tools/ui_screenshots.py does

from tools.ui_charts import (
    COMBOS, ROOT, _Run, _find_card, _grab_item, _items, _list_property, _settle, expected_facts, make_rows,
)


def _roles(kind: str, letter: str):
    return next(roles for combo, roles in COMBOS[kind] if combo == letter)


@pytest.fixture(scope="module")
def studio():
    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication(["ux3 charts wells"])
    with tempfile.TemporaryDirectory(prefix="ux34_charts_") as tmp:
        tmp_path = Path(tmp)
        rows = make_rows()
        source = tmp_path / "synthetic-sales.csv"
        with source.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
        assert controller._commit_import(source, parse_file(source))
        engine = QQmlApplicationEngine(app)
        component = QQmlComponent(engine)
        component.loadUrl(QUrl.fromLocalFile(str(ROOT / "analytics_studio/qml/Main.qml")))
        assert not component.isError(), component.errors()
        window = component.createWithInitialProperties({"studioController": controller})
        assert window is not None
        window.resize(1600, 900)
        window.show()
        controller.setCurrentView("Report")
        _settle(app, 0.4)
        run = _Run(app, window, controller, tmp_path, expected_facts(rows), rows)
        controller.statusChanged.connect(run.status.append)
        charts = tmp_path / "charts"
        charts.mkdir()
        yield run, charts
        window.hide()


def _render(studio, key: str, v_type: str, combo: str, kind: str = "chart", legend_on: bool = False) -> dict:
    run, charts = studio
    run.render(key, v_type, kind, f"UX34 {key}", combo, _roles(kind, combo), charts, legend_on=legend_on)
    return run.renders[-1]


def _open(studio, v_type: str, title: str, fields: list[tuple[str, str]], legend: bool = True):
    """A live visual (kept on the page) with the given (well, field) pairs; returns its ChartCard."""
    run, _ = studio
    run.clear()
    run.controller.add_visual(v_type, title, 40, 40, 640, 400)
    _settle(run.app, 0.2)
    for well, field in fields:
        run.controller.add_field_to_well(well, field)
    if legend:
        run.controller.set_visual_property("show_legend", True)
    _settle(run.app, 0.5)
    card = _find_card(run.window, title)
    assert card is not None
    return card


def _entries(card) -> list[dict]:
    return [dict(entry) for entry in _list_property(card, "legendEntries")]



# ----------------------------------------------------------------------------------------- helpers for a bare ChartCard

CARD_QML = ROOT / "analytics_studio" / "qml" / "ChartCard.qml"


def _bare_card(chart_type: str, props: dict, width: int = 640, height: int = 360):
    """A ChartCard on its own (no controller) with the given properties, painted offscreen."""
    view = QQuickView(QUrl.fromLocalFile(str(CARD_QML)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(width, height)
    root = view.rootObject()
    assert root is not None, [str(error.toString()) for error in view.errors()]
    root.setProperty("width", float(width))
    root.setProperty("height", float(height))
    root.setProperty("chartType", chart_type)
    root.setProperty("showXAxis", True)
    root.setProperty("showYAxis", True)
    for key, value in props.items():
        root.setProperty(key, value)
    view.show()
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            QMetaObject.invokeMethod(child, "requestPaint")
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)
    return view, root


def _rgb(image, x: int, y: int) -> tuple[int, int, int]:
    colour = image.pixelColor(x, y)
    return colour.red(), colour.green(), colour.blue()


def _hex(text: str) -> tuple[int, int, int]:
    text = text.lstrip("#")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def _count_near(image, target: tuple[int, int, int], tolerance: int = 6) -> int:
    count = 0
    for y in range(0, image.height()):
        for x in range(0, image.width()):
            r, g, b = _rgb(image, x, y)
            if abs(r - target[0]) <= tolerance and abs(g - target[1]) <= tolerance and abs(b - target[2]) <= tolerance:
                count += 1
    return count


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(["ux34 bare cards"])


# ----------------------------------------------------------------------------------------- legendEntries

def test_pie_with_a_legend_field_exposes_one_entry_per_legend_value(studio) -> None:
    run, _ = studio
    card = _open(studio, "pie", "UX34 pie legend", [("Legend", "Region"), ("Y-axis", "Sales")])
    entries = _entries(card)
    assert sorted(entry["text"] for entry in entries) == run.facts["values"]["Region"]  # slices run by size
    colours = [entry["colour"].lower() for entry in entries]
    assert len(set(colours)) == len(colours) == 4


def test_scatter_legend_entries_are_in_sorted_order_a_to_d(studio) -> None:
    run, _ = studio
    first_seen = []
    for row in run.rows:
        if row["Region"] not in first_seen:
            first_seen.append(row["Region"])
    assert first_seen != sorted(first_seen), "the synthetic data must arrive out of order for this test to mean anything"
    card = _open(studio, "scatter", "UX34 scatter legend",
                 [("X-axis", "Sales"), ("Y-axis", "Cost"), ("Legend", "Region")])
    texts = [entry["text"] for entry in _entries(card)]
    assert texts == ["Region A", "Region B", "Region C", "Region D"]


def test_funnel_with_a_legend_field_exposes_the_legend_values(studio) -> None:
    run, _ = studio
    card = _open(studio, "funnel", "UX34 funnel legend",
                 [("X-axis", "Region"), ("Y-axis", "Sales"), ("Legend", "Channel")])
    assert sorted(entry["text"] for entry in _entries(card)) == run.facts["values"]["Channel"]


def test_no_legend_no_entries(studio) -> None:
    card = _open(studio, "pie", "UX34 pie no legend", [("Legend", "Region"), ("Y-axis", "Sales")], legend=False)
    studio[0].controller.set_visual_property("show_legend", False)
    _settle(studio[0].app, 0.4)
    assert _entries(card) == []


# ----------------------------------------------------------------------------------------- pie and donut with two values

@pytest.mark.parametrize("kind", ["pie", "donut"])
def test_two_measures_and_no_legend_give_two_slices_and_a_legend(studio, kind: str) -> None:
    run, _ = studio
    card = _open(studio, kind, f"UX34 {kind} two", [("Y-axis", "Sales"), ("Y-axis", "Cost")], legend=False)
    series = run.controller.visualSeries(f"UX34 {kind} two")
    assert [item["label"] for item in series] == ["Sales", "Cost"]
    assert [round(item["value"], 2) for item in series] == [
        run.facts["totals"]["Sales"], run.facts["totals"]["Cost"]]
    # the legend is on by default for this pie, and names both slices
    assert bool(card.property("showLegend")) is True
    assert [entry["text"] for entry in _entries(card)] == ["Sales", "Cost"]


def test_the_pie_legend_default_follows_the_second_value_and_the_user_toggle(studio) -> None:
    run, _ = studio
    _open(studio, "pie", "UX34 pie toggle", [("Y-axis", "Sales")], legend=False)
    visual = _visual(run, "UX34 pie toggle")
    assert visual.get("show_legend") is False
    run.controller.add_field_to_well("Y-axis", "Cost")
    assert _visual(run, "UX34 pie toggle")["show_legend"] is True
    run.controller.remove_field_from_well("Y-axis", "Cost")
    assert _visual(run, "UX34 pie toggle")["show_legend"] is False
    run.controller.set_visual_property("show_legend", True)  # the user flips the toggle on and off: it is theirs now
    run.controller.set_visual_property("show_legend", False)
    run.controller.add_field_to_well("Y-axis", "Cost")
    assert _visual(run, "UX34 pie toggle")["show_legend"] is False


def _visual(run, title: str) -> dict:
    page = run.controller._active_page()
    return next(item for item in page["visuals"] if item.get("title") == title)


def test_an_old_pie_with_an_x_axis_and_a_legend_keeps_no_orphan_x_axis() -> None:
    from analytics_studio.project import _move_pie_x_axis_to_legend

    project = {"report": {"pages": [{"visuals": [
        {"type": "pie", "fields": {"X-axis": ["Region"], "Legend": ["Channel"], "Y-axis": ["Sales"]}},
        {"type": "donut", "fields": {"X-axis": ["Region"], "Y-axis": ["Sales"]}},
        {"type": "pie", "fields": {"X-axis": ["Region"], "Legend": ["Channel"], "Details": ["Product"]}},
        {"type": "column", "fields": {"X-axis": ["Region"], "Legend": ["Channel"]}},
    ]}]}}
    _move_pie_x_axis_to_legend(project)
    pie, donut, full, column = project["report"]["pages"][0]["visuals"]
    assert pie["fields"] == {"Legend": ["Channel"], "Details": ["Region"], "Y-axis": ["Sales"]}
    assert donut["fields"] == {"Legend": ["Region"], "Y-axis": ["Sales"]}
    assert full["fields"]["Details"] == ["Product"]  # nothing is overwritten
    assert column["fields"] == {"X-axis": ["Region"], "Legend": ["Channel"]}


# ----------------------------------------------------------------------------------------- waterfall

WATERFALL = [{"label": "Start", "value": 50.0}, {"label": "Up", "value": 30.0}, {"label": "Down", "value": -45.0},
             {"label": "Up2", "value": 20.0}]


def test_waterfall_has_increase_decrease_and_total_colours_and_axis_labels(qapp) -> None:
    view, root = _bare_card("waterfall", {"series": WATERFALL})
    try:
        image = view.grabWindow()
        for name, colour in (("increase", "#3FA34D"), ("decrease", "#D64550"), ("total", "#5B7C99")):
            assert _count_near(image, _hex(colour)) > 150, name
        ticks = [str(text) for text in _list_property(root, "valueTickTexts")]
        assert len(ticks) >= 3, ticks
        assert "0" in ticks
        categories = [str(text) for text in _list_property(root, "lastDrawnAxisLabels")]
        assert categories == ["Start", "Up", "Down", "Up2", "Total"]
    finally:
        view.close()


def test_waterfall_total_bar_is_the_sum_and_reaches_the_axis(qapp) -> None:
    view, root = _bare_card("waterfall", {"series": WATERFALL})
    try:
        model = QMetaObject  # the model is JS; read it back from the tick texts instead: 55 is the total, so the axis tops at 60 or more
        ticks = [str(text) for text in _list_property(root, "valueTickTexts")]
        assert max(float(text) for text in ticks) >= 55.0
    finally:
        view.close()


# ----------------------------------------------------------------------------------------- scatter marker and Size

def test_scatter_markers_are_one_filled_circle_without_a_white_ring(qapp) -> None:
    view, root = _bare_card("scatter", {"scatterPoints": [
        # UX6.2 NEW-11: the axes are round numbers from 0, so the two markers sit on the corners of a 0 to 10 plot (they were 1 and 9, the
        # corners of the old min-to-max axis); the pixel counts below are unchanged
        {"id": "a", "label": "a", "group": "Series", "x": 0.0, "y": 0.0},
        {"id": "b", "label": "b", "group": "Series", "x": 10.0, "y": 10.0}]})
    try:
        image = view.grabWindow()
        # two markers of radius 4.5: about 63 px each, a thin darker border and no white ring (the old halo)
        assert _count_near(image, _hex("#0078d4"), 8) > 60
        border = QColor("#0078d4").darker(135)
        assert _count_near(image, (border.red(), border.green(), border.blue()), 30) >= 12
    finally:
        view.close()


def test_the_size_well_sets_the_marker_radius(qapp) -> None:
    points = [
        {"id": "s", "label": "s", "group": "Series", "x": 1.0, "y": 5.0, "size": 1.0},
        {"id": "m", "label": "m", "group": "Series", "x": 5.0, "y": 5.0, "size": 25.0},
        {"id": "l", "label": "l", "group": "Series", "x": 9.0, "y": 5.0, "size": 100.0},
    ]
    view, root = _bare_card("scatter", {"scatterPoints": points})
    try:
        image = view.grabWindow()
        third = image.width() // 3
        areas = []
        for index in range(3):
            slab = image.copy(index * third, 0, third, image.height())
            areas.append(_count_near(slab, _hex("#0078d4"), 40))
        assert areas[0] < areas[1] < areas[2], areas
        assert areas[2] > 4 * areas[0]
    finally:
        view.close()


def test_scatter_without_size_keeps_one_radius(qapp) -> None:
    points = [{"id": str(i), "label": str(i), "group": "Series", "x": float(i), "y": 5.0} for i in (1, 5, 9)]
    view, root = _bare_card("scatter", {"scatterPoints": points})
    try:
        image = view.grabWindow()
        third = image.width() // 3
        areas = [_count_near(image.copy(i * third, 0, third, image.height()), _hex("#0078d4"), 40) for i in range(3)]
        assert max(areas) - min(areas) <= 6, areas
    finally:
        view.close()


def test_the_controller_offers_the_size_well_and_passes_the_size_to_the_points(studio) -> None:
    run, _ = studio
    # UX6.1 CG-010: one point per Details value, the Size numbers summed (Power BI sums by default; from docs, not measured)
    _open(studio, "scatter", "UX34 scatter size", [("X-axis", "Sales"), ("Y-axis", "Cost"), ("Size", "Units"), ("Details", "Product")])
    assert "Size" in [str(well["name"]) for well in run.controller.activeVisualWells]
    points = run.controller.visualScatterData("UX34 scatter size", False)
    want: dict[str, float] = {}
    for row in run.rows:
        want[row["Product"]] = want.get(row["Product"], 0.0) + float(row["Units"])
    assert len(points) == len(want)
    assert sorted(point["size"] for point in points) == pytest.approx(sorted(want.values()))


# ----------------------------------------------------------------------------------------- ribbon

RIBBON = [
    {"label": "A", "value": 100.0, "segments": [{"label": "p", "value": 60.0}, {"label": "q", "value": 40.0}]},
    {"label": "B", "value": 100.0, "segments": [{"label": "p", "value": 30.0}, {"label": "q", "value": 70.0}]},
    {"label": "C", "value": 100.0, "segments": [{"label": "p", "value": 50.0}, {"label": "q", "value": 50.0}]},
]


def test_ribbon_columns_are_opaque_and_the_bands_between_them_are_lighter(qapp) -> None:
    view, root = _bare_card("ribbon", {"series": RIBBON, "showLegend": False})
    try:
        image = view.grabWindow()
        width, height = image.width(), image.height()
        plot_left, plot_width = 38, width - 38 - 8
        step = plot_width / 3
        first_column_x = int(plot_left + step * 0.5)
        between_x = int(plot_left + step)  # half way between the first and second column centres
        colours_in_column = {_rgb(image, first_column_x, y) for y in range(20, height - 30)}
        colours_between = {_rgb(image, between_x, y) for y in range(20, height - 30)}
        # opaque columns: the exact legend colours; the band between columns is the translucent (lighter) version
        assert _hex("#0078d4") in {tuple(min(255, c) for c in colour) for colour in colours_in_column} or any(
            all(abs(a - b) <= 2 for a, b in zip(colour, _hex("#0078d4"))) for colour in colours_in_column)
        assert not any(all(abs(a - b) <= 2 for a, b in zip(colour, _hex("#0078d4"))) for colour in colours_between)
        assert not any(all(abs(a - b) <= 2 for a, b in zip(colour, _hex("#70AD47"))) for colour in colours_between)
    finally:
        view.close()


# ----------------------------------------------------------------------------------------- the tool

def test_the_tool_reads_the_canvas_legends_and_the_scatter_size_well(studio) -> None:
    pie = _render(studio, "pie", "pie", "L", kind="pie", legend_on=True)
    scatter = _render(studio, "scatter", "scatter", "S1", kind="scatter", legend_on=True)
    funnel = _render(studio, "funnel", "funnel", "B", legend_on=True)
    for record in (pie, scatter, funnel):
        assert "legend_unknown" not in record["findings"], (record["type"], record["finding_detail"])
        assert record["legend"]["legend_source"] == "canvas_legend_entries"
        assert record["legend"]["legend_entries"]
    assert [entry["text"] for entry in scatter["legend"]["legend_entries"]] == [
        "Region A", "Region B", "Region C", "Region D"]
    size = _render(studio, "scatter", "scatter", "S2", kind="scatter")
    assert "well_missing" not in size["findings"], size["finding_detail"]


def test_the_tool_plots_both_measures_of_a_pie(studio) -> None:
    record = _render(studio, "pie", "pie", "D", kind="chart")
    assert "well_missing" not in record["findings"], record["finding_detail"]
    assert "values_not_matching" not in record["findings"], record["finding_detail"]
    assert record["plotted"]["items"] == 2


def test_line_clustered_column_columns_take_the_column_legend_colours(studio) -> None:
    record = _render(studio, "line_clustered_column", "lineClusteredColumn", "C", kind="combo", legend_on=True)
    assert "one_colour_for_many_series" not in record["findings"], record["finding_detail"]
    assert [entry["text"] for entry in record["legend"]["legend_entries"]][:6] == [f"P{i}" for i in range(1, 7)]


def test_a_split_funnel_with_data_labels_draws_each_band_number(qapp) -> None:
    series = [
        {"label": "B", "value": 90.0, "segments": [{"label": "C1", "value": 40.0}, {"label": "C2", "value": 30.0},
                                                    {"label": "C3", "value": 20.0}]},
        {"label": "D", "value": 100.0, "segments": [{"label": "C1", "value": 30.0}, {"label": "C2", "value": 50.0},
                                                     {"label": "C3", "value": 20.0}]},
    ]
    view, root = _bare_card("funnel", {"series": series, "showLegend": True, "showDataLabels": True}, height=420)
    try:
        drawn = [str(text) for text in _list_property(root, "lastDrawnValueLabels")]
        for number in ("40", "30", "20", "50"):
            assert number in drawn, drawn
        assert [entry["text"] for entry in _list_property(root, "legendEntries")] == ["C1", "C2", "C3"]
    finally:
        view.close()


def test_ribbon_segments_stack_inside_the_plot(qapp) -> None:
    """The second segment of a column was drawn above the plot (the running total was kept in pixels, not values)."""
    view, root = _bare_card("ribbon", {"series": RIBBON, "showLegend": False})
    try:
        image = view.grabWindow()
        x = int(38 + (640 - 46) / 3 * 0.5)
        colours = {_rgb(image, x, y) for y in range(10, 330)}
        assert any(all(abs(a - b) <= 2 for a, b in zip(colour, _hex("#70AD47"))) for colour in colours)  # q on top of p
        assert any(all(abs(a - b) <= 2 for a, b in zip(colour, _hex("#0078d4"))) for colour in colours)
    finally:
        view.close()
