"""UX3.1 / UX4.2 data-transfer sweep: 35 synthetic cases (c01..c15 files, c16..c35 other sources, refresh, edits, merge, append) through the real import path, one report row per case x check.

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/transfer_sweep.py [--data DIR] [--out DIR] [--only c01,c05]
                                                                           [--no-ui] [--palettes dark,light]

Two engines, both the real app code (offscreen):
  * in-process: a real StudioController with the real Navigator dialog (FileImportPreviewDialog) and the real Power Query
    editor (TransformDataDialog), driven the way tests/test_ux2_import_*.py drive them. This reads the VALUES the model holds
    (column names, types, row counts, first and last values, step names), which the UI snapshot cannot show.
  * UI pass: the real app process through tools/studio_drive.py (StudioDriver) and tools/journeys/common.py helpers: Navigator,
    Transform Data and the field list, one PNG per screen and palette. Column names shown by the UI are compared with the
    in-process names (check ui_columns).
Value checks only: no pixel baselines, no journey. Power BI behaviour in the report is "from docs, not measured" (the Power BI
answer check on the VM is parked). Synthetic data only, written into --data (never into the repo). Status per row:
PASS, GAP (the app differs from the Power BI behaviour written in the row), CRASH (an exception or a modal box).
"""

from __future__ import annotations

import argparse
import copy
import csv
import datetime
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

DEFAULT_DATA = Path("/Users/armaan/pbi_scratch/ux4_data")
DEFAULT_OUT = Path("/Users/armaan/pbi_scratch/ux4_shots/ux4_2_sweep")
DOCS = "from docs, not measured"

# ------------------------------------------------------------------ data files


def _xlsx(path: Path, sheets: dict[str, list[list[Any]]], merge: dict[str, str] | None = None, errors: dict | None = None):
    import openpyxl

    book = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        sheet = book.active if first else book.create_sheet()
        first = False
        sheet.title = name
        for row in rows:
            sheet.append(row)
        if merge and name in merge:
            sheet.merge_cells(merge[name])
        for ref, text in (errors or {}).get(name, {}).items():
            sheet[ref].value = text
            sheet[ref].data_type = "e"
    book.save(path)


def write_cases(data: Path) -> dict[str, Path]:
    """One small file per case; returns case id -> file path."""
    data.mkdir(parents=True, exist_ok=True)
    files: dict[str, Path] = {}
    regions = ["North", "South", "East", "West"]

    # UX4.1: the rules-1 project (synthetic, written by fix37 code) and its csv, copied beside each other.
    fixtures = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
    old_dir = data / "c01old"
    old_dir.mkdir(parents=True, exist_ok=True)
    for name in ("ux4_rules1_project.npa", "ux4_rules1_source.csv"):
        (old_dir / name).write_bytes((fixtures / name).read_bytes())
    files["c01old"] = old_dir / "ux4_rules1_project.npa"

    p = files["c01"] = data / "c01_thousands.csv"
    with p.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Region", "Product", "Units", "Amount", "Order date"])
        for i in range(12):
            writer.writerow([regions[i % 4], f"P{i % 3 + 1}", i + 1, f"{(i + 1) * 1234.5:,.2f}", f"2024-03-{i + 1:02d}"])

    p = files["c02"] = data / "c02_semicolon.csv"
    p.write_text("Region;Product;Amount\n" + "".join(
        f"{regions[i % 4]};P{i % 3 + 1};{(i + 1) * 12.5:.2f}".replace(".", ",") + "\n" for i in range(8)), encoding="utf-8")

    p = files["c03"] = data / "c03_bom_blank_line.csv"
    p.write_bytes(b"\xef\xbb\xbfRegion,Units\r\n" + b"".join(f"{regions[i % 4]},{i + 1}\r\n".encode() for i in range(6)) + b"\r\n")

    p = files["c04"] = data / "c04_empty_column.csv"
    p.write_text("Region,Notes,Units\n" + "".join(f"{regions[i % 4]},,{i + 1}\n" for i in range(6)), encoding="utf-8")

    files["c05"] = data / "c05_title_row.xlsx"
    _xlsx(files["c05"], {"Costs": [["Costs by region"], [], ["Region", "Cost"]] + [[regions[i], 10 + i] for i in range(4)]})

    files["c06"] = data / "c06_merged_header.xlsx"
    _xlsx(files["c06"], {"Sheet1": [["Region and product", None], ["Region", "Product"]] + [[regions[i % 4], f"P{i}"] for i in range(5)]},
          merge={"Sheet1": "A1:B1"})

    d = datetime.date
    files["c07"] = data / "c07_dates.xlsx"
    _xlsx(files["c07"], {"Dates": [["Real date", "ISO text", "Serial"]] + [[d(2024, 1, i + 1), f"2024-01-{i + 1:02d}", 45292 + i] for i in range(8)]})

    files["c08"] = data / "c08_six_sheets.xlsx"
    sheets = {f"Sheet{n}": [["Region", f"Value{n}"]] + [[regions[i % 4], n * 100 + i] for i in range(n + 2)] for n in range(1, 7)}
    _xlsx(files["c08"], sheets)
    files["c09"] = files["c08"]

    files["c10"] = data / "c10_remove_columns.csv"
    files["c10"].write_text("Region,Product,Units,Amount\n" + "".join(f"{regions[i % 4]},P{i % 3},{i + 1},{(i + 1) * 5}\n" for i in range(8)), encoding="utf-8")

    files["c11"] = data / "c11_refresh.csv"
    _write_refresh_base(files["c11"])

    files["c12x"] = data / "c12_steps.xlsx"
    _xlsx(files["c12x"], {"Sales": [["Region", "Units", "Amount"]] + [[regions[i % 4], i + 1, float(i * 10)] for i in range(8)]})
    files["c12c"] = data / "c12_steps.csv"
    files["c12c"].write_text("Region,Units,Amount\n" + "".join(f"{regions[i % 4]},{i + 1},{i * 10}\n" for i in range(8)), encoding="utf-8")

    files["c13"] = data / "c13_blank_header.xlsx"
    _xlsx(files["c13"], {"Sheet1": [["Region", None, "Units"]] + [[regions[i % 4], f"x{i}", i + 1] for i in range(5)]})
    files["c13c"] = data / "c13_blank_header.csv"
    files["c13c"].write_text("Region,,Units\n" + "".join(f"{regions[i % 4]},x{i},{i + 1}\n" for i in range(5)), encoding="utf-8")

    files["c14"] = data / "c14_duplicate_header.xlsx"
    _xlsx(files["c14"], {"Sheet1": [["Name", "Name", "Units"]] + [[f"a{i}", f"b{i}", i + 1] for i in range(5)]})
    files["c14c"] = data / "c14_duplicate_header.csv"
    files["c14c"].write_text("Name,Name,Units\n" + "".join(f"a{i},b{i},{i + 1}\n" for i in range(5)), encoding="utf-8")

    files["c15"] = data / "c15_formula_error.xlsx"
    _xlsx(files["c15"], {"Sheet1": [["Region", "Units", "Ratio", "Formula"]] + [[regions[i % 4], i + 1, i + 1, f"=B{i + 2}*2"] for i in range(5)]},
          errors={"Sheet1": {"C3": "#DIV/0!"}})
    _cache_formula_values(files["c15"], {f"D{i + 2}": (i + 1) * 2 for i in range(5)})
    write_cases2(data, files)
    return files


# ------------------------------------------------------------------ UX4.2 data (c16..c35)

def _refresh_book(path: Path, *, extra_rows: int = 0, extra_col: bool = False, renamed: bool = False, sheets: tuple = ("Sales", "Other")) -> None:
    """The refresh-case workbook: sheet Sales (Region, Units[, Notes]) and sheet Other. The same path is rewritten to model a change on disk."""
    head = ["Area" if renamed else "Region", "Units"] + (["Notes"] if extra_col else [])
    regions = ["North", "South", "East", "West"]
    rows = [head] + [[regions[i % 4], i + 1] + (["n"] if extra_col else []) for i in range(4 + extra_rows)]
    book = {"Sales": rows, "Other": [["K", "V"], ["a", 1], ["b", 2]]}
    _xlsx(path, {name: book[name] for name in sheets})


def c16_source_rows() -> list[dict]:
    """The records that are written to c16_records.json; the expected tables of case c16 are built from this same list."""
    return [{"id": i + 1, "name": f"cust{i + 1}", "address": {"city": f"City{i + 1}", "zip": 1000 + i}} for i in range(6)]


def c17_source_orders() -> list[dict]:
    """The orders written to c17_orders.xml; the expected tables of case c17 are built from this same list."""
    return [{"id": str(i + 1), "customer": f"cust{i + 1}", "items": [f"a{i + 1}", f"b{i + 1}"]} for i in range(4)]


