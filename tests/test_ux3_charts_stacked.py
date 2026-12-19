"""UX3.3: stacked and 100% charts draw their stacks and a value axis, the date-axis stacked bar fits its plot, the chart
tool notices a blank stacked plot and a missing value axis, and a long table shows that it scrolls.

Drives the real StudioController and the real ChartCard / TableCard (offscreen) on the synthetic rows of
tools/ui_charts.py. Expected figures come from the controller and the CSV, never from the paint code.
"""

from __future__ import annotations

import csv
import os
import re
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys

import pytest
from PySide6.QtCore import QSettings, QUrl
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController, _visual_measure_binding
from analytics_studio.file_import import parse_file
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))  # ui_contrast, as tools/ui_screenshots.py does

from tools import ui_charts
from tools.ui_charts import (
    CELL, COMBOS, ROOT, _Run, _find_card, _grab_item, _items, _list_property, _settle, expected_facts, make_rows,
)

TWO_MEASURE_CSV = "Region,Sales,Cost\nA,10,4\nB,5,2\n"
CHART_KINDS = {"chart": COMBOS["chart"]}


def _case(letter: str):
    return next(roles for combo, roles in COMBOS["chart"] if combo == letter)


@pytest.fixture(scope="module")
def studio():
    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication(["ux3 charts stacked"])
    with tempfile.TemporaryDirectory(prefix="ux3_charts_") as tmp:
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


def _render(studio, key: str, v_type: str, combo: str, kind: str = "chart") -> dict:
    run, charts = studio
    roles = dict(COMBOS[kind])[combo]
    run.render(key, v_type, kind, f"UX33 {key}", combo, roles, charts)
    return run.renders[-1]


def _canvas_image(run, title: str):
    card = _find_card(run.window, title)
    window_image = run.window.grabWindow()
    scale = window_image.width() / max(1, run.window.width())
    plot = next(item for item in _items(card) if item.objectName() == "chartCanvas_" + title and item.isVisible())
    return card, plot, _grab_item(plot, window_image, scale), scale


def _chromatic(image):
    """Boolean mask (rows, cols) of strongly coloured pixels (bar and area fills; greys, text and gridlines are not)."""
    import numpy as np
    from ui_contrast import image_channels

    rgb = image_channels(image)[:, :, [2, 1, 0]].astype(np.int32)
    return (rgb.max(axis=2) - rgb.min(axis=2)) >= 40


