"""UX2.2: a Date axis groups by year (or by month inside one year), two value columns with no axis are both drawn,
line and clustered column take a Column legend, pie and donut have Legend and Details wells, and a default title
follows the chart type.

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
from analytics_studio.project import validate_project

# Years: 2024 Sales 20+10+1 = 31 (Cost 5+4+1 = 10); 2025 Sales 7+5 = 12 (Cost 1+2 = 3). Rows are not in date order.
DATE_CSV = (
    "OrderDate,Region,Sales,Cost\n"
    "2025-02-26,B,7,1\n"
    "2024-11-20,A,20,5\n"
    "2025-01-02,B,5,2\n"
    "2024-03-05,A,10,4\n"
    "2024-03-05,B,1,1\n"
)
YEAR_SALES = [("2024", 31.0), ("2025", 12.0)]
# One year: Jan 2+5 = 7 Sales, Feb 3, Dec 4. Calendar order, not text order (Dec would sort before Feb by text).
MONTH_CSV = (
    "OrderDate,Region,Sales,Cost\n"
    "2025-12-01,A,4,1\n"
    "2025-01-15,A,2,1\n"
    "2025-02-10,B,3,1\n"
    "2025-01-20,B,5,1\n"
)
MONTH_SALES = [("Jan", 7.0), ("Feb", 3.0), ("Dec", 4.0)]
DATETIME_CSV = (
    "Stamp,Region,Sales,Cost\n"
    "2025-02-26T09:30:00,B,7,1\n"
    "2024-11-20T17:00:00,A,20,5\n"
    "2024-03-05T08:15:00,A,10,4\n"
)
DATETIME_YEAR_SALES = [("2024", 30.0), ("2025", 7.0)]

# Two value columns and no category: each column is one value, labelled by its name. Sales 15, Cost 6, total 21.
VALUES_CSV = "Region,Sales,Cost\nA,10,4\nB,5,2\n"
TWO_VALUES = [("Sales", 15.0), ("Cost", 6.0)]
STACKED_VALUE_TYPES = {"stackedColumn", "stackedBar", "stackedArea"}
VALUE_TYPES = [
    "column", "stackedColumn", "bar", "stackedBar", "area", "stackedArea", "pie", "donut", "funnel",
]

# Region A..D, Channel C1..C3 with Sales (the UX2.1 shape, here with a Tier detail)
LEGEND_CSV = (
    "Region,Channel,Tier,Sales\n"
    "A,C1,X,10\nA,C1,Y,5\nA,C2,X,7\nB,C1,X,1\n"
)
# Slices by (Channel, Tier): C1/X 10+1 = 11, C1/Y 5, C2/X 7
PAIR_SLICES = {"C1 / X": 11.0, "C1 / Y": 5.0, "C2 / X": 7.0}


def _controller(tmp_path: Path, csv_text: str) -> StudioController:
    app = QApplication.instance() or QApplication(["ux2 axis tests"])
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


def _pairs(series: list) -> list:
    return [(item["label"], item["value"]) for item in series]


def test_date_axis_groups_by_year_in_order(tmp_path: Path) -> None:
    controller = _controller(tmp_path, DATE_CSV)
    for visual_type in ("column", "bar", "line", "area"):
        series = _chart(controller, visual_type, f"{visual_type} by year", [
            ("X-axis", "OrderDate"), ("Y-axis", "Sales"),
        ])
        assert _pairs(series) == YEAR_SALES, visual_type
        measured = _chart(controller, visual_type, f"{visual_type} by year measure", [
            ("X-axis", "OrderDate"), ("Y-axis", _visual_measure_binding("Total Sales")),
        ])
        assert _pairs(measured) == YEAR_SALES, visual_type


def test_date_axis_with_legend_groups_by_year(tmp_path: Path) -> None:
    controller = _controller(tmp_path, DATE_CSV)
    series = _chart(controller, "stackedColumn", "stacked by year", [
        ("X-axis", "OrderDate"), ("Y-axis", "Sales"), ("Legend", "Region"),
    ])
    assert _pairs(series) == YEAR_SALES
    assert [segment["label"] for segment in series[0]["segments"]] == ["A", "B"]
    assert [segment["value"] for segment in series[0]["segments"]] == [30.0, 1.0]


def test_date_axis_inside_one_year_shows_months_in_calendar_order(tmp_path: Path) -> None:
    controller = _controller(tmp_path, MONTH_CSV)
    series = _chart(controller, "column", "by month", [("X-axis", "OrderDate"), ("Y-axis", "Sales")])
    assert _pairs(series) == MONTH_SALES
    measured = _chart(controller, "column", "by month measure", [
        ("X-axis", "OrderDate"), ("Y-axis", _visual_measure_binding("Total Sales")),
    ])
    assert _pairs(measured) == MONTH_SALES


def test_datetime_axis_groups_by_year(tmp_path: Path) -> None:
    controller = _controller(tmp_path, DATETIME_CSV)
    table = controller._project["model"]["tables"][0]
    assert table["column_types"]["Stamp"] in {"datetime", "date"}
    series = _chart(controller, "column", "datetime by year", [("X-axis", "Stamp"), ("Y-axis", "Sales")])
    assert _pairs(series) == DATETIME_YEAR_SALES


def test_two_value_columns_with_no_axis_are_both_drawn(tmp_path: Path) -> None:
    controller = _controller(tmp_path, VALUES_CSV)
    for visual_type in VALUE_TYPES:
        series = _chart(controller, visual_type, f"{visual_type} values", [("Y-axis", "Sales"), ("Y-axis", "Cost")])
        if visual_type in STACKED_VALUE_TYPES:  # UX3.3: one stack with a segment per value
            assert [(s["label"], s["value"]) for s in series[0]["segments"]] == TWO_VALUES, visual_type
            series = series[0]["segments"]
        else:
            assert _pairs(series) == TWO_VALUES, visual_type
        assert sum(value for _, value in _pairs(series)) == 21.0, visual_type


def test_line_and_clustered_column_draw_with_only_the_column_field(tmp_path: Path) -> None:
    controller = _controller(tmp_path, VALUES_CSV)
    with_axis = _chart(controller, "lineClusteredColumn", "column only axis", [
        ("X-axis", "Region"), ("Column Y-axis", "Sales"),
    ])
    assert _pairs(with_axis) == [("A", 10.0), ("B", 5.0)]
    no_axis = _chart(controller, "lineClusteredColumn", "column only", [("Column Y-axis", "Sales")])
    assert _pairs(no_axis) == [("(Blank)", 15.0)]


def test_wells_per_type(tmp_path: Path) -> None:
    controller = _controller(tmp_path, LEGEND_CSV)
    expected = {
        "pie": ["Legend", "Details", "Y-axis", "Tooltips"],
        "donut": ["Legend", "Details", "Y-axis", "Tooltips"],
        "lineClusteredColumn": ["X-axis", "Column Y-axis", "Column legend", "Line Y-axis", "Small multiples", "Tooltips"],  # UX6.2: a Small multiples well (Power BI offers it on column, bar, line, area and combo charts; from docs, not measured)
    }
    for visual_type, wells in expected.items():
        controller.add_visual(visual_type, f"wells {visual_type}", 40, 40, 360, 240)
        assert [well["name"] for well in controller.activeVisualWells] == wells, visual_type
    controller.selectVisual("wells pie")
    shown = [well["label"] for well in controller.activeVisualWells]
    assert shown == ["Legend", "Details", "Values", "Tooltips"]  # the Y-axis id shows as Values on a pie or donut
    controller.selectVisual("wells lineClusteredColumn")
    assert [well["label"] for well in controller.activeVisualWells] == expected["lineClusteredColumn"]


def test_daily_labels_are_the_only_daily_axis() -> None:
    from tools.ui_charts import date_axis_is_daily

    assert date_axis_is_daily(["2024-01-05", "2024-01-06"])
    assert not date_axis_is_daily(["2024", "2025"])
    assert not date_axis_is_daily(["Jan", "Feb", "Dec"])


def test_pie_legend_and_details_gives_one_slice_per_pair(tmp_path: Path) -> None:
    controller = _controller(tmp_path, LEGEND_CSV)
    series = _chart(controller, "pie", "pie pairs", [
        ("Legend", "Channel"), ("Details", "Tier"), ("Y-axis", "Sales"),
    ])
    assert dict(_pairs(series)) == PAIR_SLICES
    colour_of = {item["label"]: item["colorIndex"] for item in series}
    assert colour_of["C1 / X"] == colour_of["C1 / Y"]
    assert colour_of["C2 / X"] != colour_of["C1 / X"]


def test_old_pie_x_axis_loads_into_legend(tmp_path: Path) -> None:
    controller = _controller(tmp_path, LEGEND_CSV)
    controller.add_visual("pie", "old pie", 40, 40, 360, 240)
    controller.add_field_to_well("Y-axis", "Sales")
    controller._project["report"]["pages"][0]["visuals"][-1]["fields"]["X-axis"] = ["Channel"]
    migrated = validate_project(controller._project)
    fields = migrated["report"]["pages"][0]["visuals"][-1]["fields"]
    assert fields["Legend"] == ["Channel"]
    assert "X-axis" not in fields
    assert _pairs(_chart_series(controller, "old pie")) == [("C1", 16.0), ("C2", 7.0)]


def _chart_series(controller: StudioController, title: str) -> list:
    return controller.visualSeries(title)


def test_default_title_follows_the_type(tmp_path: Path) -> None:
    controller = _controller(tmp_path, LEGEND_CSV)
    controller.add_blank_visual("bar")
    assert controller.selectedVisual == "Bar chart"
    controller.set_visual_type("Bar chart", "column")
    assert controller.selectedVisual == "Column chart"
    assert _visual(controller, "Column chart")["type"] == "column"
    controller.set_visual_property("title", "My sales")
    controller.set_visual_type("My sales", "pie")
    assert controller.selectedVisual == "My sales"


def test_old_saved_project_with_a_date_axis_still_draws(tmp_path: Path) -> None:
    controller = _controller(tmp_path, DATE_CSV)
    _chart(controller, "column", "dated", [("X-axis", "OrderDate"), ("Y-axis", "Sales")])
    project_path = tmp_path / "dated-axis.npa"
    assert controller._save_to(project_path)
    reopened = StudioController(
        QApplication.instance(), QSettings(str(tmp_path / "reopened.ini"), QSettings.Format.IniFormat),
    )
    assert reopened.open_project_path(project_path)
    assert _pairs(reopened.visualSeries("dated")) == YEAR_SALES