def write_cases2(data: Path, files: dict[str, Path]) -> None:
    import sqlite3

    regions = ["North", "South", "East", "West"]
    files["c16"] = data / "c16_records.json"
    files["c16"].write_text(json.dumps(c16_source_rows()), encoding="utf-8")
    files["c16f"] = data / "c16_flat.json"
    files["c16f"].write_text(json.dumps([{"id": i + 1, "name": f"cust{i + 1}", "amount": (i + 1) * 2.5, "active": i % 2 == 0}
                                         for i in range(6)]), encoding="utf-8")
    files["c17"] = data / "c17_orders.xml"
    files["c17"].write_text("<orders>" + "".join(
        f'<order id="{o["id"]}"><customer>{o["customer"]}</customer>' + "".join(f"<item>{x}</item>" for x in o["items"]) + "</order>"
        for o in c17_source_orders()) + "</orders>", encoding="utf-8")
    files["c17f"] = data / "c17_flat.xml"
    files["c17f"].write_text("<rows>" + "".join(f"<row><name>n{i + 1}</name><qty>{i + 1}</qty></row>" for i in range(4)) + "</rows>",
                             encoding="utf-8")
    files["c18"] = data / "c18_units.parquet"
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq

        pq.write_table(pa.table({"Region": [regions[i % 4] for i in range(8)], "Units": list(range(1, 9)),
                                 "Price": [i * 1.5 for i in range(8)]}), files["c18"])
    except ImportError:
        files.pop("c18")
    folder = files["c19"] = data / "c19_folder"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    for n in range(3):
        (folder / f"part{n + 1}.csv").write_text("Region,Units\n" + "".join(f"{regions[i % 4]},{n * 10 + i + 1}\n" for i in range(4)), encoding="utf-8")
    files["c20"] = data / "c20_two_tables.sqlite"
    files["c20"].unlink(missing_ok=True)
    con = sqlite3.connect(files["c20"])
    con.execute("create table customers (id integer, name text)")
    con.execute("create table orders (id integer, customer_id integer, amount real)")
    con.executemany("insert into customers values (?, ?)", [(i + 1, f"cust{i + 1}") for i in range(5)])
    con.executemany("insert into orders values (?, ?, ?)", [(i + 1, i % 5 + 1, (i + 1) * 4.5) for i in range(8)])
    con.commit()
    con.close()
    files["c21"] = data / "c21_web.csv"
    files["c21"].write_text("Region,Units\n" + "".join(f"{regions[i % 4]},{i + 1}\n" for i in range(5)), encoding="utf-8")
    for key in ("c23", "c24", "c25", "c26", "c27"):
        files[key] = data / f"{key}_refresh.xlsx"
    files["c28"] = data / "c28_columns.csv"
    files["c28"].write_text("Region,Units,Amount\n" + "".join(f"{regions[i % 4]},{i + 1},{(i + 1) * 10}\n" for i in range(6)), encoding="utf-8")
    files["c29a"] = data / "c29_sales.csv"
    files["c29a"].write_text("Region,Units\n" + "".join(f"{regions[i % 4]},{i + 1}\n" for i in range(6)), encoding="utf-8")
    files["c29b"] = data / "c29_regions.csv"
    files["c29b"].write_text("Code,Manager\nNorth,Ann\nSouth,Ben\nEast,Cy\n", encoding="utf-8")  # West has no manager: left outer gives null
    files["c30a"] = data / "c30_first.csv"
    files["c30a"].write_text("Region,Units\nNorth,1\nSouth,2\n", encoding="utf-8")
    files["c30b"] = data / "c30_second.csv"
    files["c30b"].write_text("Region,Units,Extra\nEast,3,x\nWest,4,y\n", encoding="utf-8")
    files["c31"] = data / "c31_table_and_name.xlsx"
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.table import Table

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Data"
    for row in [["Region", "Units"]] + [[regions[i % 4], i + 1] for i in range(6)]:
        sheet.append(row)
    sheet.add_table(Table(displayName="SalesTable", ref="A1:B7"))
    sheet["D1"], sheet["D2"], sheet["D3"] = "Code", "x", "y"
    book.defined_names["CodeList"] = DefinedName("CodeList", attr_text="Data!$D$1:$D$3")
    book.save(files["c31"])
    files["c32"] = data / "c32_hidden_sheet.xlsx"
    book = openpyxl.Workbook()
    book.active.title = "Visible"
    book.active.append(["Region", "Units"])
    book.active.append(["North", 1])
    hidden = book.create_sheet("Secret")
    hidden.append(["Key", "Value"])
    hidden.append(["a", 1])
    hidden.sheet_state = "hidden"
    book.save(files["c32"])
    files["c33"] = data / "c33_datetime.xlsx"
    _xlsx(files["c33"], {"Events": [["Name", "Stamp", "Day"]] + [
        [f"e{i + 1}", datetime.datetime(2024, 3, i + 1, 9 + i, 30, 15), datetime.date(2024, 3, i + 1)] for i in range(6)]})
    files["c34"] = data / "c34_cp1252.csv"
    files["c34"].write_bytes("Name,City\nRené,Zürich\nJosé,Málaga\nAnaïs,Genève\n".encode("cp1252"))
    files["c35"] = data / "c35_thousand_rows.csv"
    files["c35"].write_text("Id,Region,Units\n" + "".join(f"{i + 1},{regions[i % 4]},{i % 9 + 1}\n" for i in range(1000)), encoding="utf-8")


def _cache_formula_values(path: Path, values: dict[str, int]) -> None:
    """openpyxl saves no cached result for a formula cell; write the values Excel would have saved (saved result = the cell value)."""
    import re
    import zipfile

    with zipfile.ZipFile(path) as zin:
        items = [(info, zin.read(info.filename)) for info in zin.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zout:
        for info, blob in items:
            if info.filename == "xl/worksheets/sheet1.xml":
                text = blob.decode("utf-8")
                for ref, value in values.items():
                    text = re.sub(rf'(<c r="{ref}"[^>]*><f>[^<]*</f>)<v></v>', rf"\g<1><v>{value}</v>", text)
                blob = text.encode("utf-8")
            zout.writestr(info.filename, blob)


def _write_refresh_base(path: Path) -> None:
    path.write_text("Region,Units\n" + "".join(f"{r},{i + 1}\n" for i, r in enumerate(["North", "South", "East", "West"])), encoding="utf-8")


# ------------------------------------------------------------------ report

class Report:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.case = ""
        self.title = ""

    def add(self, check: str, status: str, app: str, pbi: str) -> None:
        self.rows.append({"case": self.case, "title": self.title, "check": check, "status": status,
                          "app": str(app)[:400], "power_bi": pbi})

    def check(self, check: str, ok: bool, app: Any, pbi: str) -> None:
        self.add(check, "PASS" if ok else "GAP", repr(app) if not isinstance(app, str) else app, f"{pbi} ({DOCS})")

    def crash(self, check: str, exc: BaseException) -> None:
        last = traceback.extract_tb(exc.__traceback__)[-1]
        self.add(check, "CRASH", f"{type(exc).__name__}: {exc} at {Path(last.filename).name}:{last.lineno}", "no exception")

    def counts(self) -> dict[str, int]:
        out = {"PASS": 0, "GAP": 0, "CRASH": 0}
        for row in self.rows:
            out[row["status"]] = out.get(row["status"], 0) + 1
        return out


# ------------------------------------------------------------------ in-process harness (real controller, real dialogs)

class Harness:
    def __init__(self) -> None:
        from PySide6.QtWidgets import QApplication

        self.qt = QApplication.instance() or QApplication(["transfer sweep"])
        self.messages: list[str] = []

    def spin(self, n: int = 5) -> None:
        for _ in range(n):
            self.qt.processEvents()

    def controller(self):
        from analytics_studio.controller import StudioController

        return StudioController()

    def _box(self, _parent, title, text, *args, **kwargs):
        self.messages.append(f"{title}: {text}")
        return 0

    def run(self, controller, path: Path, *, kind: str, action: str, sheets: list[str] | None = None,
            sheet: str | None = None, editor: Callable | None = None, delimiter: str | None = None,
            encoding: str | None = None) -> dict[str, Any]:
        """Navigator -> Load or Transform Data (real dialogs). Returns what the Navigator and the editor showed."""
        from unittest.mock import patch

        from PySide6.QtWidgets import QDialog

        from analytics_studio.import_preview_dialog import FileImportPreviewDialog
        from analytics_studio.local_table_dialogs import TransformDataDialog

        seen: dict[str, Any] = {"messages": self.messages}

        def wait(dialog) -> None:
            deadline = time.monotonic() + 10
            while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
                self.qt.processEvents()
                time.sleep(0.005)
            self.spin()

        def navigator(dialog) -> int:
            dialog.show()
            wait(dialog)
            if kind in {"excel", "sqlite"} and sheets:
                dialog.navigator_select_multiple.setChecked(True)
                root = dialog.navigator_tree.topLevelItem(0)
                from PySide6.QtCore import Qt

                for i in range(root.childCount()):
                    child = root.child(i)
                    if child.text(0) in sheets:
                        child.setCheckState(0, Qt.CheckState.Checked)
                self.spin()
            elif sheet is not None:
                dialog.sheet_combo.setCurrentText(sheet)
                wait(dialog)
            if encoding is not None:
                dialog.encoding_combo.setCurrentIndex(dialog.encoding_combo.findData(encoding))
                wait(dialog)
            if delimiter is not None:
                dialog.delimiter_combo.setCurrentIndex(dialog.delimiter_combo.findData(delimiter))
                wait(dialog)
            cand = dialog._preview_candidate
            seen["nav_error"] = dialog.error_label.text()
            if not (dialog.import_button.isEnabled() if action == "load" else dialog.transform_button.isEnabled()):
                seen["nav_blocked"] = True
                return int(QDialog.DialogCode.Rejected)
            seen["nav_headers"] = list(cand.headers) if cand is not None else None
            seen["nav_rows"] = cand.row_count if cand is not None else None
            seen["nav_options"] = dict(cand.options) if cand is not None else None
            seen["nav_count_text"] = dialog.count_label.text()
            seen["nav_tree"] = [dialog.navigator_tree.topLevelItem(0).child(i).text(0)
                                for i in range(dialog.navigator_tree.topLevelItem(0).childCount())
                                ] if dialog.navigator_tree.topLevelItemCount() else []
            if hasattr(dialog, "table_combo"):
                seen["nav_tables"] = [dialog.table_combo.itemText(i) for i in range(dialog.table_combo.count())]
                seen["nav_multi_checkbox"] = bool(getattr(dialog, "navigator_select_multiple", None) and dialog.navigator_select_multiple.isVisible())
            seen["nav_delimiter"] = dialog.delimiter_combo.currentData() if kind == "csv" and hasattr(dialog, "delimiter_combo") else None
            (dialog.import_button if action == "load" else dialog.transform_button).click()
            deadline = time.monotonic() + 20
            while dialog.result() != QDialog.DialogCode.Accepted and time.monotonic() < deadline:
                self.qt.processEvents()
                time.sleep(0.005)
            return dialog.result()

        def editor_exec(dialog) -> int:
            seen["queries"] = {}
            for query_id in list(dialog._query_order):
                dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
                self.spin()
                preview = dialog._preview_candidate
                seen["queries"][query_id] = {
                    "labels": [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())],
                    "steps": copy.deepcopy(dialog._steps),
                    "headers": list(preview.headers) if preview is not None else None,
                    "rows": preview.row_count if preview is not None else None,
                    "preview_rows": list(preview.rows[:30]) if preview is not None else [],
                    "name": dialog.query_list.item(dialog._query_order.index(query_id)).text(),
                    "error": dialog.error_label.text(),
                }
            seen["editor"] = dialog
            if editor is not None:
                return editor(dialog, seen)
            return QDialog.DialogCode.Rejected

        with (
            patch.object(FileImportPreviewDialog, "exec", new=navigator),
            patch.object(TransformDataDialog, "exec", new=editor_exec),
            patch("PySide6.QtWidgets.QMessageBox.critical", new=self._box),
            patch("PySide6.QtWidgets.QMessageBox.warning", new=self._box),
            patch("analytics_studio.controller.QMessageBox.critical", new=self._box),
            patch("analytics_studio.controller.QMessageBox.warning", new=self._box),
        ):
            seen["result"] = controller._import_file_path(path, expected_kind=kind)
        self.spin()
        return seen

    def open_editor(self, controller, editor: Callable) -> Any:
        """Open Transform Data on the loaded queries; editor(dialog, seen) returns the dialog result."""
        from unittest.mock import patch

        from analytics_studio.local_table_dialogs import TransformDataDialog

        seen: dict[str, Any] = {}

        def editor_exec(dialog) -> int:
            seen["editor"] = dialog
            return editor(dialog, seen)

        with (
            patch.object(TransformDataDialog, "exec", new=editor_exec),
            patch("PySide6.QtWidgets.QMessageBox.critical", new=self._box),
            patch("PySide6.QtWidgets.QMessageBox.warning", new=self._box),
            patch("analytics_studio.controller.QMessageBox.critical", new=self._box),
            patch("analytics_studio.controller.QMessageBox.warning", new=self._box),
        ):
            seen["result"] = controller.transform_data_dialog()
        self.spin()
        return seen


