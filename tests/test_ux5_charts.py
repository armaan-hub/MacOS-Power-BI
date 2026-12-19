"""UX5.2: fixes found by tools/chart_sweep.py (docs/audits/ux5-chart-gaps.md). Power BI rules are from docs, not measured."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from test_ux3_charts_stacked import CELL, _find_card, _list_property, _settle, studio  # noqa: F401  (studio is the module fixture)
from tools import ui_charts


@pytest.mark.parametrize("v_type", ["stackedArea", "area100"])
def test_stacked_area_draws_a_value_axis_with_numbers(studio, v_type) -> None:
    """CG-004: a stacked area chart has a value axis with tick numbers (a 100% one ends at 100%); the sweep saw gridlines and no numbers.
    Power BI draws the value axis by default on every area chart (from docs, not measured)."""
    run, _ = studio
    run.clear()
    title = f"UX52 {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well(ui_charts.well_for(v_type, "category"), "Region")
    run.controller.add_field_to_well(ui_charts.well_for(v_type, "value"), "Sales")
    _settle(run.app, 0.6)
    card = _find_card(run.window, title)
    ticks = [str(t) for t in _list_property(card, "valueTickTexts")]
    assert ticks, "no value-axis tick texts"
    if v_type == "area100":
        assert ticks[0] == "0%" and ticks[-1] == "100%", ticks
    run.clear()


def test_line_and_stacked_column_draws_a_value_axis_with_numbers(studio) -> None:
    """CG-004 (rest): a line and stacked column chart has a value axis with tick numbers like the clustered one (from docs,
    not measured); the sweep saw category labels and no tick numbers."""
    run, _ = studio
    run.clear()
    title = "UX55 lineStackedColumn"
    run.controller.add_visual("lineStackedColumn", title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well("X-axis", "Region")
    run.controller.add_field_to_well("Column Y-axis", "Sales")
    run.controller.add_field_to_well("Line Y-axis", "Cost")
    _settle(run.app, 0.6)
    card = _find_card(run.window, title)
    ticks = [str(t) for t in _list_property(card, "valueTickTexts")]
    assert ticks and ticks[0] == "0", ticks
    run.clear()


def test_chart_sweep_lists_every_skipped_type_shape_pair_with_a_reason() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import chart_sweep

    cases = chart_sweep.build_cases()
    rows = chart_sweep.na_combinations(cases)
    built = {(c.type_id, c.shape) for c in cases if c.shape in chart_sweep.SHAPE_IDS}  # UX6.2: the S14 rows are not part of the 13-shape grid
    assert len(rows) + len(built) == len(chart_sweep.ALL_TYPES) * len(chart_sweep.SHAPE_IDS)
    assert all(row["reason"].strip() and (row["type"], row["shape"]) not in built for row in rows)
    assert any(row["type"] == "map" and row["shape"] == "S02" for row in rows)


def test_chart_sweep_ui_content_fails_a_slicer_that_lists_numbers() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import chart_sweep

    case = next(c for c in chart_sweep.build_cases() if c.id == "slicer_S01")
    rows = chart_sweep.file_rows(case.file_id)
    assert chart_sweep.ui_expected_names(case, rows) == ["East", "North", "South", "West"]
    card = next(c for c in chart_sweep.build_cases() if c.id == "card_S01")
    report = chart_sweep.Report()
    report.case = card
    chart_sweep.ui_content(card, 'QQuickText "3,605" @1,1 2x2\n', Path("unused.png"), report)
    chart_sweep.ui_content(card, 'QQuickText "99" @1,1 2x2\n', Path("unused.png"), report)
    assert [row["status"] for row in report.rows] == ["PASS", "GAP"]


# ---- UX5.5: class D groups (draws wrong or empty). Power BI rules are from docs, not measured. ----
MULTI_CSV = (
    "Region,Channel,Sales,Cost,Units\n"
    "East,Online,100,40,2\n"
    "East,Store,50,20,1\n"
    "West,Online,30,10,3\n"
    "West,Store,70,35,4\n"
    "North,Online,10,5,1\n"
)


def _plain_totals(csv_text: str, category: str, value: str) -> dict[str, float]:
    """Plain Python on the synthetic rows: the expected sum of `value` per `category`."""
    import csv
    import io

    totals: dict[str, float] = {}
    for row in csv.DictReader(io.StringIO(csv_text)):
        totals[row[category]] = totals.get(row[category], 0.0) + float(row[value])
    return totals


@pytest.mark.parametrize("v_type", ["stackedArea", "area100"])
def test_stacked_area_with_two_value_fields_has_one_part_per_field(tmp_path, v_type) -> None:
    """CG-003: a category and several value fields on a stacked area: one stack part per field, stack total = their sum
    (Power BI: one area per value field, from docs, not measured). The app drew the first field only."""
    from test_ux2_chart_axis_wells import _chart, _controller

    controller = _controller(tmp_path, MULTI_CSV)
    series = _chart(controller, v_type, f"CG003 {v_type}", [
        ("X-axis", "Region"), ("Y-axis", "Sales"), ("Y-axis", "Cost"),
    ])
    sales, cost = _plain_totals(MULTI_CSV, "Region", "Sales"), _plain_totals(MULTI_CSV, "Region", "Cost")
    assert {row["label"] for row in series} == set(sales)
    for row in series:
        assert [(s["label"], s["value"]) for s in row["segments"]] == [
            ("Sales", sales[row["label"]]), ("Cost", cost[row["label"]]),
        ]
        assert row["value"] == sales[row["label"]] + cost[row["label"]]


@pytest.mark.parametrize("v_type", ["column", "bar", "line", "area"])
def test_clustered_chart_with_three_value_fields_has_one_series_per_field(tmp_path, v_type) -> None:
    """CG-002: a category and several value fields on a column, bar, line or area chart: one series per field, each with its
    own sum per category (Power BI, from docs, not measured). The app drew the first field and dropped Cost and Units."""
    from test_ux2_chart_axis_wells import _chart, _controller

    controller = _controller(tmp_path, MULTI_CSV)
    series = _chart(controller, v_type, f"CG002 {v_type}", [
        ("X-axis", "Region"), ("Y-axis", "Sales"), ("Y-axis", "Cost"), ("Y-axis", "Units"),
    ])
    expected = {f: _plain_totals(MULTI_CSV, "Region", f) for f in ("Sales", "Cost", "Units")}
    assert {row["label"] for row in series} == set(expected["Sales"])
    for row in series:
        assert [(s["label"], s["value"]) for s in row["segments"]] == [
            (field, expected[field][row["label"]]) for field in ("Sales", "Cost", "Units")
        ]
    # the legend names the series (Power BI shows it for several values, from docs, not measured)
    visual = next(v for v in controller._active_page()["visuals"] if v["title"] == f"CG002 {v_type}")
    assert visual["show_legend"] is True


def test_one_value_field_keeps_a_plain_series(tmp_path) -> None:
    from test_ux2_chart_axis_wells import _chart, _controller

    controller = _controller(tmp_path, MULTI_CSV)
    series = _chart(controller, "column", "CG002 one", [("X-axis", "Region"), ("Y-axis", "Sales")])
    assert all("segments" not in row for row in series)


def _matrix(controller, title, fields):
    controller.add_visual("matrix", title, 40, 40, 360, 240)
    for well, field in fields:
        controller.add_field_to_well(well, field)
    return controller.visualMatrixData(title)


def test_matrix_with_rows_and_values_only_has_a_row_per_member(tmp_path) -> None:
    """CG-008: a Matrix needs Rows and Values; Columns is optional (Power BI, from docs, not measured). The app drew
    "Add fields to display rows." and 0 rows until a Columns field was dropped."""
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    data = _matrix(controller, "CG008 one", [("Rows", "Region"), ("Values", "Sales")])
    sales = _plain_totals(MULTI_CSV, "Region", "Sales")
    assert data["columns"] == ["Region", "Sales"]
    assert {row["values"][0]: float(row["values"][1].replace(",", "")) for row in data["rows"]} == sales


def test_matrix_takes_several_values_fields(tmp_path) -> None:
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    data = _matrix(controller, "CG008 two", [("Rows", "Region"), ("Values", "Sales"), ("Values", "Cost")])
    sales, cost = _plain_totals(MULTI_CSV, "Region", "Sales"), _plain_totals(MULTI_CSV, "Region", "Cost")
    assert data["columns"] == ["Region", "Sales", "Cost"]
    got = {row["values"][0]: [float(v.replace(",", "")) for v in row["values"][1:]] for row in data["rows"]}
    assert got == {region: [sales[region], cost[region]] for region in sales}


def test_matrix_with_columns_and_two_values_has_a_column_per_member_and_value(tmp_path) -> None:
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    data = _matrix(controller, "CG008 cols", [
        ("Rows", "Region"), ("Columns", "Channel"), ("Values", "Sales"), ("Values", "Units"),
    ])
    assert data["columns"] == ["Region", "Online - Sales", "Online - Units", "Store - Sales", "Store - Units"]
    east = next(row["values"] for row in data["rows"] if row["values"][0] == "East")
    assert east[1:] == ["100", "2", "50", "1"]


def test_matrix_with_rows_columns_and_one_value_is_unchanged(tmp_path) -> None:
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    data = _matrix(controller, "CG008 old", [("Rows", "Region"), ("Columns", "Channel"), ("Values", "Sales")])
    assert data["columns"] == ["Region", "Online", "Store"]
    west = next(row["values"] for row in data["rows"] if row["values"][0] == "West")
    assert west[1:] == ["30", "70"]


def _switch(controller, target):
    controller.add_visual("column", "switch", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.set_visual_type("switch", target)
    page = controller._active_page()
    return next(v for v in page["visuals"] if v["type"] == target)


@pytest.mark.parametrize("target,wells", [
    ("card", {"Fields": ["Sales"]}),
    ("kpi", {"Trend axis": ["Region"], "Indicator": ["Sales"]}),
    ("gauge", {"Value": ["Sales"]}),
    ("map", {"Location": ["Region"], "Size": ["Sales"]}),
    ("filledMap", {"Location": ["Region"], "Values": ["Sales"]}),
    ("shapeMap", {"Location": ["Region"], "Values": ["Sales"]}),
    ("table", {"Fields": ["Region", "Sales"]}),
    ("matrix", {"Rows": ["Region"], "Values": ["Sales"]}),
    ("slicer", {"Fields": ["Region"]}),
    ("pie", {"Legend": ["Region"], "Y-axis": ["Sales"]}),
    ("lineClusteredColumn", {"X-axis": ["Region"], "Column Y-axis": ["Sales"]}),
    ("lineStackedColumn", {"X-axis": ["Region"], "Column Y-axis": ["Sales"]}),
    ("stackedColumn", {"X-axis": ["Region"], "Y-axis": ["Sales"]}),
])
def test_type_switch_keeps_the_category_and_value_fields(tmp_path, target, wells) -> None:
    """CG-007 / CG-018: the switch moves the fields to the wells of the new type (Power BI maps the wells by role on a switch,
    from docs, not measured). Every well was empty after a switch to card, kpi, gauge, map, table, matrix, and a slicer listed
    the numbers of the old Y-axis."""
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    visual = _switch(controller, target)
    got = {well: [item if isinstance(item, str) else item.get("name", item) for item in items]
           for well, items in visual["fields"].items() if items}
    assert got == wells, got


def test_type_switch_to_slicer_lists_the_regions_and_card_shows_the_total(tmp_path) -> None:
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    visual = _switch(controller, "slicer")
    assert sorted(row["label"] for row in controller.visualSeries(visual["title"])) == sorted(_plain_totals(MULTI_CSV, "Region", "Sales"))
    controller = _controller(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path, MULTI_CSV)
    visual = _switch(controller, "card")
    expected = sum(_plain_totals(MULTI_CSV, "Region", "Sales").values())
    assert float(controller.visualCardData(visual["title"])["value"].replace(",", "")) == expected


def _scatter_then_switch(controller, target):
    controller.add_visual("scatter", "scat", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    controller.add_field_to_well("Details", "Region")
    controller.set_visual_type("scat", target)
    return next(v for v in controller._active_page()["visuals"] if v["type"] == target)


def test_scatter_to_slicer_lists_the_regions_and_keeps_no_axis_well(tmp_path) -> None:
    """CG-018 r2: a scatter (X-axis Sales, Y-axis Cost, Details Region) switched to a slicer keeps only the Fields well, with the
    Region (the slicer listed the X-axis numbers 109, 120, 124 and kept a hidden X-axis the user could not clear)."""
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    visual = _scatter_then_switch(controller, "slicer")
    held = {well: items for well, items in visual["fields"].items() if items}
    assert list(held) == ["Fields"], held
    assert sorted(row["label"] for row in controller.visualSeries(visual["title"])) == sorted(_plain_totals(MULTI_CSV, "Region", "Sales"))


def test_scatter_without_details_to_slicer_has_empty_fields_then_lists_the_regions(tmp_path) -> None:
    """UX5.5 r3: a scatter with only X-axis Sales and Y-axis Cost switched to a slicer keeps no X-axis / Y-axis and an empty
    Fields well (X-axis is a number, never the category); the Region dropped in afterwards is the slicer's first field and the
    slicer lists the regions, not numbers (it listed -10.84, -101.25, ... when X-axis was taken as the category)."""
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    controller.add_visual("scatter", "scat", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    controller.set_visual_type("scat", "slicer")
    visual = next(v for v in controller._active_page()["visuals"] if v["type"] == "slicer")
    assert {well: items for well, items in visual["fields"].items() if items} == {}, visual["fields"]
    controller.add_field_to_well("Fields", "Region")
    visual = next(v for v in controller._active_page()["visuals"] if v["type"] == "slicer")
    held = {well: items for well, items in visual["fields"].items() if items}
    assert list(held) == ["Fields"] and len(held["Fields"]) == 1, held
    expected = sorted({line.split(",")[0] for line in MULTI_CSV.splitlines()[1:]})
    assert sorted(row["label"] for row in controller.visualSeries(visual["title"])) == expected


@pytest.mark.parametrize("target,wells", [
    ("card", {"Fields": ["Cost"]}),
    ("gauge", {"Value": ["Cost"]}),
    ("table", {"Fields": ["Region", "Cost"]}),
    ("matrix", {"Rows": ["Region"], "Values": ["Cost"]}),
    ("column", {"X-axis": ["Region"], "Y-axis": ["Cost"]}),
])
def test_scatter_switch_moves_details_and_y_axis_to_the_new_wells(tmp_path, target, wells) -> None:
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    visual = _scatter_then_switch(controller, target)
    got = {well: [i if isinstance(i, str) else i.get("name", i) for i in items] for well, items in visual["fields"].items() if items}
    assert got == wells, got


def test_column_to_scatter_keeps_the_region_as_details_and_the_value_as_y(tmp_path) -> None:
    """scatter_S12: a clustered column of Region and Sales switched to a scatter has Details Region and Y-axis Sales, and the number Sales again as X-axis (no text X-axis), so the scatter draws."""
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    visual = _switch(controller, "scatter")
    got = {well: [i if isinstance(i, str) else i.get("name", i) for i in items] for well, items in visual["fields"].items() if items}
    assert got == {"Details": ["Region"], "Y-axis": ["Sales"], "X-axis": ["Sales"]}, got  # X-axis = the one value (a scatter needs two numbers)
    points = controller.visualScatterData(visual["title"])
    assert sorted(p["label"] for p in points) == sorted({line.split(",")[0] for line in MULTI_CSV.splitlines()[1:]}), points  # UX6.1 CG-010: one point per Details value (Power BI sums by default; from docs, not measured)
    assert sorted(p["x"] for p in points) == [10.0, 100.0, 150.0], points  # East 100+50, West 30+70, North 10


def test_gauge_without_a_maximum_ends_at_twice_the_value(tmp_path) -> None:
    """CG-013: with no Max field the gauge maximum is twice the value (Learn, gauge charts; from docs, not measured); the app
    set the maximum equal to the value, so the needle sat at the end."""
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, MULTI_CSV)
    controller.add_visual("gauge", "CG013", 40, 40, 360, 240)
    controller.add_field_to_well("Value", "Sales")
    total = sum(_plain_totals(MULTI_CSV, "Region", "Sales").values())
    data = controller.visualGaugeData("CG013")
    assert data["value"] == total and data["maximum"] == 2 * total


@pytest.mark.parametrize("v_type", ["column", "stackedColumn", "stackedBar", "bar100", "column100"])
def test_a_text_axis_is_sorted_by_the_first_value_field_largest_first(tmp_path, v_type) -> None:
    """CG-001: a text axis is sorted by the value, largest first, like bar, funnel, treemap and pie (Learn, "Change how a chart is
    sorted in a Power BI report"; from docs, not measured). The app listed the categories alphabetically."""
    from test_ux2_chart_axis_wells import _chart, _controller

    controller = _controller(tmp_path, MULTI_CSV)
    series = _chart(controller, v_type, f"CG001 {v_type}", [("X-axis", "Region"), ("Y-axis", "Sales")])
    totals = _plain_totals(MULTI_CSV, "Region", "Sales")
    assert [row["label"] for row in series] == sorted(totals, key=lambda region: -totals[region])
    assert [row["label"] for row in series] != sorted(totals)  # the rows are not in alphabetical order by chance


def test_a_date_axis_keeps_its_ascending_order(tmp_path) -> None:
    from test_ux2_chart_axis_wells import _chart, _controller

    controller = _controller(tmp_path, "OrderDate,Region,Sales,Cost\n2024-01-05,A,1,1\n2025-02-01,A,9,1\n")
    series = _chart(controller, "column", "CG001 date", [("X-axis", "OrderDate"), ("Y-axis", "Sales")])
    assert [row["label"] for row in series] == ["2024", "2025"]  # the 2025 year is larger: a date axis stays ascending


def test_old_project_with_visuals_draws_the_series_fix37_drew(tmp_path) -> None:
    """UX5.5 part B. tests/fixtures/ux55_visuals_project.npa (15 visuals, synthetic, written by fix37 code before the UX5.5 commits) must open
    and draw what fix37 drew (ux55_visuals_expected_fix37.json, written by that run). Two named changes: CG-001 (a text axis of column,
    stacked, 100%, bar and funnel is sorted largest first: the fix37 rows re-sorted in plain Python) and CG-013 (a gauge with no Max ends at
    twice the value, it ended at the value). The .npa was written by fix37 code (head cfd169c1) and is not regenerated."""
    import json
    import shutil

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from analytics_studio.controller import StudioController

    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("ux55_visuals_project.npa", "ux55_visuals_source.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    expected = json.loads((fixtures / "ux55_visuals_expected_fix37.json").read_text(encoding="utf-8"))
    app = QApplication.instance() or QApplication(["ux55 fixture"])
    controller = StudioController(app, QSettings(str(tmp_path / "fx.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux55_visuals_project.npa"), controller.statusMessage
    visuals = {v["title"]: v["type"] for v in controller.activeVisualObjects}
    assert set(visuals) == set(expected)
    sorted_types = {"column", "bar", "stackedColumn", "stackedBar", "column100", "funnel"}
    for title, want in expected.items():
        vtype = visuals[title]
        if vtype == "card":
            assert controller.visualCardData(title)["value"] == want, title
        elif vtype == "gauge":
            got = controller.visualGaugeData(title)
            assert got["value"] == want["value"] and got["maximum"] == 2 * want["maximum"], title  # CG-013
        else:
            rows = sorted(want, key=lambda row: -row["value"]) if vtype in sorted_types else want  # CG-001
            assert controller.visualSeries(title) == rows, title
