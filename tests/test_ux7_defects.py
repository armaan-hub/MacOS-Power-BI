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