def tables(controller) -> dict[str, dict[str, Any]]:
    """Model tables by name: headers, rows, column types."""
    out = {}
    for table in controller._project["model"]["tables"]:
        cand = controller._loaded_candidates.get(table.get("source_id") or table.get("id"))
        out[table["name"]] = {
            "headers": list(cand.headers) if cand is not None else [],
            "rows": list(cand.rows) if cand is not None else [],
            "types": dict(table.get("column_types", {})),
            "source_id": table.get("source_id") or table.get("id"),
        }
    return out


def first_last(rows: list[dict], column: str) -> tuple[Any, Any]:
    return (rows[0].get(column), rows[-1].get(column)) if rows else (None, None)


def source_id_of(controller, sheet: str | None = None) -> str:
    return next(s["id"] for s in controller._project["data_sources"]
                if sheet is None or s["parser_options"].get("sheet_name") == sheet)


NUMERIC = {"whole_number", "decimal_number", "fixed_decimal", "currency", "number"}
DATE_LIKE = {"date", "datetime"}


# ------------------------------------------------------------------ the cases

def case_c01(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    seen = h.run(c, files["c01"], kind="csv", action="load")
    t = next(iter(tables(c).values()))
    r.check("columns", t["headers"] == ["Region", "Product", "Units", "Amount", "Order date"], t["headers"],
            "5 columns, header row promoted")
    r.check("row_count", len(t["rows"]) == 12, len(t["rows"]), "12 rows")
    r.check("amount_type_number", t["types"].get("Amount") in NUMERIC, t["types"].get("Amount"),
            'quoted "1,234.50" with the en-US culture is typed as a number (decimal)')
    from analytics_studio.transformations import _convert_value

    first, last = first_last(t["rows"], "Amount")
    try:
        numbers = (str(_convert_value(first, "decimal_number", 1, "Amount")), str(_convert_value(last, "decimal_number", 12, "Amount")))
    except Exception as exc:  # noqa: BLE001
        numbers = (f"error: {exc}"[:90], "")
    r.check("amount_values", numbers[0] in {"1234.5", "1234.50"} and numbers[1] in {"14814", "14814.0", "14814.00"},
            f"stored text first={first!r} last={last!r}; read as numbers: {numbers}",
            "first 1234.5, last 14814 (thousands separators removed)")
    r.check("units_type_whole", t["types"].get("Units") == "whole_number", t["types"].get("Units"), "Units is a whole number")
    r.check("date_type", t["types"].get("Order date") in DATE_LIKE, t["types"].get("Order date"), "ISO dates detected as date")
    seen = h.run(h.controller(), files["c01"], kind="csv", action="transform")
    q = next(iter(seen["queries"].values()))
    changed = next((s for s in q["steps"] if s["op"] == "transform_column_types"), None)
    types = dict(map(tuple, changed["columns"])) if changed else {}
    r.check("transform_amount_type_number", types.get("Amount") in NUMERIC, types.get("Amount"),
            "Transform Data Changed Type gives Amount a number type too")


def case_c01old(h: Harness, r: Report, files: dict) -> None:
    """UX4.1: a project saved before import rules 2 (tests/fixtures/ux4_rules1_project.npa, written by fix37 code) opens, and its
    table keeps the rules it was imported under: Amount stays text, the repeated header stays Name_2, the blank column stays text."""
    c = h.controller()
    from unittest.mock import patch

    with patch("analytics_studio.controller.QMessageBox.critical", new=h._box):
        opened = c.open_project_path(files["c01old"])
    t = next(iter(tables(c).values())) if opened else {"headers": [], "types": {}, "rows": []}
    r.check("old_project_opens", bool(opened), f"opened={opened}; {h.messages[-1:]}", "the saved rules-1 project opens")
    r.check("old_amount_stays_text", t["types"].get("Amount") == "text", t["types"].get("Amount"),
            "a table imported before UX4 keeps Amount as text on open (import rules 1; no migration)")
    r.check("old_duplicate_name_stays", t["headers"][3:4] == ["Name_2"], t["headers"], "the repeated header keeps its saved name Name_2")
    r.check("old_blank_stays_text", t["types"].get("Blank") == "text", t["types"].get("Blank"), "the blank column keeps its saved type")


def case_c02(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    seen = h.run(c, files["c02"], kind="csv", action="load")
    t = next(iter(tables(c).values()))
    r.check("delimiter_detected", t["headers"] == ["Region", "Product", "Amount"],
            f"headers={t['headers']} navigator delimiter={seen.get('nav_delimiter')!r}",
            "the From Text/CSV dialog detects the semicolon delimiter and shows 3 columns")
    r.check("row_count", len(t["rows"]) == 8, len(t["rows"]), "8 rows")
    c = h.controller()
    h.run(c, files["c02"], kind="csv", action="load", delimiter=";")
    t = next(iter(tables(c).values()))
    amount = t["rows"][0].get("Amount") if t["rows"] else None
    r.check("decimal_comma_value", str(amount) in {"12.5", "12.50", "12,5", "12,50"} and t["types"].get("Amount") in NUMERIC | {"text"},
            f"headers={t['headers']} first Amount={amount!r}, type={t['types'].get('Amount')}",
            "decimal comma follows the file locale setting of the dialog; either 12.5 as a number or text 12,5 is a valid result")


def case_c03(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    h.run(c, files["c03"], kind="csv", action="load")
    t = next(iter(tables(c).values()))
    r.check("bom_not_in_first_header", t["headers"][:1] == ["Region"], t["headers"], "UTF-8 BOM removed: first header is Region")
    r.check("trailing_blank_line", len(t["rows"]) == 6, f"{len(t['rows'])} rows", "6 rows (the blank trailing line is not a row)")
    r.check("units_type_whole", t["types"].get("Units") == "whole_number", t["types"], "Units is a whole number")


def case_c04(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    h.run(c, files["c04"], kind="csv", action="load")
    t = next(iter(tables(c).values()))
    r.check("empty_column_kept", t["headers"] == ["Region", "Notes", "Units"], t["headers"], "the all-blank column Notes is kept")
    r.check("empty_column_type_any", t["types"].get("Notes") == "any", t["types"].get("Notes"),
            "a column of only nulls has type any")
    r.check("empty_column_values", all(row.get("Notes") in (None, "") for row in t["rows"]), t["rows"][:1], "all cells null")
    seen = h.run(h.controller(), files["c04"], kind="csv", action="transform")
    q = next(iter(seen["queries"].values()))
    changed = next((s for s in q["steps"] if s["op"] == "transform_column_types"), None)
    types = dict(map(tuple, changed["columns"])) if changed else {}
    r.check("transform_changed_type_any", types.get("Notes") == "any", types.get("Notes"), "Changed Type has type any for Notes")


def case_c05(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    h.run(c, files["c05"], kind="excel", action="load")
    t = next(iter(tables(c).values()))
    r.check("title_promoted_as_header", t["headers"][:1] == ["Costs by region"], t["headers"],
            "the first row of the used range is promoted: title is the first header")
    r.check("row_count", len(t["rows"]) == 6, len(t["rows"]), "6 data rows (blank row, header row, 4 data rows)")
    seen = h.run(h.controller(), files["c05"], kind="excel", action="transform")
    q = next(iter(seen["queries"].values()))
    r.check("transform_steps", q["labels"] == ["Source", "Navigation", "Promoted Headers", "Changed Type"], q["labels"],
            "Source, Navigation, Promoted Headers, Changed Type")
    r.check("load_equals_transform_headers", q["headers"] == t["headers"], f"load={t['headers']} transform={q['headers']}",
            "Load and Transform Data show the same columns")


def case_c06(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    h.run(c, files["c06"], kind="excel", action="load")
    t = next(iter(tables(c).values()))
    r.check("merged_header_first", t["headers"][:1] == ["Region and product"], t["headers"], "A1 holds the merged text; first header")
    r.check("merged_header_second_column2", t["headers"][1:2] == ["Column2"], t["headers"],
            "the second merged cell is empty: Table.PromoteHeaders names it Column2")
    r.check("row_count", len(t["rows"]) == 6, len(t["rows"]), "6 data rows (the Region/Product row is data)")


def case_c07(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    h.run(c, files["c07"], kind="excel", action="load")
    t = next(iter(tables(c).values()))
    r.check("real_date_type", t["types"].get("Real date") in DATE_LIKE, t["types"].get("Real date"),
            "date cells are typed date or datetime")
    first, last = first_last(t["rows"], "Real date")
    r.check("real_date_values", str(first)[:10] == "2024-01-01" and str(last)[:10] == "2024-01-08", f"first={first!r} last={last!r}",
            "2024-01-01 .. 2024-01-08")
    r.check("iso_text_is_typed_date", t["types"].get("ISO text") == "date", t["types"].get("ISO text"),
            "DT-009 KEPT (UX4.1; from docs, not measured; (guess) that Power BI types them date): Power Query's type detection works "
            "on the values for Excel too, so ISO text cells are typed date. Measuring in parked brief Q_UX4_P")
    r.check("serial_number_type", t["types"].get("Serial") in NUMERIC, t["types"].get("Serial"),
            "a plain number cell stays a number (not turned into a date)")
    first, last = first_last(t["rows"], "Serial")
    r.check("serial_values", str(first) in {"45292", "45292.0"} and str(last) in {"45299", "45299.0"}, f"first={first!r} last={last!r}",
            "45292 .. 45299 unchanged")


def case_c08(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    h.run(c, files["c08"], kind="excel", action="load", sheets=["Sheet1", "Sheet3", "Sheet5"])
    t = tables(c)
    r.check("three_tables", sorted(t) == ["Sheet1", "Sheet3", "Sheet5"], sorted(t), "3 tables, one per ticked sheet")
    for n in (1, 3, 5):
        tab = t.get(f"Sheet{n}")
        ok = bool(tab) and tab["headers"] == ["Region", f"Value{n}"] and len(tab["rows"]) == n + 2
        r.check(f"sheet{n}_columns_rows", ok, (tab["headers"], len(tab["rows"])) if tab else None,
                f"Region, Value{n}; {n + 2} rows")


def case_c09(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    seen = h.run(c, files["c09"], kind="excel", action="transform", sheets=["Sheet2", "Sheet4"])
    queries = seen.get("queries", {})
    r.check("two_queries", sorted(q["name"] for q in queries.values()) == ["Sheet2", "Sheet4"],
            sorted(q["name"] for q in queries.values()), "2 queries, Sheet2 and Sheet4")
    for q in queries.values():
        r.check(f"steps_{q['name']}", q["labels"] == ["Source", "Navigation", "Promoted Headers", "Changed Type"], q["labels"],
                "Source, Navigation, Promoted Headers, Changed Type")


def case_c10(h: Harness, r: Report, files: dict) -> None:
    from PySide6.QtWidgets import QDialog

    c = h.controller()
    h.run(c, files["c10"], kind="csv", action="load")
    before = next(iter(tables(c).values()))
    sid = before["source_id"]

    def editor(dialog, seen) -> int:
        dialog.query_list.setCurrentRow(dialog._query_order.index(sid))
        h.spin()
        dialog._add_step({"op": "remove_column", "column": "Product"})
        dialog._add_step({"op": "remove_column", "column": "Amount"})
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

    try:
        seen = h.open_editor(c, editor)
    except Exception as exc:  # report what the add-step route does; the real UI adds steps through the ribbon
        r.crash("remove_columns_then_apply", exc)
        return
    after = next(iter(tables(c).values()))
    r.check("apply_succeeded", bool(seen.get("result")), f"result={seen.get('result')} status={c.statusMessage!r}", "Close & Apply succeeds")
    r.check("model_follows_columns", after["headers"] == ["Region", "Units"], after["headers"], "model table has Region, Units")
    r.check("model_types_follow", set(after["types"]) == {"Region", "Units"}, sorted(after["types"]), "types only for the kept columns")
    r.check("row_count_kept", len(after["rows"]) == 8, len(after["rows"]), "8 rows")


def case_c11(h: Harness, r: Report, files: dict) -> None:
    path = files["c11"]
    _write_refresh_base(path)
    c = h.controller()
    h.run(c, path, kind="csv", action="load")
    first = next(iter(tables(c).values()))
    r.check("before_refresh_rows", len(first["rows"]) == 4, len(first["rows"]), "4 rows")
    path.write_text("Region,Units\nNorth,99\nSouth,2\nEast,3\nWest,4\nNorth,5\nSouth,6\n", encoding="utf-8")
    c._active_source_id = first["source_id"] if hasattr(c, "_active_source_id") else None
    c.refresh_all_sources()
    h.spin(30)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and len(next(iter(tables(c).values()))["rows"]) != 6:
        h.spin()
        time.sleep(0.02)
    after = next(iter(tables(c).values()))
    r.check("after_refresh_rows", len(after["rows"]) == 6, f"{len(after['rows'])} rows; status={c.statusMessage!r}", "6 rows after Refresh")
    r.check("after_refresh_value", str(after["rows"][0].get("Units")) == "99" if after["rows"] else False,
            after["rows"][0] if after["rows"] else None, "first Units is 99")
    _write_refresh_base(path)


def _import_edit_case(h: Harness, r: Report, files: dict, key: str, kind: str, label: str) -> None:
    """c12: four edits of the import steps of a LOADED query, each on a fresh load. Two rows per edit: does the editor take it,
    and does Close & Apply take it (the table then follows)."""
    from PySide6.QtWidgets import QDialog

    from analytics_studio.transformations import apply_transformations

    path = files[key]

    def op_index(dialog, op: str) -> int:
        return next((i for i, s in enumerate(dialog._steps) if s["op"] == op), -1)

    def scenario(name: str, mutate: Callable, want_ops: list[str], pbi: str, *, refused_step: str | None = None,
                 fix: Callable | None = None, fix_ops: list[str] | None = None) -> None:
        c = h.controller()
        h.run(c, path, kind=kind, action="load")
        before = next(iter(tables(c).values()))
        sid = before["source_id"]
        shown: dict[str, Any] = {}

        def editor(dialog, seen) -> int:
            dialog.query_list.setCurrentRow(dialog._query_order.index(sid))
            h.spin()
            shown["ops_before"] = [s["op"] for s in dialog._steps]
            mutate(dialog, shown)
            shown["ops_after"] = [s["op"] for s in dialog._steps]
            shown["editor_error"] = dialog.error_label.text()
            dialog._accept_candidate()
            if refused_step is not None:  # DT-002: Close & Apply refuses while a step errors; then fix it and apply again
                shown["refusal"] = dialog.error_label.text()
                shown["refused"] = dialog.accepted_queries is None
                shown["mid_table"] = copy.deepcopy(next(iter(tables(c).values())))
                if shown["refused"] and fix is not None:
                    fix(dialog, shown)
                    shown["ops_fixed"] = [s["op"] for s in dialog._steps]
                    dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        h.messages.clear()
        try:
            seen = h.open_editor(c, editor)
        except Exception as exc:
            r.crash(f"{label}_{name}", exc)
            return
        taken = shown.get("ops_after") == want_ops and bool(shown.get("changed", True))
        r.check(f"{label}_{name}__editor", taken,
                f"steps {shown.get('ops_before')} -> {shown.get('ops_after')}; error shown: {shown.get('editor_error')!r}",
                f"the editor takes the edit (steps become {want_ops}); a step that now fails shows its error, nothing is refused. {pbi}")
        if not taken:
            return
        after = next(iter(tables(c).values()))
        applied = bool(seen.get("result"))
        if refused_step is not None:
            mid = shown.get("mid_table", {})
            refused = bool(shown.get("refused")) and refused_step in str(shown.get("refusal"))
            unchanged = mid.get("headers") == before["headers"] and mid.get("types") == before["types"]
            r.check(f"{label}_{name}__apply", refused and unchanged,
                    f"refused={shown.get('refused')}; refusal={shown.get('refusal')!r}; table after the refusal "
                    f"{mid.get('headers')} (before {before['headers']})",
                    f"Close & Apply refuses, names the step {refused_step!r}, the model table is unchanged (docs, not measured): "
                    f"{pbi}")
            fixed = (applied and shown.get("ops_fixed") == fix_ops
                     and after["headers"] == ["Column1", "Column2", "Column3"][:len(after["headers"])]
                     and after["headers"] != before["headers"])
            r.check(f"{label}_{name}__apply_after_fix", fixed,
                    f"steps {shown.get('ops_fixed')}; applied={applied}; table columns {after['headers']}, types {after['types']}",
                    "after the errored step is deleted Close & Apply applies and the table follows (columns Column1..)")
            return
        r.check(f"{label}_{name}__apply", applied,
                f"applied={applied}; status={c.statusMessage!r}; table columns {after['headers']}, types {after['types']}",
                f"Close & Apply loads the edited query, the table follows. {pbi}")

    def delete(op: str):
        def mutate(dialog, shown):
            i = op_index(dialog, op)
            dialog._select_step_row(i)
            dialog._remove_step()
        return mutate

    scenario("delete_changed_type", delete("transform_column_types"), ["promote_headers"],
             "types become any, the preview follows")
    scenario("delete_promoted_headers", delete("promote_headers"), ["transform_column_types"],
             "columns become Column1..; Changed Type then shows 'column Region of the table was not found' as a step error",
             refused_step="Changed Type", fix=delete("transform_column_types"), fix_ops=[])

    def reorder(dialog, shown):
        dialog._add_step({"op": "sort_rows", "column": "Units", "direction": "asc"})
        i = len(dialog._steps) - 1
        dialog._select_step_row(i)
        for _ in range(i - op_index(dialog, "transform_column_types")):
            dialog._move_step(-1)

    scenario("reorder_user_step_above_changed_type", reorder, ["promote_headers", "sort_rows", "transform_column_types"],
             "a user step can be moved above Changed Type")

    def edit_type(dialog, shown):
        i = op_index(dialog, "transform_column_types")
        edited = copy.deepcopy(dialog._steps[i])
        edited["columns"] = [[n, "text" if n == "Units" else t] for n, t in edited["columns"]]
        dialog._steps[i] = edited  # the form builds exactly this step list; replay it as the form does
        dialog._preview_candidate = apply_transformations(dialog._source_candidate, dialog._steps,
                                                          parameters=dialog._parameter_values(),
                                                          initial_types=dialog._active_source_types())

    scenario("edit_changed_type_units_to_text", edit_type, ["promote_headers", "transform_column_types"],
             "Units becomes text in the model after Close & Apply")


def case_c12(h: Harness, r: Report, files: dict) -> None:
    _import_edit_case(h, r, files, "c12x", "excel", "excel")
    _import_edit_case(h, r, files, "c12c", "csv", "csv")


def case_c13(h: Harness, r: Report, files: dict) -> None:
    for key, kind in (("c13", "excel"), ("c13c", "csv")):
        c = h.controller()
        h.run(c, files[key], kind=kind, action="load")
        t = next(iter(tables(c).values()))
        r.check(f"{kind}_load_blank_header_name", t["headers"] == ["Region", "Column2", "Units"], t["headers"],
                "a null header cell becomes Column2 (Table.PromoteHeaders: Column + position, no space)")
        seen = h.run(h.controller(), files[key], kind=kind, action="transform")
        q = next(iter(seen["queries"].values()))
        r.check(f"{kind}_transform_blank_header_name", q["headers"] == ["Region", "Column2", "Units"], q["headers"],
                "Column2 in Transform Data too")


def case_c14(h: Harness, r: Report, files: dict) -> None:
    for key, kind in (("c14", "excel"), ("c14c", "csv")):
        c = h.controller()
        h.run(c, files[key], kind=kind, action="load")
        t = next(iter(tables(c).values()))
        seen = h.run(h.controller(), files[key], kind=kind, action="transform")
        q = next(iter(seen["queries"].values()))
        r.check(f"{kind}_load_duplicate_name", t["headers"] == ["Name", "Name_1", "Units"], t["headers"],
                "UX4.1 import rules 2 (DT-006): a repeated header is Name, Name_1, the measured answer of Table.PromoteHeaders "
                "(tests/pq_promote_headers_answers.json h0128: a, a_1)")
        r.check(f"{kind}_load_equals_transform", t["headers"] == q["headers"], f"load={t['headers']} transform={q['headers']}",
                "Load and Transform Data show the same column names (DT-006: both Name_1 under import rules 2)")


def case_c15(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    h.run(c, files["c15"], kind="excel", action="load")
    t = next(iter(tables(c).values()))
    ratio = [row.get("Ratio") for row in t["rows"]]
    r.check("error_cell_not_a_crash", len(t["rows"]) == 5, f"{len(t['rows'])} rows", "5 rows; the file loads")
    r.check("load_error_cell_is_blank", ratio[1] is None, f"Ratio column in the model = {ratio}",
            "a cell error loads as blank into the model (measured on the VM 2026-12-09, controller.py:329 FIX23)")
    seen = h.run(h.controller(), files["c15"], kind="excel", action="transform")
    q = next(iter(seen["queries"].values()))
    cell = q["preview_rows"][1].get("Ratio") if len(q["preview_rows"]) > 1 else None
    r.check("transform_preview_shows_error", cell is not None and type(cell).__name__ == "PowerQueryCellError",
            f"Power Query preview cell = {cell!r}"[:200], "the editor preview shows Error in that cell")
    formula = [row.get("Formula") for row in t["rows"]]
    r.check("formula_cell_value", [str(v) for v in formula] in (["2", "4", "6", "8", "10"], ["2.0", "4.0", "6.0", "8.0", "10.0"]),
            f"Formula column = {formula}", "a formula cell reads as the result Excel saved in the file: 2, 4, 6, 8, 10")


# ------------------------------------------------------------------ UX4.2 cases c16..c35

def _blocked(seen: dict, c) -> str:
    return f"loaded={bool(seen.get('result'))}; navigator error={seen.get('nav_error')!r}; boxes={seen.get('messages')[-1:]}; status={c.statusMessage!r}"


def case_c16(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    seen = h.run(c, files["c16f"], kind="json", action="load")
    t = next(iter(tables(c).values()), {"headers": [], "rows": [], "types": {}})
    r.check("flat_headers", t["headers"] == ["id", "name", "amount", "active"], t["headers"], "4 columns, one per JSON field")
    r.check("flat_rows", len(t["rows"]) == 6, len(t["rows"]), "6 rows")
    r.check("flat_types", t["types"].get("id") in NUMERIC and t["types"].get("amount") in NUMERIC,
            t["types"], "JSON numbers are typed as numbers")
    c = h.controller()
    seen = h.run(c, files["c16"], kind="json", action="load")
    t = next(iter(tables(c).values()), {"headers": [], "rows": [], "types": {}})
    r.check("nested_object_loads", bool(seen.get("result")) and len(t["rows"]) == 6, _blocked(seen, c),
            "a JSON array of records with a nested object loads: the nested column is a Record column, expandable in Power Query")
    # Expected tables come from plain Python on the same list of dicts that wrote the file (no value is taken from the app).
    source = c16_source_rows()
    seen = h.run(h.controller(), files["c16"], kind="json", action="transform")
    q = next(iter(seen["queries"].values()))
    r.check("nested_object_headers", q["headers"] == ["id", "name", "address"], q["headers"],
            "in Transform Data, before Expand, the table has the columns id, name, address (the nested object stays one Record column)")
    r.check("nested_object_cells_before_expand",
            _same_cells(q["preview_rows"], [{"id": d["id"], "name": d["name"], "address": d["address"]} for d in source], record_columns={"address"}),
            f"{len(q['preview_rows'])} rows; address cells = {[type(x.get('address')).__name__ for x in q['preview_rows']]}",
            "6 rows; id and name equal the source; every address cell is a Record whose fields equal the source dict (city, zip)")
    r.check("nested_object_model_text", [row.get("address") for row in c._rows] == ["[Record]"] * len(source),
            [row.get("address") for row in c._rows], "loaded into the model without expanding, the address column reads [Record] in each of the 6 rows (guess: the text Power BI shows is [Record])")
    from analytics_studio.transformations import apply_transformations
    from analytics_studio.file_import import parse_file
    cand = parse_file(files["c16"])
    expanded = apply_transformations(cand, [{"op": "expand_record_column", "column": "address", "fields": ["city", "zip"],
                                             "new_names": ["address.city", "address.zip"]}])
    want = [{"id": d["id"], "name": d["name"], "address.city": d["address"]["city"], "address.zip": d["address"]["zip"]} for d in source]
    r.check("nested_object_expand_headers", list(expanded.headers) == ["id", "name", "address.city", "address.zip"], list(expanded.headers),
            "after Expand (city, zip ticked, original name as prefix) the columns are id, name, address.city, address.zip")
    r.check("nested_object_expand_cells", _same_cells(expanded.rows, want),
            f"{len(expanded.rows)} rows; first={dict(expanded.rows[0]) if expanded.rows else None}",
            "6 rows; every cell equals the plain-Python table: (i+1, cust{i+1}, City{i+1}, 1000+i)")


def _same_cells(rows: list, expected: list[dict], record_columns: set[str] = frozenset(), table_columns: set[str] = frozenset()) -> bool:
    """Cell by cell comparison with an expected table made by plain Python; a Record / Table cell is checked by its class and fields."""
    from analytics_studio.power_query_values import NestedRecord, NestedTable

    if len(rows) != len(expected):
        return False
    for row, want in zip(rows, expected):
        if list(row.keys()) != list(want.keys()):
            return False
        for key, value in want.items():
            cell = row[key]
            if key in record_columns:
                if not isinstance(cell, NestedRecord) or dict(cell) != value:
                    return False
            elif key in table_columns:
                if not isinstance(cell, NestedTable) or [dict(x) for x in cell] != value:
                    return False
            elif cell != value or isinstance(cell, bool) != isinstance(value, bool):
                return False
    return True


def case_c17(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    h.run(c, files["c17f"], kind="xml", action="load")
    t = next(iter(tables(c).values()), {"headers": [], "rows": [], "types": {}})
    r.check("flat_headers", t["headers"] == ["name", "qty"], t["headers"], "one column per child element")
    r.check("flat_rows", len(t["rows"]) == 4, len(t["rows"]), "4 rows")
    c = h.controller()
    seen = h.run(c, files["c17"], kind="xml", action="load")
    t = next(iter(tables(c).values()), {"headers": [], "rows": [], "types": {}})
    r.check("attribute_and_repeated_elements_load", bool(seen.get("result")) and len(t["rows"]) == 4, _blocked(seen, c),
            "Xml.Tables loads the order table: attribute columns (Attribute:id), customer, and a nested table for the repeated item elements")
    # Expected tables come from plain Python on the same list of orders that wrote the XML file (no value is taken from the app).
    orders = c17_source_orders()
    r.check("attribute_column_kept", "Attribute:id" in t["headers"], t["headers"], "the attribute id is a column named Attribute:id")
    r.check("xml_headers", sorted(t["headers"]) == sorted(["customer", "item", "Attribute:id"]), t["headers"],
            "columns: customer, item (repeated elements) and Attribute:id (tests/pq_xml_tables_answers.json: elements first, attributes after)")
    want = [{"customer": o["customer"], "item": [{"Element:Text": x} for x in o["items"]], "Attribute:id": o["id"]} for o in orders]
    seen = h.run(h.controller(), files["c17"], kind="xml", action="transform")
    q = next(iter(seen["queries"].values()))
    r.check("xml_cells_4_rows", _same_cells(q["preview_rows"], [{k: w[k] for k in q["headers"]} for w in want], table_columns={"item"}),
            f"{len(q['preview_rows'])} rows; first={q['preview_rows'][0] if q['preview_rows'] else None}",
            "4 rows; Attribute:id is text '1'..'4' (answer key: Attribute:id:text); customer cust1..cust4; "
            "item is a Table cell per row holding 2 rows {Element:Text: a_i}, {Element:Text: b_i} in source order")
    from analytics_studio.transformations import apply_transformations
    from analytics_studio.file_import import parse_file
    cand = parse_file(files["c17"])
    expanded = apply_transformations(cand, [{"op": "expand_table_column", "column": "item", "fields": ["Element:Text"],
                                             "new_names": ["item.Element:Text"]}])
    flat = [{"customer": o["customer"], "item.Element:Text": x, "Attribute:id": o["id"]} for o in orders for x in o["items"]]
    headers = [h for h in cand.headers]
    flat = [{("item.Element:Text" if h == "item" else h): row[("item.Element:Text" if h == "item" else h)] for h in headers} for row in flat]
    r.check("xml_expand_item_cells_8_rows", len(expanded.rows) == 8 and _same_cells(expanded.rows, flat),
            f"{len(expanded.rows)} rows; headers={list(expanded.headers)}",
            "after Expand of item to new rows: 8 rows, item values a1,b1,a2,b2,... in source order, the order id and customer repeated")


def case_c18(h: Harness, r: Report, files: dict) -> None:
    if "c18" not in files:
        r.add("parquet", "SKIP", "pyarrow is not installed", "n/a")
        return
    c = h.controller()
    h.run(c, files["c18"], kind="parquet", action="load")
    t = next(iter(tables(c).values()), {"headers": [], "rows": [], "types": {}})
    r.check("columns_rows", t["headers"] == ["Region", "Units", "Price"] and len(t["rows"]) == 8, (t["headers"], len(t["rows"])),
            "3 columns, 8 rows")
    r.check("types_kept", t["types"].get("Units") in NUMERIC and t["types"].get("Price") in NUMERIC and t["types"].get("Region") == "text",
            t["types"], "int64 is a whole number, double is a decimal number, string is text (Parquet carries its types)")
    seen = h.run(h.controller(), files["c18"], kind="parquet", action="transform")
    q = next(iter(seen.get("queries", {}).values()), {"labels": [], "headers": []})
    r.check("transform_steps", bool(q["labels"]) and q["labels"][0] == "Source", q["labels"], "Source first, then Navigation")


def case_c19(h: Harness, r: Report, files: dict) -> None:
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog

    from analytics_studio.folder_import_dialog import FolderImportDialog

    c = h.controller()
    seen: dict[str, Any] = {}

    def folder_exec(dialog) -> int:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (dialog.preview_button.isEnabled() and dialog._files):
            h.spin()
            time.sleep(0.01)
        seen["files"] = [f.name for f in dialog._files]
        seen["source_name_default"] = dialog.source_name_checkbox.isChecked()
        dialog.preview_button.click()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and dialog._candidate is None and not dialog.error_label.text():
            h.spin()
            time.sleep(0.01)
        seen["error"] = dialog.error_label.text()
        cand = dialog._candidate
        seen["headers"] = list(cand.headers) if cand else None
        seen["rows"] = cand.row_count if cand else None
        if cand is None:
            return int(QDialog.DialogCode.Rejected)
        dialog._accept_candidate("load")
        return int(dialog.result())

    with patch.object(FolderImportDialog, "exec", new=folder_exec), patch("analytics_studio.controller.QMessageBox.critical", new=h._box):
        ok = c.import_folder_path(files["c19"])
    h.spin()
    r.check("lists_three_files", seen.get("files") == ["part1.csv", "part2.csv", "part3.csv"], seen.get("files"), "3 files listed")
    r.check("source_name_column", bool(seen.get("headers")) and seen["headers"][0] == "Source.Name" or "Source.Name" in (seen.get("headers") or []),
            f"default checkbox={seen.get('source_name_default')}; headers={seen.get('headers')}",
            "Combine & Load adds a Source.Name column (the file name of each row)")
    t = next(iter(tables(c).values()), {"headers": [], "rows": []})
    r.check("combined_rows", bool(ok) and len(t["rows"]) == 12, f"loaded={ok}; rows={len(t['rows'])}; error={seen.get('error')!r}", "12 rows (3 files x 4)")
    r.check("combined_columns", {"Region", "Units"} <= set(t["headers"]), t["headers"], "Region and Units present")


def case_c20(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    seen = h.run(c, files["c20"], kind="sqlite", action="load", sheets=["customers", "orders"])
    listed = sorted(seen.get("nav_tables") or seen.get("nav_tree") or [])
    r.check("navigator_lists_both_tables", listed == ["customers", "orders"], f"{listed}; tree={seen.get('nav_tree')}",
            "the Navigator lists both tables (customers, orders) as a tree with check boxes")
    r.check("tick_both_tables", len(tables(c)) == 2, f"{len(tables(c))} table(s) loaded: {sorted(tables(c))}; tick boxes in the Navigator: {seen.get('nav_multi_checkbox')}",
            "tick both tables and Load: two tables in the model")
    counts = {name: len(t["rows"]) for name, t in tables(c).items()}
    r.check("row_counts", counts == {"customers": 5, "orders": 8}, f"{counts}", "customers 5 rows, orders 8 rows (the synthetic file)")


def case_c21(h: Harness, r: Report, files: dict) -> None:
    import functools
    import http.server
    import threading
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog

    from analytics_studio.web_import import WebImportError, validate_web_url
    from analytics_studio.web_import_dialog import WebImportDialog

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(files["c21"].parent))
    handler.log_message = lambda *a, **k: None  # type: ignore[attr-defined]
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/{files['c21'].name}"
        try:
            validate_web_url(url)
            message = "accepted"
        except WebImportError as exc:
            message = str(exc)
        r.check("http_url_accepted", message == "accepted", message,
                "Web.Contents / From Web accepts an http:// URL (anonymous GET) and reads the CSV")
        seen: dict[str, Any] = {}

        def fake_exec(dialog) -> int:  # the real From Web dialog: type the address, Connect, Load
            dialog.url_edit.setText(url)
            dialog.connect_button.click()
            deadline = time.monotonic() + 30
            while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
                h.qt.processEvents()
                time.sleep(0.005)
            dialog.import_button.click()
            seen["result"] = dialog.result()
            return int(dialog.result() or QDialog.DialogCode.Rejected)

        c = h.controller()
        with patch.object(WebImportDialog, "exec", new=fake_exec):
            c._import_web_dialog()
        h.spin()
        want = [line.split(",") for line in files["c21"].read_text(encoding="utf-8").splitlines()]
        t = next(iter(tables(c).values()), {"headers": [], "rows": []})
        got = [list(t["headers"])] + [[str(row.get(name)) for name in t["headers"]] for row in t["rows"]]
        r.check("cells_over_http", got == want, f"{got}", f"the header and 5 rows of the served CSV: {want}")
    finally:
        server.shutdown()


def case_c22(h: Harness, r: Report, files: dict) -> None:
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog

    from analytics_studio.power_query_m import PowerQueryMEditorDialog

    c = h.controller()
    seen: dict[str, Any] = {}
    script = 'let Source = #table({"A", "B"}, {{1, "x"}, {2, "y"}, {3, "z"}}) in Source'

    def fake_exec(dialog) -> int:
        dialog.editor.setPlainText(script)
        dialog._evaluation_timer.timeout.emit()
        seen["done_enabled"] = dialog.done_button.isEnabled()
        seen["status"] = dialog.status_label.text()
        dialog.done_button.click()
        return int(dialog.result())

    with patch.object(PowerQueryMEditorDialog, "exec", fake_exec), patch("analytics_studio.power_query_m.QMessageBox.critical"), \
            patch("analytics_studio.power_query_m.QMessageBox.warning"):
        ok = c.blank_query_dialog()
    h.spin()
    t = next(iter(tables(c).values()), {"headers": [], "rows": [], "types": {}})
    r.check("done_creates_table", bool(ok) and sorted(tables(c)) == ["Query1"], f"result={ok}; tables={sorted(tables(c))}; status={seen.get('status')!r}",
            "Done creates the query Query1")
    r.check("columns_rows", t["headers"] == ["A", "B"] and len(t["rows"]) == 3, (t["headers"], len(t["rows"])), "columns A, B; 3 rows")
    r.check("untyped_columns_any", t["types"].get("A") in NUMERIC | {"any"}, t["types"],
            "a #table without a type gives type any columns; the field list shows A as a number-or-any column")


def _wait_rows(h: Harness, c, n: int | None = None, timeout: float = 15) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        h.spin()
        t = next(iter(tables(c).values()), None)
        if n is not None and t and len(t["rows"]) == n:
            break
        time.sleep(0.02)
    return next(iter(tables(c).values()), {"headers": [], "rows": [], "types": {}})


def _refresh_case_load(h: Harness, files: dict, key: str, sheet: str = "Sales"):
    _refresh_book(files[key])
    c = h.controller()
    h.run(c, files[key], kind="excel", action="load", sheets=[sheet])
    return c


def _refresh(h: Harness, c) -> None:
    from unittest.mock import patch

    h.messages.clear()
    with patch("analytics_studio.controller.QMessageBox.critical", new=h._box), patch("analytics_studio.controller.QMessageBox.warning", new=h._box):
        c.refresh_all_sources()
        h.spin(30)
        time.sleep(0.5)
        h.spin(30)


def case_c23(h: Harness, r: Report, files: dict) -> None:
    c = _refresh_case_load(h, files, "c23")
    before = next(iter(tables(c).values()))
    r.check("before_rows", len(before["rows"]) == 4, len(before["rows"]), "4 rows")
    _refresh_book(files["c23"], extra_rows=2)
    _refresh(h, c)
    t = _wait_rows(h, c, 6)
    r.check("after_rows", len(t["rows"]) == 6, f"{len(t['rows'])} rows; status={c.statusMessage!r}", "6 rows after Refresh")
    r.check("types_kept", t["types"].get("Units") == before["types"].get("Units"), t["types"], "column types unchanged")


def case_c24(h: Harness, r: Report, files: dict) -> None:
    c = _refresh_case_load(h, files, "c24")
    _refresh_book(files["c24"], extra_col=True)
    _refresh(h, c)
    t = _wait_rows(h, c, None)
    r.check("new_column_appears", "Notes" in t["headers"], f"headers={t['headers']}; status={c.statusMessage!r}",
            "the new last column appears after Refresh (Changed Type lists only the old columns; Notes is type any)")
    r.check("rows_kept", len(t["rows"]) == 4, len(t["rows"]), "4 rows")


def case_c25(h: Harness, r: Report, files: dict) -> None:
    c = _refresh_case_load(h, files, "c25")
    before = copy.deepcopy(next(iter(tables(c).values())))
    _refresh_book(files["c25"], renamed=True)
    _refresh(h, c)
    t = _wait_rows(h, c, None)
    msg = " | ".join(h.messages + [c.statusMessage])
    r.check("no_crash_error_named", ("Region" in msg or "Area" in msg or "column" in msg.lower()), msg[:300],
            "the refresh fails with an error that names the missing column Region (Changed Type step: 'column Region of the table was not found'); nothing is silently changed")
    r.check("old_data_kept", t["headers"] == before["headers"] and len(t["rows"]) == len(before["rows"]),
            f"headers={t['headers']} rows={len(t['rows'])} (before {before['headers']}, {len(before['rows'])})",
            "the model keeps its last good data and columns when the refresh fails")


def case_c26(h: Harness, r: Report, files: dict) -> None:
    c = _refresh_case_load(h, files, "c26")
    before = copy.deepcopy(next(iter(tables(c).values())))
    _refresh_book(files["c26"], sheets=("Other",))
    _refresh(h, c)
    t = _wait_rows(h, c, None)
    msg = " | ".join(h.messages + [c.statusMessage])
    r.check("no_crash_error_named", "Sales" in msg or "sheet" in msg.lower() or "worksheet" in msg.lower(), msg[:300],
            "the refresh fails with a Navigation step error naming the missing sheet Sales (Key didn't match any rows)")
    r.check("old_data_kept", t["headers"] == before["headers"] and len(t["rows"]) == len(before["rows"]),
            f"headers={t['headers']} rows={len(t['rows'])}", "the model keeps its last good data when the refresh fails")


def case_c27(h: Harness, r: Report, files: dict) -> None:
    from PySide6.QtWidgets import QDialog

    c = _refresh_case_load(h, files, "c27")
    sid = next(iter(tables(c).values()))["source_id"]
    vid = c.add_visual("table", "Sales table", 40, 40, 400, 300)
    c.add_field_to_well("Fields", "Region")
    c.add_field_to_well("Fields", "Units")
    page = c._project["report"]["pages"][c.activePageIndex]
    visual = next(v for v in page["visuals"] if v["id"] == vid)
    before = copy.deepcopy(visual.get("fields"))
    r.check("visual_has_fields", before == {"Fields": ["Region", "Units"]} or bool(before), before, "the table visual holds Region and Units")

    def editor(dialog, seen) -> int:
        dialog.query_list.setCurrentRow(dialog._query_order.index(sid))
        h.spin()
        dialog._add_step({"op": "rename_column", "column": "Region", "new_name": "Area"})
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

    h.messages.clear()
    seen = h.open_editor(c, editor)
    h.spin(20)
    t = next(iter(tables(c).values()))
    page = c._project["report"]["pages"][c.activePageIndex]
    visual = next(v for v in page["visuals"] if v["id"] == vid)
    after = copy.deepcopy(visual.get("fields"))
    r.check("apply_succeeds_model_renamed", bool(seen.get("result")) and "Area" in t["headers"], f"applied={seen.get('result')}; headers={t['headers']}",
            "Close & Apply succeeds and the table has Area")
    flat = [str(x) for v in (after or {}).values() for x in (v if isinstance(v, list) else [v])]
    kept_stale = "Region" in flat
    followed = "Area" in flat
    dropped = not kept_stale and not followed
    note = f"visual fields after Close & Apply: {after}; status={c.statusMessage!r}; boxes={h.messages[-1:]}"
    r.check("visual_keeps_missing_field_visible", kept_stale and not dropped, note,
            "the visual keeps the field Region and shows it as an error / 'fix this' (the field is not silently removed, not silently re-pointed to Area)")


def case_c28(h: Harness, r: Report, files: dict) -> None:
    from PySide6.QtWidgets import QDialog

    c = h.controller()
    h.run(c, files["c28"], kind="csv", action="load")
    sid = next(iter(tables(c).values()))["source_id"]

    def editor(dialog, seen) -> int:
        dialog.query_list.setCurrentRow(dialog._query_order.index(sid))
        h.spin()
        dialog._add_step({"op": "duplicate_column", "column": "Amount", "new_name": "Amount copy"})
        dialog._add_step({"op": "transform_column_types", "columns": [["Amount copy", "text"]]})
        dialog._add_step({"op": "remove_column", "column": "Units"})
        seen["ops"] = [s["op"] for s in dialog._steps]
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

    seen = h.open_editor(c, editor)
    t = next(iter(tables(c).values()))
    r.check("apply_succeeds", bool(seen.get("result")), f"applied={seen.get('result')}; status={c.statusMessage!r}", "Close & Apply succeeds")
    r.check("columns_follow", t["headers"] == ["Region", "Amount", "Amount copy"], t["headers"], "Region, Amount, Amount copy (Units removed)")
    r.check("types_follow", t["types"].get("Amount copy") == "text" and "Units" not in t["types"], t["types"],
            "Amount copy is text; the removed column has no type")
    r.check("values_copied", [row.get("Amount copy") for row in t["rows"]][:2] in (["10", "20"], ["10.0", "20.0"]),
            [row.get("Amount copy") for row in t["rows"]][:2], "the copy holds the same values as Amount, as text")


def case_c29(h: Harness, r: Report, files: dict) -> None:
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog, QToolButton

    from analytics_studio.local_table_dialogs import MergeQueriesDialog, TransformDataDialog

    c = h.controller()
    h.run(c, files["c29a"], kind="csv", action="load")
    h.run(c, files["c29b"], kind="csv", action="load")
    left = next(t["source_id"] for n, t in tables(c).items() if n == "c29_sales")
    right = next(t["source_id"] for n, t in tables(c).items() if n == "c29_regions")
    seen: dict[str, Any] = {}

    def merge_exec(dialog) -> int:
        dialog.left_combo.setCurrentIndex(dialog.left_combo.findData(left))
        dialog.right_combo.setCurrentIndex(dialog.right_combo.findData(right))
        dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData("left_outer"))
        pair = dialog._key_pair_rows[0]
        pair["left"].setCurrentText("Region")
        pair["right"].setCurrentText("Code")
        dialog.query_name_edit.setText("Merged")
        dialog._refresh_preview() if hasattr(dialog, "_refresh_preview") else None
        dialog._accept_query()
        seen["candidate_headers"] = list(dialog.candidate.headers) if dialog.candidate else None
        seen["error"] = dialog.error_label.text()
        return QDialog.DialogCode.Accepted if dialog.candidate is not None else QDialog.DialogCode.Rejected

    def editor(dialog) -> int:
        button = dialog.findChild(QToolButton, "powerQueryMergeQueriesButton")
        with patch.object(MergeQueriesDialog, "exec", new=merge_exec):
            button.click()
        seen["order"] = list(dialog._query_order)
        merged = dialog._query_order[-1]
        dialog.query_list.setCurrentRow(dialog._query_order.index(merged))
        h.spin()
        preview = dialog._preview_candidate
        seen["preview_headers"] = list(preview.headers) if preview else None
        seen["preview_rows"] = list(preview.rows) if preview else []
        seen["labels"] = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(TransformDataDialog, "exec", new=editor), patch("analytics_studio.controller.QMessageBox.warning", new=h._box):
        ok = c.transform_data_dialog()
    h.spin()
    t = tables(c).get("Merged")
    r.check("merge_creates_query", bool(ok) and t is not None, f"applied={ok}; tables={sorted(tables(c))}; dialog error={seen.get('error')!r}",
            "Merge Queries creates the query Merged")
    if t is None:
        return
    r.check("merge_columns", t["headers"][:2] == ["Region", "Units"] and len(t["headers"]) >= 3, t["headers"],
            "Region, Units, then the right table as a column Code / Manager (Power BI: one nested table column, expanded to Manager here)")
    r.check("left_outer_keeps_all_left_rows", len(t["rows"]) == 6, len(t["rows"]), "left outer join: all 6 left rows")
    manager = next((hd for hd in t["headers"] if "Manager" in hd), None)
    west = [row.get(manager) for row in t["rows"] if row.get("Region") == "West"] if manager else []
    r.check("unmatched_is_null", bool(manager) and west and all(v in (None, "") for v in west), f"manager column={manager!r}; West rows={west}",
            "West has no match: Manager is null (blank)")


def case_c30(h: Harness, r: Report, files: dict) -> None:
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog, QToolButton

    from analytics_studio.local_table_dialogs import AppendQueriesDialog, TransformDataDialog

    c = h.controller()
    h.run(c, files["c30a"], kind="csv", action="load")
    h.run(c, files["c30b"], kind="csv", action="load")
    first = next(t["source_id"] for n, t in tables(c).items() if n == "c30_first")
    second = next(t["source_id"] for n, t in tables(c).items() if n == "c30_second")
    seen: dict[str, Any] = {}

    def append_exec(dialog) -> int:
        dialog.first_combo.setCurrentIndex(dialog.first_combo.findData(first))
        dialog.second_combo.setCurrentIndex(dialog.second_combo.findData(second))
        dialog.query_name_edit.setText("Appended")
        dialog._accept_query()
        seen["error"] = dialog.error_label.text()
        return QDialog.DialogCode.Accepted if dialog.candidate is not None else QDialog.DialogCode.Rejected

    def editor(dialog) -> int:
        button = dialog.findChild(QToolButton, "powerQueryAppendQueriesButton")
        with patch.object(AppendQueriesDialog, "exec", new=append_exec):
            button.click()
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(TransformDataDialog, "exec", new=editor), patch("analytics_studio.controller.QMessageBox.warning", new=h._box):
        ok = c.transform_data_dialog()
    h.spin()
    t = tables(c).get("Appended")
    r.check("append_creates_query", bool(ok) and t is not None, f"applied={ok}; tables={sorted(tables(c))}; dialog error={seen.get('error')!r}",
            "Append Queries creates the query Appended")
    if t is None:
        return
    r.check("append_columns_union", t["headers"] == ["Region", "Units", "Extra"], t["headers"], "the union of the columns: Region, Units, Extra")
    r.check("append_rows", len(t["rows"]) == 4, len(t["rows"]), "2 + 2 rows")
    extra = [row.get("Extra") for row in t["rows"]]
    r.check("missing_column_is_null", extra[:2] in ([None, None], ["", ""]) and extra[2:] == ["x", "y"], extra,
            "rows of the first table have null in Extra")


def case_c31(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    seen = h.run(c, files["c31"], kind="excel", action="load")
    names = seen.get("nav_tree") or []
    r.check("navigator_lists_sheet", "Data" in names, names, "the sheet Data is listed")
    r.check("navigator_lists_table_object", "SalesTable" in names, names, "the Excel Table object SalesTable is listed (as a table item, Kind = Table)")
    r.check("navigator_lists_named_range", "CodeList" in names, names, "the named range CodeList is listed (Kind = DefinedName)")


def case_c32(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    seen = h.run(c, files["c32"], kind="excel", action="load")
    names = seen.get("nav_tree") or []
    r.check("hidden_sheet_listed", "Secret" in names, names, "a hidden sheet is listed in the Navigator (Excel.Workbook returns it with Hidden = true)")
    r.check("visible_sheet_listed", "Visible" in names, names, "the visible sheet is listed")


def case_c33(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    h.run(c, files["c33"], kind="excel", action="load")
    t = next(iter(tables(c).values()), {"headers": [], "rows": [], "types": {}})
    r.check("stamp_type_datetime", t["types"].get("Stamp") == "datetime", t["types"].get("Stamp"), "a date-and-time cell is typed Date/Time (datetime)")
    r.check("stamp_value_has_time", bool(t["rows"]) and "09:30" in str(t["rows"][0].get("Stamp")), t["rows"][0].get("Stamp") if t["rows"] else None,
            "the time part is kept: 2024-03-01 09:30:15")
    r.check("day_type_date", t["types"].get("Day") in DATE_LIKE, t["types"].get("Day"), "a date-only cell is typed date")


def case_c34(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    seen = h.run(c, files["c34"], kind="csv", action="load")
    t = next(iter(tables(c).values()), {"headers": [], "rows": []})
    first = t["rows"][0].get("Name") if t["rows"] else None
    r.check("default_origin_reads_accents", first == "René", f"first Name={first!r}; Navigator error={seen.get('nav_error')!r}; blocked={seen.get('nav_blocked')}",
            "File Origin is detected (1252: Western European) and René is read correctly")
    c = h.controller()
    h.run(c, files["c34"], kind="csv", action="load", encoding="cp1252")
    t = next(iter(tables(c).values()), {"headers": [], "rows": []})
    r.check("origin_1252_reads_accents", [row.get("City") for row in t["rows"]] == ["Zürich", "Málaga", "Genève"],
            [row.get("City") for row in t["rows"]], "with File Origin 1252 the accents are right")


def case_c35(h: Harness, r: Report, files: dict) -> None:
    c = h.controller()
    seen = h.run(c, files["c35"], kind="csv", action="load")
    t = next(iter(tables(c).values()), {"rows": []})
    r.check("navigator_preview_count_text", "1,000" in str(seen.get("nav_count_text")) or "1000" in str(seen.get("nav_count_text")),
            f"nav rows={seen.get('nav_rows')}; text={seen.get('nav_count_text')!r}", "the Navigator says how many rows the file has or that it shows a part (Power BI previews the first 200 rows)")
    r.check("load_all_rows", len(t["rows"]) == 1000, len(t["rows"]), "Load reads all 1000 rows, not the preview")


CASES: list[tuple[str, str, Callable]] = [
    ("c01", "CSV comma, thousands separators in quotes", case_c01),
    ("c01old", "a project saved before import rules 2 (c01 data, old record)", case_c01old),
    ("c02", "CSV semicolon delimiter, decimal comma", case_c02),
    ("c03", "CSV with BOM and a blank trailing line", case_c03),
    ("c04", "CSV with an all-blank column", case_c04),
    ("c05", "xlsx title row and blank row above the header", case_c05),
    ("c06", "xlsx merged header cells", case_c06),
    ("c07", "xlsx dates, ISO text and serial numbers", case_c07),
    ("c08", "xlsx 6 sheets, tick 3, Load", case_c08),
    ("c09", "xlsx 6 sheets, tick 2, Transform Data", case_c09),
    ("c10", "Close & Apply after Remove Columns", case_c10),
    ("c11", "Refresh after the file changed on disk", case_c11),
    ("c12", "edit the import steps of a loaded query (Excel, CSV)", case_c12),
    ("c13", "blank header cell naming", case_c13),
    ("c14", "duplicate header names", case_c14),
    ("c15", "formula and error cells", case_c15),
    ("c16", "JSON records, nested object column", case_c16),
    ("c17", "XML with repeated elements and an attribute", case_c17),
    ("c18", "Parquet file", case_c18),
    ("c19", "Folder of 3 CSVs, combine", case_c19),
    ("c20", "SQLite with 2 tables, tick both", case_c20),
    ("c21", "Web: a CSV served from 127.0.0.1", case_c21),
    ("c22", "Blank Query with typed M", case_c22),
    ("c23", "Excel refresh after 2 rows added", case_c23),
    ("c24", "Excel refresh after a new column", case_c24),
    ("c25", "Excel refresh after a header was renamed on disk", case_c25),
    ("c26", "Excel refresh after the sheet was removed", case_c26),
    ("c27", "rename a column used by a visual, Close & Apply", case_c27),
    ("c28", "duplicate a column, change type, remove one, Close & Apply", case_c28),
    ("c29", "Merge Queries, left outer, one key", case_c29),
    ("c30", "Append Queries with one extra column", case_c30),
    ("c31", "Excel Table object and a named range in the Navigator", case_c31),
    ("c32", "hidden sheet in the Navigator", case_c32),
    ("c33", "Excel datetime cells", case_c33),
    ("c34", "CSV in Windows-1252 with accents", case_c34),
    ("c35", "CSV with 1,000 rows against the Navigator preview", case_c35),
]


# ------------------------------------------------------------------ UI pass (real app process, StudioDriver)

UI_CASES = {
    "c01": ("csv", None), "c02": ("csv", None), "c03": ("csv", None), "c04": ("csv", None),
    "c05": ("excel", "Costs"), "c06": ("excel", "Sheet1"), "c07": ("excel", "Dates"), "c13": ("excel", "Sheet1"),
    "c14": ("excel", "Sheet1"), "c15": ("excel", "Sheet1"),
    "c33": ("excel", "Events"), "c34": ("csv", None),
}


def ui_pass(files: dict[str, Path], out: Path, palettes: list[str], report: Report, only: set[str] | None) -> None:
    import re

    from journeys import common
    from studio_drive import DriveError, StudioDriver

    for palette in palettes:
        for case_id, (kind, sheet) in UI_CASES.items():
            if only and case_id not in only:
                continue
            report.case, report.title = case_id, next(t for i, t, _f in CASES if i == case_id)
            folder = out / "ui" / palette
            folder.mkdir(parents=True, exist_ok=True)
            path = files[case_id]
            try:
                with StudioDriver(palette=palette, out=out / "_app" / f"{case_id}_{palette}") as d:
                    if kind == "csv":
                        common.open_csv(d, path)
                    else:
                        common.open_excel(d, path)
                        d.click(f"name=navigatorTree item={path.name} [1]/{sheet}")
                    for target in ("window=Navigator", "window=Import data", None):  # the Excel and the CSV window titles
                        try:
                            d.shot(folder / f"{case_id}_navigator.png", target=target)
                            break
                        except DriveError:
                            continue
                    d.click("name=navigatorTransformDataButton")
                    d.wait("visible", "name=powerQueryCloseApplyButton", timeout=60)
                    d.wait("idle")
                    pane = common.text_of(d, "name=powerQueryAppliedStepsPane")
                    steps = [] if "powerQueryStepsEmptyState" in pane else common.row_labels(pane)
                    preview = d.snapshot(scope="name=powerQueryDataPreview", all=True)["text"]
                    ui_columns = re.findall(r"Sort or filter (.+?)\. Filter by", preview)
                    d.shot(folder / f"{case_id}_transform.png", target="name=powerQueryEditorDialog")
                    d.click("name=powerQueryCloseApplyButton")
                    d.wait("idle", timeout=30)
                    d.shot(folder / f"{case_id}_loaded.png")
                    tree = common.text_of(d)
                    table_name = path.stem if kind == "csv" else sheet
                    names = common.fields_under(tree, table_name)
                    if not names:
                        d.click(f"name=fieldTable_{table_name}")
                        names = common.fields_under(common.text_of(d), table_name)
                    report.add(f"ui_{palette}_steps", "PASS" if steps and steps[0] == "Source" else "GAP",
                               f"Applied Steps: {steps}", "Source first, then the import steps")
                    report.add(f"ui_{palette}_columns", "PASS" if ui_columns and set(ui_columns) <= names else "GAP",
                               f"editor shows the headers {ui_columns} (only the columns in view); field list {sorted(names)}",
                               f"the columns the editor shows are columns of the loaded table ({DOCS})")
            except (DriveError, Exception) as exc:  # noqa: BLE001 - a sweep reports, it does not stop
                report.crash(f"ui_{palette}", exc)


# ------------------------------------------------------------------ output

def write_report(report: Report, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps({"counts": report.counts(), "rows": report.rows}, indent=2), encoding="utf-8")
    lines = [f"# transfer sweep", "", f"Counts: {report.counts()}", "",
             f"Power BI column is {DOCS} (the Power BI answer check on the VM is parked).", "",
             "| case | check | status | what the app shows | what Power BI does |", "|---|---|---|---|---|"]
    for row in report.rows:
        cells = [row["case"], row["check"], row["status"], row["app"], row["power_bi"]]
        lines.append("| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |")
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--only", default="")
    parser.add_argument("--no-ui", action="store_true")
    parser.add_argument("--palettes", default="dark,light")
    ns = parser.parse_args(argv)
    for forbidden in (ROOT, Path.home() / "Desktop", Path.home() / "Downloads"):
        for target in (ns.data.resolve(), ns.out.resolve()):
            if target == forbidden.resolve() or forbidden.resolve() in target.parents:
                print(f"refusing {target}: not inside the repo, Desktop or Downloads", file=sys.stderr)
                return 2
    only = {x.strip() for x in ns.only.split(",") if x.strip()} or None
    files = write_cases(ns.data)
    report = Report()
    harness = Harness()
    for case_id, title, fn in CASES:
        if only and case_id not in only:
            continue
        report.case, report.title = case_id, title
        started = time.monotonic()
        try:
            fn(harness, report, files)
        except Exception as exc:  # noqa: BLE001
            report.crash("case", exc)
        print(f"{case_id} {title}: {time.monotonic() - started:.1f}s", flush=True)
    if not ns.no_ui:
        ui_pass(files, ns.out, [p for p in ns.palettes.split(",") if p], report, only)
    write_report(report, ns.out)
    print(json.dumps(report.counts()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
