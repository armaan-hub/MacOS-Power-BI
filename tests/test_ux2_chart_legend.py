"""UX2.1: the Legend well splits clustered column, clustered bar, line, area and funnel charts, and pie and donut slices.

Drives the real StudioController on synthetic rows. The expected sums are computed by hand from the CSV below.
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController, _visual_measure_binding
from analytics_studio.file_import import parse_file

# Region A..D, Channel C1..C3. Hand sums by (Region, Channel), Sales:
#   A: C1 10, C2 20, C3 30 (60)   B: C1 1, C2 2+3=5, C3 none (6)   C: C3 5 only (5)   D: C1 7 only (7)
F1_CSV = (
    "Region,Channel,ChannelNo,Sales\n"
    "A,C1,3,10\nA,C2,1,20\nA,C3,2,30\n"
    "B,C1,3,1\nB,C2,1,2\nB,C2,1,3\n"
    "C,C3,2,5\n"
    "D,C1,3,7\n"
)
# F1 plus one row with a blank Channel (a blank member of the legend, sorted first like the stacked charts)
F2_CSV = F1_CSV + "B,,9,4\n"
# Slices by Channel, Sales: C1 10+1+7=18, C2 20+2+3=25, C3 30+5=35
PIE_SLICES = [("C1", 18.0), ("C2", 25.0), ("C3", 35.0)]
# The clustered shape for Region on the axis, Channel in the legend: (total, [(legend, value, empty)]).
# A missing combination is an empty slot in every category, not a dropped bar.
CLUSTERED = {
    "A": (60.0, [("C1", 10.0, False), ("C2", 20.0, False), ("C3", 30.0, False)]),
    "B": (6.0, [("C1", 1.0, False), ("C2", 5.0, False), ("C3", 0.0, True)]),
    "C": (5.0, [("C1", 0.0, True), ("C2", 0.0, True), ("C3", 5.0, False)]),
    "D": (7.0, [("C1", 7.0, False), ("C2", 0.0, True), ("C3", 0.0, True)]),
}
CLUSTERED_TYPES = ["column", "bar", "line", "area", "funnel"]
# Today's output without a Legend field, recorded before the fix. bar, funnel, pie and donut order the Sales path by
# value (largest first); the measure path orders by label. The legend split keeps each type's own order.
ALPHA = [("A", 60.0), ("B", 6.0), ("C", 5.0), ("D", 7.0)]
BY_VALUE = [("A", 60.0), ("D", 7.0), ("B", 6.0), ("C", 5.0)]
# UX5.5 CG-001: column and a measure on bar and funnel are sorted by value, largest first (Learn, "Change how a chart is sorted";
# from docs, not measured); line, area, pie and donut on a measure keep their order here
PLAIN = {
    ("column", "Sales"): BY_VALUE, ("column", "measure"): BY_VALUE,
    ("line", "Sales"): ALPHA, ("line", "measure"): ALPHA,
    ("area", "Sales"): ALPHA, ("area", "measure"): ALPHA,
    ("bar", "Sales"): BY_VALUE, ("bar", "measure"): BY_VALUE,
    ("funnel", "Sales"): BY_VALUE, ("funnel", "measure"): BY_VALUE,
    # UX6.1 CG-001: a measure on a pie or donut is sorted largest first like a column (Learn, "Change how a chart is sorted", from docs, not measured)
    ("pie", "Sales"): BY_VALUE, ("pie", "measure"): BY_VALUE,
    ("donut", "Sales"): BY_VALUE, ("donut", "measure"): BY_VALUE,
}
MEASURE = _visual_measure_binding("Total Sales")


def _controller(tmp_path: Path, csv_text: str) -> StudioController:
    app = QApplication.instance() or QApplication(["ux2 legend tests"])
    source = tmp_path / "sales.csv"
    source.write_text(csv_text, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "ux2.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    assert controller.create_measure("Total Sales", "SUM(sales[Sales])")
    return controller


def _chart(controller: StudioController, visual_type: str, title: str, fields: list[tuple[str, str]]) -> list:
    controller.add_visual(visual_type, title, 40, 40, 360, 240)
    for well, field in fields:
        controller.add_field_to_well(well, field)
    return controller.visualSeries(title)


def _visual(controller: StudioController, title: str) -> dict:
    return next(item for item in controller.activeVisualObjects if item["title"] == title)


def _keyed(series: list) -> dict:
    return {
        item["label"]: (
            item["value"],
            [(segment["label"], segment["value"], bool(segment.get("empty"))) for segment in item.get("segments", [])],
        )
        for item in series
    }


def _pairs(series: list) -> list:
    return [(item["label"], item["value"]) for item in series]


def test_clustered_types_split_by_legend_with_sales_and_measure(tmp_path: Path) -> None:
    controller = _controller(tmp_path, F1_CSV)
    for visual_type in CLUSTERED_TYPES:
        for value_field in ("Sales", MEASURE):
            legend = _chart(controller, visual_type, f"{visual_type} legend {value_field}", [
                ("X-axis", "Region"), ("Y-axis", value_field), ("Legend", "Channel"),
            ])
            assert _keyed(legend) == CLUSTERED, (visual_type, value_field)
            plain = _chart(controller, visual_type, f"{visual_type} plain {value_field}", [
                ("X-axis", "Region"), ("Y-axis", value_field),
            ])
            assert [label for label, _ in _pairs(legend)] == [label for label, _ in _pairs(plain)], (
                visual_type, value_field,
            )


def test_pie_and_donut_slices_come_from_the_legend(tmp_path: Path) -> None:
    controller = _controller(tmp_path, F1_CSV)
    for visual_type in ("pie", "donut"):
        for value_field in ("Sales", MEASURE):
            series = _chart(controller, visual_type, f"{visual_type} {value_field}", [
                ("Y-axis", value_field), ("Legend", "Channel"),
            ])
            assert dict(_pairs(series)) == dict(PIE_SLICES), (visual_type, value_field)
            assert all(item["label"] != "(Blank)" for item in series)
    # with both an axis and a legend, the legend gives the slices (as the stacked rule does): the axis is ignored
    series = _chart(controller, "pie", "pie with axis", [
        ("X-axis", "Region"), ("Y-axis", "Sales"), ("Legend", "Channel"),
    ])
    assert dict(_pairs(series)) == dict(PIE_SLICES)


def test_adding_a_legend_turns_it_on_unless_the_user_turned_it_off(tmp_path: Path) -> None:
    controller = _controller(tmp_path, F1_CSV)
    _chart(controller, "column", "no legend", [("X-axis", "Region"), ("Y-axis", "Sales")])
    assert _visual(controller, "no legend")["show_legend"] is False

    _chart(controller, "column", "with legend", [("X-axis", "Region"), ("Y-axis", "Sales"), ("Legend", "Channel")])
    assert _visual(controller, "with legend")["show_legend"] is True
    controller.remove_field_from_well("Legend", "Channel")
    assert _visual(controller, "with legend")["show_legend"] is False
    controller.add_field_to_well("Legend", "Channel")
    assert _visual(controller, "with legend")["show_legend"] is True

    _chart(controller, "column", "user off", [("X-axis", "Region"), ("Y-axis", "Sales"), ("Legend", "Channel")])
    controller.set_visual_property("show_legend", False)
    controller.remove_field_from_well("Legend", "Channel")
    controller.add_field_to_well("Legend", "Channel")
    assert _visual(controller, "user off")["show_legend"] is False


def test_no_legend_field_keeps_today_series(tmp_path: Path) -> None:
    controller = _controller(tmp_path, F1_CSV)
    for visual_type in CLUSTERED_TYPES + ["pie", "donut"]:
        for value_field, key in (("Sales", "Sales"), (MEASURE, "measure")):
            # UX2.2: a pie or donut has no X-axis well; its category is the Legend well
            category_well = "Legend" if visual_type in {"pie", "donut"} else "X-axis"
            series = _chart(controller, visual_type, f"plain {visual_type} {key}", [
                (category_well, "Region"), ("Y-axis", value_field),
            ])
            assert series == [
                {"label": label, "value": value} for label, value in PLAIN[(visual_type, key)]
            ], (visual_type, key)


def test_legend_order_follows_sort_by_column(tmp_path: Path) -> None:
    controller = _controller(tmp_path, F1_CSV)
    assert controller.set_model_column_sort_by(controller._active_model_table_id(), "Channel", "ChannelNo")
    series = _chart(controller, "column", "sorted", [
        ("X-axis", "Region"), ("Y-axis", "Sales"), ("Legend", "Channel"),
    ])
    assert [segment[0] for segment in _keyed(series)["A"][1]] == ["C2", "C3", "C1"]
    measured = _chart(controller, "bar", "sorted measure", [
        ("X-axis", "Region"), ("Y-axis", MEASURE), ("Legend", "Channel"),
    ])
    assert [segment[0] for segment in _keyed(measured)["A"][1]] == ["C2", "C3", "C1"]


def test_blank_legend_member_comes_first_like_the_stacked_chart(tmp_path: Path) -> None:
    controller = _controller(tmp_path, F2_CSV)
    fields = [("X-axis", "Region"), ("Y-axis", "Sales"), ("Legend", "Channel")]
    clustered = _keyed(_chart(controller, "column", "clustered", fields))
    stacked = _keyed(_chart(controller, "stackedColumn", "stacked", fields))
    assert [segment[0] for segment in clustered["B"][1]] == ["", "C1", "C2", "C3"]
    assert [segment[0] for segment in clustered["B"][1]] == [segment[0] for segment in stacked["B"][1]]
    assert clustered["B"][1][0] == ("", 4.0, False)
