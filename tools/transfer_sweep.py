"""UX3.1 data-transfer sweep: 15 synthetic file cases through the real import path, one report row per case x check.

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

DEFAULT_DATA = Path("/Users/armaan/pbi_scratch/ux3_data")
DEFAULT_OUT = Path("/Users/armaan/pbi_scratch/ux3_shots/ux3_1_sweep")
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
    return files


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
            sheet: str | None = None, editor: Callable | None = None, delimiter: str | None = None) -> dict[str, Any]:
        """Navigator -> Load or Transform Data (real dialogs). Returns what the Navigator and the editor showed."""
        from unittest.mock import patch

        from PySide6.QtWidgets import QDialog

        from analytics_studio.import_preview_dialog import FileImportPreviewDialog
        from analytics_studio.local_table_dialogs import TransformDataDialog

        seen: dict[str, Any] = {"messages": self.messages}

        def wait(dialog) -> None:
            deadline = time.monotonic() + 20
            while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
                self.qt.processEvents()
                time.sleep(0.005)
            self.spin()

        def navigator(dialog) -> int:
            dialog.show()
            wait(dialog)
            if kind == "excel" and sheets:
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
            if delimiter is not None:
                dialog.delimiter_combo.setCurrentIndex(dialog.delimiter_combo.findData(delimiter))
                wait(dialog)
            cand = dialog._preview_candidate
            seen["nav_headers"] = list(cand.headers) if cand is not None else None
            seen["nav_rows"] = cand.row_count if cand is not None else None
            seen["nav_options"] = dict(cand.options) if cand is not None else None
            seen["nav_count_text"] = dialog.count_label.text()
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
]


# ------------------------------------------------------------------ UI pass (real app process, StudioDriver)

UI_CASES = {
    "c01": ("csv", None), "c02": ("csv", None), "c03": ("csv", None), "c04": ("csv", None),
    "c05": ("excel", "Costs"), "c06": ("excel", "Sheet1"), "c07": ("excel", "Dates"), "c13": ("excel", "Sheet1"),
    "c14": ("excel", "Sheet1"), "c15": ("excel", "Sheet1"),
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
    lines = [f"# UX3.1 transfer sweep", "", f"Counts: {report.counts()}", "",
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
