"""UX7.2: defects a daily user meets first. Expected figures are computed in plain Python from the synthetic rows below.

Power BI rules named here are from docs, not measured: the Table Totals row sums a number column over the whole filter context.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")

ROWS = [
    ("North", "P1", 10, 100.5),
    ("North", "P1", 4, 20.0),
    ("North", "P2", 5, 20.0),
    ("South", "P1", 7, 300.0),
    ("South", "P2", 3, 15.25),
    ("East", "P2", 8, 50.0),
]
CSV = "Region,Product,Qty,Sales\n" + "".join(",".join(str(c) for c in row) + "\n" for row in ROWS)


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication(["ux7 defects"])


def _controller(tmp_path: Path, csv: str = CSV, name: str = "sales.csv") -> StudioController:
    app = _qapp()
    source = tmp_path / name
    source.write_text(csv, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


# ---- D09: a failed Refresh keeps the last good data and says which column is missing ----

def test_d09_failed_refresh_keeps_rows_and_names_the_missing_column(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller._project["data_sources"][0]["transform_steps"] = [{"op": "trim_text", "column": "Sales"}]  # a step that needs the column
    (tmp_path / "sales.csv").write_text(CSV.replace("Sales", "SalesRenamed", 1), encoding="utf-8")
    with patch.object(QMessageBox, "critical") as show_error:
        controller.refresh_source()
    assert show_error.call_count == 1 and "Sales" in show_error.call_args.args[2]  # one modal message box naming the column; OK closes it
    assert "Could not refresh" in controller.sourceWarning
    assert "Sales" in controller.headers and "SalesRenamed" not in controller.headers
    assert len(controller._rows) == len(ROWS)


# ---- D29: the Format box of a saved measure sets Percentage and the card shows it ----

def test_d29_percentage_format_of_a_saved_measure_shows_on_the_card(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    assert controller.create_measure("Share", "DIVIDE(SUM(sales[Sales]), SUM(sales[Sales]) * 4)")
    assert controller.setMeasureFormat("Share", "0.00%")
    controller.add_visual("card", "Card", 20, 20, 240, 140)
    controller.add_field_to_well("Fields", "__dax_measure__:Share")
    want = "25.00%"  # DIVIDE(x, 4x) = 0.25 in plain arithmetic
    assert controller.visualCardData("Card")["value"] == want


def test_d29_the_format_reason_tells_how_to_open_a_saved_measure(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    enabled, reason, _saved = controller.formulaBar._format_state()
    assert not enabled
    assert "Edit DAX" in reason


# ---- D34: a Table of plain columns has a Total row ----

def _table(controller: StudioController, fields: list[str]) -> str:
    controller.add_visual("table", "Orders table", 20, 20, 420, 300)
    for field in fields:
        controller.add_field_to_well("Fields", field)
    return "Orders table"


def test_d34_total_row_sums_each_number_column_over_all_rows(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    table = _table(controller, ["Region", "Product", "Qty", "Sales"])
    cells = controller.visualTableTotals(table)["cells"]
    assert cells[0] == "Total" and cells[1] == ""
    assert float(cells[2].replace(",", "")) == sum(r[2] for r in ROWS)
    assert float(cells[3].replace(",", "")) == pytest.approx(sum(r[3] for r in ROWS))
    # the rows of the table are the per-group sums, so the total equals their sum
    rows = controller.visualTableData(table)["rows"]
    assert len(rows) == len({(r[0], r[1]) for r in ROWS})
    assert sum(float(r["values"][2].replace(",", "")) for r in rows) == sum(r[2] for r in ROWS)


def test_d34_total_follows_a_report_filter(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    table = _table(controller, ["Region", "Qty"])
    table_id = controller._table_catalog[0]["id"]
    assert controller.addPageFilter(table_id, "Region", "North")
    cells = controller.visualTableTotals(table)["cells"]
    assert float(cells[1].replace(",", "")) == sum(r[2] for r in ROWS if r[0] == "North")


def test_d34_no_total_without_a_text_column_or_without_a_number_column(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    assert controller.visualTableTotals(_table(controller, ["Region", "Product"])) == {}
    controller2 = _controller(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path)
    assert controller2.visualTableTotals(_table(controller2, ["Qty", "Sales"])) == {}


# ---- B (E11): a chart of a large table draws one value field and says so ----

def _store_controller(tmp_path: Path, rows: int = 3000) -> StudioController:
    import csv
    import threading

    from analytics_studio.store.large_import import run_large_import

    data_dir = Path(os.environ.get("UX7_DATA_DIR", str(tmp_path)))
    data_dir.mkdir(parents=True, exist_ok=True)
    source = data_dir / "ux7_big.csv"
    with open(source, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["cat", "a", "b"])
        for i in range(rows):
            writer.writerow([f"cat_{i % 4}", i % 7 + 1, (i % 5) * 3])
    _qapp()
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / "appdata")  # type: ignore[method-assign]
    store = controller._ensure_project_store()
    with store.job():
        result = run_large_import(store.store, source, "csv", {}, source_id="src_ux7", cancel_event=threading.Event(), max_rows=1_000_000)
    assert controller._commit_store_import(source, result, store)
    assert controller.create_measure("SumA", "SUM(ux7_big[a])") and controller.create_measure("SumB", "SUM(ux7_big[b])")
    controller._store_async = False  # the synchronous reader: the series is there at once
    return controller


def test_b_a_chart_of_a_large_table_with_two_value_fields_says_only_the_first_is_shown(tmp_path: Path) -> None:
    from analytics_studio.controller import _visual_measure_binding

    controller = _store_controller(tmp_path)
    assert controller._store_tables_loaded()
    controller.add_visual("column", "Ch", 10, 10, 400, 300)
    controller.add_field_to_well("X-axis", "cat")
    controller.add_field_to_well("Y-axis", _visual_measure_binding("SumA"))
    assert controller.visualNotice("Ch") == ""  # one field: nothing to say
    # an old saved project can hold a second field in the well (the well refuses it today: "one DAX measure at a time")
    visual = next(v for v in controller._active_page()["visuals"] if v["title"] == "Ch")
    visual["fields"]["Y-axis"].append(_visual_measure_binding("SumB"))
    assert controller.visualNotice("Ch") == "Only the first value field is shown for a large table."
    want: dict[str, int] = {}
    for i in range(3000):
        want[f"cat_{i % 4}"] = want.get(f"cat_{i % 4}", 0) + i % 7 + 1
    got = {row["label"]: float(row["value"]) for row in controller.visualSeries("Ch")}
    assert got == {k: float(v) for k, v in want.items()}  # the first field is drawn, sums from plain Python


def test_b_a_small_table_chart_has_no_notice(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("column", "Ch", 10, 10, 400, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Qty")
    controller.add_field_to_well("Y-axis", "Sales")
    assert controller.visualNotice("Ch") == ""


# ---- real window helpers (the window class of the slicer tests: real Main.qml, QTest input) ----

def _png_dir(tmp_path: Path) -> Path:
    folder = Path(os.environ.get("UX7_PNG_DIR", str(tmp_path / "png")))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_b_ui_the_card_shows_the_notice_line(tmp_path: Path) -> None:
    from analytics_studio.controller import _visual_measure_binding
    from tests.test_ux6_slicer import _Window

    controller = _store_controller(tmp_path)
    controller.add_visual("column", "Ch", 40, 40, 520, 340)
    controller.add_field_to_well("X-axis", "cat")
    controller.add_field_to_well("Y-axis", _visual_measure_binding("SumA"))
    visual = next(v for v in controller._active_page()["visuals"] if v["title"] == "Ch")
    visual["fields"]["Y-axis"].append(_visual_measure_binding("SumB"))
    window = _Window(controller)
    try:
        window.settle(1.0)
        item = window.find("chartNotice_Ch")
        assert item is not None, "the notice line is not on the card"
        assert item.property("text") == "Only the first value field is shown for a large table."
        assert item.width() > 100
        path = _png_dir(tmp_path) / "ux7_2_B_large_table_notice.png"
        assert window.window.grabWindow().save(str(path))
    finally:
        window.close()


# ---- C1: Slicer Format pane: whole combo text, switches that show their state ----

def _slicer_window(tmp_path: Path):
    from tests.test_ux6_slicer import _Window, _chart, _controller as slicer_controller, _slicer

    controller = slicer_controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Product")
    controller.selectVisual("Slicer")
    controller.set_visual_property("slicerStyle", "Dropdown")
    controller.set_visual_property("slicerSelection", "Single select")
    window = _Window(controller)
    window.click("visualTab_format")
    window.settle(0.6)
    return controller, window


def test_c1_slicer_format_pane_shows_whole_combo_text_and_switch_state(tmp_path: Path) -> None:
    controller, window = _slicer_window(tmp_path)
    try:
        for key, text in (("slicerStyle", "Dropdown"), ("slicerSelection", "Single select")):
            combo = window.find("formatProp_" + key)
            assert combo is not None, f"no combo {key}"
            assert combo.property("displayText") == text
            shown = combo.property("contentItem")
            assert shown.property("truncated") is False, f"{key}: the text {text!r} is clipped at {combo.width():.0f} px"
        for key in ("slicerSelectAll", "slicerSearch"):
            toggle = window.find("visualPropertyToggle_" + key)
            assert toggle is not None, f"no toggle {key}"
            assert toggle.metaObject().className().startswith("Switch_"), "the boolean is drawn as a switch"
            assert toggle.property("checked") is False
            window.click("visualPropertyToggle_" + key)
            window.settle(0.4)
            assert controller.slicerSettings("Slicer")["selectAll" if key == "slicerSelectAll" else "search"] is True
            again = window.find("visualPropertyToggle_" + key)  # the pane is rebuilt after a change
            assert again is not None and again.property("checked") is True
        path = _png_dir(tmp_path) / "ux7_2_C1_slicer_format_pane.png"
        assert window.window.grabWindow().save(str(path))
    finally:
        window.close()


# ---- C2: Expand dialog tick, Navigator Name column ----

def _count_pixels(image, rect, predicate) -> int:
    from PySide6.QtGui import QColor

    total = 0
    for x in range(rect[0], rect[0] + rect[2]):
        for y in range(rect[1], rect[1] + rect[3]):
            if predicate(QColor(image.pixel(x, y))):
                total += 1
    return total


def test_c2_a_checked_box_of_the_expand_dialog_shows_a_tick(tmp_path: Path) -> None:
    from PySide6.QtCore import Qt

    from analytics_studio.app_theme import apply_app_theme
    from analytics_studio.local_table_dialogs import ExpandNestedColumnDialog
    from analytics_studio.power_query_values import NestedRecord

    app = _qapp()
    apply_app_theme(app)
    rows = [{"id": i, "address": NestedRecord({"city": f"City{i}", "zip": 1000 + i})} for i in range(3)]
    dialog = ExpandNestedColumnDialog("address", rows)
    dialog.show()
    for _ in range(5):
        app.processEvents()
    try:
        assert dialog.select_all is not None and dialog.select_all.isChecked()
        image = dialog.select_all.grab().toImage()
        # the 13 x 13 indicator sits at the left edge, vertically centred; its inside holds blue (the fill) and white (the tick)
        top = (image.height() - 13) // 2
        inside = (3, top + 3, 8, 8)
        blue = _count_pixels(image, inside, lambda c: c.blue() > 150 and c.red() < 90)
        white = _count_pixels(image, inside, lambda c: c.red() > 235 and c.green() > 235 and c.blue() > 235)
        assert blue > 8 and white >= 4, f"a checked box with no tick: blue {blue}, white {white} px inside the indicator"
        # a ticked field of the list shows the same tick
        shot = dialog.field_list.viewport().grab().toImage()
        rect = dialog.field_list.visualItemRect(dialog.field_list.item(0))
        row_blue = _count_pixels(shot, (rect.x() + 3, rect.y() + 3, 10, 10), lambda c: c.blue() > 150 and c.red() < 90)
        row_white = _count_pixels(shot, (rect.x() + 3, rect.y() + 3, 10, 10), lambda c: c.red() > 235 and c.green() > 235 and c.blue() > 235)
        assert row_blue > 8 and row_white >= 4, f"a ticked field with no tick: blue {row_blue}, white {row_white}"
        dialog.field_list.item(1).setCheckState(Qt.CheckState.Unchecked)
        path = _png_dir(tmp_path) / "ux7_2_C2_expand_dialog_tick.png"
        assert dialog.grab().save(str(path))
    finally:
        dialog.close()


def test_c2_the_navigator_name_column_shows_the_whole_table_name(tmp_path: Path) -> None:
    from tests.test_ux6_transfer import _book, _controller as transfer_controller, _import

    from analytics_studio.app_theme import apply_app_theme

    app = _qapp()
    apply_app_theme(app)  # the app's own stylesheet, as the real window has it
    root = tmp_path
    path = _book(root)
    # a second sheet with a long table name: the Name column must still show it whole
    import openpyxl
    from openpyxl.worksheet.table import Table

    book = openpyxl.load_workbook(path)
    extra = book.create_sheet("Long")
    extra.append(["Region", "Units"])
    extra.append(["North", 1])
    extra.add_table(Table(displayName="QuarterlyRevenueSummaryTable", ref="A1:B2"))
    book.save(path)
    controller = transfer_controller(app, root)
    seen: dict = {}

    def drive(dialog) -> None:
        from tests.test_ux6_transfer import _click_select_multiple, _click_tick

        _click_select_multiple(app, dialog)  # with ticks the rows are wider again
        _click_tick(app, dialog, "SalesTable", "Table")
        tree = dialog.navigator_tree
        top = tree.topLevelItem(0)
        header = tree.header()
        names = [top.child(i).text(0) for i in range(top.childCount())]
        assert "SalesTable" in names and "QuarterlyRevenueSummaryTable" in names
        need = tree.sizeHintForColumn(0)  # the widest row: indent, icon, tick and the whole text
        have = header.sectionSize(0)
        seen["need"], seen["have"] = need, have
        assert have >= need, f"the Name column is {have} px but its widest name needs {need} px (names are cut: 'Sales...')"
        path_png = _png_dir(tmp_path) / "ux7_2_C2_navigator_name_column.png"
        assert dialog.grab().save(str(path_png))

    result = _import(app, controller, path, drive, expected_kind="excel")
    assert result["result"] is True, result["messages"]
    assert seen, "the Navigator was not driven"


# ---- C3: drill up to the top; a click on a drilled date label filters the other visuals ----

DRILL_ROWS = [
    ("2023-02-10", "North", 10), ("2023-05-03", "South", 5), ("2023-05-20", "North", 7), ("2023-11-30", "East", 3),
    ("2024-01-15", "North", 4), ("2024-02-28", "South", 8), ("2024-04-01", "East", 1), ("2024-04-09", "North", 2),
    ("2024-08-22", "South", 6), ("2024-12-31", "East", 9),
]


def _drill_controller(tmp_path: Path) -> StudioController:
    csv = "Date,Region,Sales\n" + "".join(f"{a},{b},{c}\n" for a, b, c in DRILL_ROWS)
    controller = _controller(tmp_path, csv, "drill.csv")
    controller.add_visual("column", "trend", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Date")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("table", "rows", 500, 40, 300, 240)
    for field in ("Date", "Region", "Sales"):
        controller.add_field_to_well("Fields", field)
    controller.selectVisual("trend")
    return controller


def _quarter(day: str) -> str:
    return f"Qtr {(int(day[5:7]) - 1) // 3 + 1}"


def test_c3_drilling_back_up_to_the_top_is_the_visual_that_was_never_drilled(tmp_path: Path) -> None:
    from analytics_studio import drill

    controller = _drill_controller(tmp_path)
    before = controller.visualSeries("trend")
    controller.setDrillMode(True)
    controller.toggle_cross_filter("trend", "2024")  # drill into 2024
    controller.setDrillMode(False)
    visual = next(v for v in controller._active_page()["visuals"] if v["title"] == "trend")
    assert drill.has_drill_state(visual) and controller.drill_state("trend")["levelName"] == "Quarter"
    controller.drillUp()
    assert controller.drill_state("trend")["level"] == 0
    assert not drill.has_drill_state(visual), "drilled up to the top: the drill keys are still on the visual"
    assert controller.visualSeries("trend") == before
    want = {"2023": 25.0, "2024": 30.0}  # plain Python
    assert {r["label"]: r["value"] for r in before} == want


def test_c3_a_click_on_a_drilled_label_with_drill_mode_off_filters_the_other_visuals(tmp_path: Path) -> None:
    controller = _drill_controller(tmp_path)
    controller.setDrillMode(True)
    controller.toggle_cross_filter("trend", "2024")
    controller.setDrillMode(False)
    assert controller.drill_state("trend")["levelName"] == "Quarter"
    controller.toggle_cross_filter("trend", "Qtr 2")  # mode off: a selection, not a drill
    shown = controller.visualTableData("rows")
    want = [r for r in DRILL_ROWS if r[0].startswith("2024") and _quarter(r[0]) == "Qtr 2"]  # plain Python
    assert shown["total_rows"] == len(want) == 2
    assert sorted(sum(float(v.replace(",", "")) for v in [row["values"][2]]) for row in shown["rows"]) == sorted(float(r[2]) for r in want)
    controller.toggle_cross_filter("trend", "Qtr 2")  # click again: cleared
    assert controller.visualTableData("rows")["total_rows"] == len(DRILL_ROWS)  # the drill path narrows its own chart only


def test_c3_a_click_on_a_year_label_of_a_date_axis_filters_the_other_visuals(tmp_path: Path) -> None:
    controller = _drill_controller(tmp_path)
    controller.toggle_cross_filter("trend", "2023")
    assert controller.visualTableData("rows")["total_rows"] == len([r for r in DRILL_ROWS if r[0].startswith("2023")])


def test_c3_a_click_on_a_plain_text_axis_label_still_filters_by_the_value(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("column", "totals", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("table", "rows", 500, 40, 300, 240)
    for field in ("Region", "Sales"):
        controller.add_field_to_well("Fields", field)
    controller.toggle_cross_filter("totals", "North")
    assert controller.visualTableData("rows")["total_rows"] == 1


# ---- C4: Expand all glyph contrast ----

def _luminance(color) -> float:
    def channel(value: float) -> float:
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(color.redF()) + 0.7152 * channel(color.greenF()) + 0.0722 * channel(color.blueF())


def _contrast(a, b) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_c4_the_expand_all_glyph_has_at_least_4_5_to_1_contrast(tmp_path: Path) -> None:
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor
    from tests.test_ux6_slicer import _Window

    controller = _drill_controller(tmp_path)
    window = _Window(controller)
    try:
        window.settle(0.8)
        item = window.find("visualHeader_drillExpand")
        assert item is not None, "no Expand all button on the selected date chart"
        image = window.window.grabWindow()
        point = item.mapToScene(QPointF(2, 2)).toPoint()  # a corner of the button: the header background behind the glyph
        background = QColor(image.pixel(point.x(), point.y()))
        glyph = item.property("contentItem")
        for enabled_color in (QColor(glyph.property("color")),):
            assert _contrast(enabled_color, background) >= 4.5, f"glyph {enabled_color.name()} on {background.name()}"
        assert _contrast(QColor("#605e5c"), background) >= 4.5  # the disabled colour too
        path = _png_dir(tmp_path) / "ux7_2_C4_expand_all_glyph.png"
        assert window.window.grabWindow().save(str(path))
    finally:
        window.close()