def _runs(column_mask, rgb_column) -> int:
    """Number of vertical colour bands (a band is a run of one colour, at least 6 px tall) down one pixel column."""
    bands, last, length = 0, None, 0
    for is_ink, colour in zip(column_mask, rgb_column):
        key = tuple(int(c) // 24 for c in colour) if is_ink else None
        if key == last and key is not None:
            length += 1
        else:
            if last is not None and length >= 6:
                bands += 1
            last, length = key, 1
    if last is not None and length >= 6:
        bands += 1
    return bands


def _tick_value(text: str) -> float:
    match = re.fullmatch(r"(-?[\d.]+)(K|M|bn|T|%)?", text)
    assert match, text
    scale = {"K": 1e3, "M": 1e6, "bn": 1e9, "T": 1e12, "%": 1.0, None: 1.0}[match.group(2)]
    return float(match.group(1)) * scale


# ------------------------------------------------------------------ two values with no axis: one stack, two segments

def test_controller_two_values_no_axis_is_one_stack_with_a_segment_per_value(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(["ux3 stacked data"])
    source = tmp_path / "sales.csv"
    source.write_text(TWO_MEASURE_CSV, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    for visual_type in ("stackedColumn", "stackedBar", "column100", "bar100", "stackedArea", "area100"):
        title = f"{visual_type} values"
        controller.add_visual(visual_type, title, 40, 40, 360, 240)
        controller.add_field_to_well("Y-axis", "Sales")
        controller.add_field_to_well("Y-axis", "Cost")
        series = controller.visualSeries(title)
        assert len(series) == 1, visual_type
        assert series[0]["value"] == 21.0
        assert [(s["label"], s["value"]) for s in series[0]["segments"]] == [("Sales", 15.0), ("Cost", 6.0)]
    # the clustered types keep one row per value (UX2.2)
    controller.add_visual("column", "clustered values", 40, 40, 360, 240)
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    assert [(i["label"], i["value"]) for i in controller.visualSeries("clustered values")] == [
        ("Sales", 15.0), ("Cost", 6.0)]


@pytest.mark.parametrize("v_type", ["stackedColumn", "stackedBar", "column100", "bar100"])
def test_measure_by_category_without_legend_draws_a_stack_per_category(studio, v_type) -> None:
    """A measure with an axis and no Legend gives rows without segments: the stack paint must still draw them."""
    run, _ = studio
    run.clear()
    table = run.controller._project["model"]["tables"][0]["name"]
    if not any(m.get("name") == "UX33 Total" for m in run.controller._project["model"].get("measures", [])):
        assert run.controller.create_measure("UX33 Total", f"SUM('{table}'[Sales])")
    title = f"UX33 measure {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well(ui_charts.well_for(v_type, "category"), "Region")
    run.controller.add_field_to_well(ui_charts.well_for(v_type, "value"), _visual_measure_binding("UX33 Total"))
    _settle(run.app, 0.6)
    series = run.controller.visualSeries(title)
    assert len(series) == 4 and not any(item.get("segments") for item in series)
    card, plot, image, scale = _canvas_image(run, title)
    mask = _chromatic(image)
    assert mask.mean() > 0.1, mask.mean()  # drawn bars, not a blank plot
    run.clear()


@pytest.mark.parametrize("key,v_type", [("stacked_column", "stackedColumn"), ("column_100", "column100")])
def test_two_value_stacked_column_draws_two_segments_with_height(studio, key, v_type) -> None:
    run, _ = studio
    run.clear()
    title = f"UX33 {key} D"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    for role, field in _case("D"):
        run.controller.add_field_to_well(ui_charts.well_for(v_type, role), field)
    _settle(run.app, 0.6)
    card, plot, image, scale = _canvas_image(run, title)
    series = run.controller.visualSeries(title)
    assert len(series) == 1 and len(series[0]["segments"]) == 2
    mask = _chromatic(image)
    import numpy as np
    from ui_contrast import image_channels

    rgb = image_channels(image)[:, :, [2, 1, 0]]
    cols = np.flatnonzero(mask.sum(axis=0) > image.height() * 0.3)
    assert cols.size, "the plot is blank"
    centre = int(cols[cols.size // 2])
    assert _runs(mask[:, centre], rgb[:, centre]) == 2
    run.clear()


@pytest.mark.parametrize("key,v_type", [("stacked_bar", "stackedBar"), ("bar_100", "bar100")])
def test_two_value_stacked_bar_draws_two_segments_with_width(studio, key, v_type) -> None:
    run, _ = studio
    run.clear()
    title = f"UX33 {key} D"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    for role, field in _case("D"):
        run.controller.add_field_to_well(ui_charts.well_for(v_type, role), field)
    _settle(run.app, 0.6)
    card, plot, image, scale = _canvas_image(run, title)
    assert len(run.controller.visualSeries(title)[0]["segments"]) == 2
    import numpy as np
    from ui_contrast import image_channels

    mask = _chromatic(image)
    rgb = image_channels(image)[:, :, [2, 1, 0]]
    rows = np.flatnonzero(mask.sum(axis=1) > image.width() * 0.3)
    assert rows.size, "the plot is blank"
    centre = int(rows[rows.size // 2])
    assert _runs(mask[centre, :], rgb[centre, :]) == 2
    run.clear()


# ------------------------------------------------------------------ value axis

def test_stacked_column_and_bar_draw_value_axis_numbers(studio) -> None:
    for key, v_type in (("stacked_column", "stackedColumn"), ("stacked_bar", "stackedBar")):
        for combo in ("A", "C"):
            record = _render(studio, key, v_type, combo)
            ticks = record["value_tick_texts"]
            assert len(ticks) >= 3, (key, combo, ticks)
            assert ticks[0] == "0"
            assert "value_axis_missing" not in record["findings"], (key, combo)
            values = [_tick_value(text) for text in ticks]
            assert values == sorted(values)


def test_hundred_percent_charts_show_0_to_100_percent(studio) -> None:
    for key, v_type in (("column_100", "column100"), ("bar_100", "bar100")):
        for combo in ("A", "C"):
            ticks = _render(studio, key, v_type, combo)["value_tick_texts"]
            assert ticks[0] == "0%" and ticks[-1] == "100%", (key, combo, ticks)
            assert all(text.endswith("%") for text in ticks)


# ------------------------------------------------------------------ date axis stacked bar fits the plot

def test_stacked_bar_date_axis_ends_inside_the_plot(studio) -> None:
    run, _ = studio
    record = _render(studio, "stacked_bar", "stackedBar", "C")
    title = record["title"]
    run.clear()
    run.controller.add_visual("stackedBar", title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    for role, field in _case("C"):
        run.controller.add_field_to_well(ui_charts.well_for("stackedBar", role), field)
    _settle(run.app, 0.6)
    card, plot, image, scale = _canvas_image(run, title)
    series = run.controller.visualSeries(title)
    largest_stack = max(item["value"] for item in series)
    ticks = [_tick_value(text) for text in _list_property(card, "valueTickTexts")]
    assert ticks and ticks[-1] >= largest_stack, (ticks, largest_stack)
    mask = _chromatic(image)
    cols = [int(c) for c in mask.any(axis=0).nonzero()[0]]
    plot_right = (plot.width() - 8) * scale
    assert max(cols) <= plot_right, (max(cols), plot_right)
    run.clear()


# ------------------------------------------------------------------ the chart tool

def _fake(type_id: str, combo: str, ink: float) -> dict:
    return {"type_id": type_id, "combo": combo, "rendered": True, "findings": [], "finding_detail": {},
            "colours": {"ink_fraction": ink}}


def test_plot_blank_vs_twin_fires_on_a_blank_stacked_plot_only() -> None:
    broken = [_fake("column", "D", 0.31), _fake("stackedColumn", "D", 0.019)]
    assert ui_charts.twin_findings(broken) == 1
    assert "plot_blank_vs_twin" in broken[1]["findings"]
    assert "0.019" in broken[1]["finding_detail"]["plot_blank_vs_twin"] and "0.31" in broken[1]["finding_detail"]["plot_blank_vs_twin"]
    fixed = [_fake("column", "D", 0.31), _fake("stackedColumn", "D", 0.37), _fake("column100", "D", 0.40)]
    assert ui_charts.twin_findings(fixed) == 0


def test_value_axis_missing_fires_when_no_tick_text_and_not_on_the_fixed_chart(studio, monkeypatch) -> None:
    fixed = _render(studio, "stacked_column", "stackedColumn", "A")
    assert "value_axis_missing" not in fixed["findings"]
    monkeypatch.setattr(ui_charts, "_list_property", lambda item, name: [])
    broken = _render(studio, "stacked_column", "stackedColumn", "A")
    assert "value_axis_missing" in broken["findings"]


def test_real_stacked_renders_have_no_blank_plot_finding(studio) -> None:
    run, _ = studio
    records = [_render(studio, key, v_type, "D") for key, v_type in
               (("clustered_column", "column"), ("stacked_column", "stackedColumn"), ("column_100", "column100"),
                ("clustered_bar", "bar"), ("stacked_bar", "stackedBar"), ("bar_100", "bar100"))]
    assert ui_charts.twin_findings(records) == 0, [r["finding_detail"] for r in records]


# ------------------------------------------------------------------ table

def test_table_last_row_is_reachable_and_the_scrollbar_is_visible(studio) -> None:
    run, _ = studio
    run.clear()
    title = "UX33 table"
    run.controller.add_visual("table", title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    # UX6.1 CG-009: a table groups by its text columns, so the Region table has 4 rows; OrderDate gives more than 50 rows to scroll
    for field in ("OrderDate", "Sales"):
        run.controller.add_field_to_well("Fields", field)
    _settle(run.app, 0.6)
    card = _find_card(run.window, title)
    assert card is not None
    flick = next(item for item in _items(card) if item.objectName() == "tableScroll_" + title)
    bar = next(item for item in _items(card) if item.objectName() == "tableVScroll_" + title)
    assert flick.property("contentHeight") > flick.height()
    assert bar.isVisible() and bar.property("opacity") > 0.99  # AlwaysOn: the table shows that it scrolls
    assert 0 < bar.property("size") < 1
    flick.setProperty("contentY", flick.property("contentHeight") - flick.height())
    _settle(run.app, 0.3)
    last = next(item for item in _items(card) if item.objectName() == f"tableRow_{title}_49")
    bottom = last.mapToItem(flick, 0, last.height()).y()
    assert bottom <= flick.height() + 0.5, (bottom, flick.height())  # fully visible after scrolling to the end
    run.clear()


def _table_card(run, title: str, fields: list[str]):
    run.clear()
    run.controller.add_visual("table", title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    for field in fields:
        run.controller.add_field_to_well("Fields", field)
    _settle(run.app, 0.6)
    card = _find_card(run.window, title)
    assert card is not None
    items = list(_items(card))
    pick = lambda name: next(item for item in items if item.objectName() == name + title)  # noqa: E731
    return card, pick("tableScroll_"), pick("tableVScroll_"), pick("tableHScroll_")


def _rect_in(item, flick):
    top_left = item.mapToItem(flick, 0, 0)
    return top_left.x(), top_left.y(), top_left.x() + item.width(), top_left.y() + item.height()


def _overlap(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def test_table_few_columns_shows_only_the_vertical_bar(studio) -> None:
    run, _ = studio
    card, flick, vbar, hbar = _table_card(run, "UX33 narrow", ["OrderDate", "Sales"])  # UX6.1 CG-009: 50+ rows, grouped by date
    assert flick.property("contentHeight") > flick.height()
    assert flick.property("contentWidth") <= flick.width() + 0.5
    assert vbar.isVisible() and vbar.property("opacity") > 0.99
    assert not hbar.isVisible()  # no horizontal overflow, so no strip across the last row
    run.clear()


def test_table_many_columns_shows_the_horizontal_bar_without_covering_a_row(studio) -> None:
    run, _ = studio
    title = "UX33 wide"
    card, flick, vbar, hbar = _table_card(
        run, title, ["Region", "Product", "Channel", "OrderDate", "Units", "Sales", "Cost"])
    assert flick.property("contentWidth") > flick.width() + 0.5
    assert hbar.isVisible() and hbar.property("opacity") > 0.99
    assert vbar.isVisible()
    flick.setProperty("contentY", flick.property("contentHeight") - flick.height())
    _settle(run.app, 0.3)
    last = next(item for item in _items(card) if item.objectName() == f"tableRow_{title}_49")
    last_rect = _rect_in(last, flick)
    assert not _overlap(last_rect, _rect_in(hbar, flick)), (last_rect, _rect_in(hbar, flick))
    # the last column's text stops before the vertical bar
    texts = [item for item in _items(last) if item.metaObject().className().startswith("QQuickText")]
    assert texts
    vbar_rect = _rect_in(vbar, flick)
    right_most = max(texts, key=lambda t: _rect_in(t, flick)[0])
    assert _rect_in(right_most, flick)[2] <= vbar_rect[0] + 0.5 or not _overlap(
        _rect_in(right_most, flick), vbar_rect), (_rect_in(right_most, flick), vbar_rect)
    run.clear()
