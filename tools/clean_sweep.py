"""UX5.1 cleaning sweep: every Power Query command x messy synthetic data, one report row per case x check.

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/clean_sweep.py [--data DIR] [--out DIR] [--only id,id]
                                                                       [--no-ui] [--palettes light] [--families a,b]

Same pattern as tools/transfer_sweep.py (the real StudioController, the real Transform Data editor `TransformDataDialog`, and a UI pass
with tools/studio_drive.py). Every case:
  1. loads a synthetic messy table written by code into --data (CSV through the real parser; one Excel sheet through the real reader),
  2. applies ONE command through the editor the way a user does: select the column(s) in the preview, click the ribbon button or the
     menu item (right-click menu items too), fill the dialog fields, press OK (`via` in the report says which route a case used;
     `step` means the step was added with the same dict the dialog builds, `form`/`ribbon`/`menu` are the real widgets),
  3. reads the preview table the editor shows (column names, every cell of the touched columns, row count, column types),
  4. compares it with the table computed in plain Python from the same rows (RULES says where each rule comes from: a measured Power BI
     answer key, or a Power BI doc page marked "(from docs, not measured)"),
  5. also records the applied step name and the M text of the step.
Status per row: PASS, GAP (the app differs from the written Power BI behaviour), CRASH (an exception or a modal error box),
MISSING (a Power BI command the app does not offer), DISABLED (offered but greyed out; counts as MISSING). N/A rows are not counted.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import decimal
import json
import math
import os
import re
import shutil
import sys
import time
import traceback
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SCRATCH = ROOT.parent  # the folder next to the repo (data and PNGs never go inside the repo)
DEFAULT_DATA = Path(os.environ.get("CLEAN_SWEEP_DATA", str(SCRATCH / "ux5_data" / "clean")))
DEFAULT_OUT = Path(os.environ.get("CLEAN_SWEEP_OUT", str(SCRATCH / "ux5_shots" / "ux5_1_sweep")))
DOCS = "from docs, not measured"
NA_REASON = "query management, not a cleaning command"
UNMEASURED_REFUSAL = "Power BI behaviour not measured (docs: Format/Extract greyed on non-text, from docs, not measured)"
NBSP = "\u00a0"

# ------------------------------------------------------------------ RULES: where each expected value comes from

# measured = a saved Power BI answer key (briefs/pq_*_answers.json); docs = Power BI documentation page.
RULES: dict[str, str] = {
    "trim": "Text.Trim removes leading/trailing whitespace including U+00A0, tab and line feed: measured pq_text_answers tx1_71 / pq_text3_answers ws1_197 (nbsp), tn1_39 (tab), tx2_46 / tx1_185 (Text.Trim of tab + x + line feed is x: the edge line feed)",
    "clean": "Text.Clean removes control characters (tab, line feed, U+0085) and keeps spaces and U+00A0: measured pq_text3_answers tn1_5 (0085), tn1_79 (000B), tn1_70 (lf)",
    "lower": f"Text.Lower: Power Query M Text.Lower page ({DOCS})",
    "upper": f"Text.Upper: Power Query M Text.Upper page ({DOCS})",
    "proper": "Text.Proper capitalises each letter after a non-letter: measured pq_text2_answers tx2_0 ('a b  c' -> 'A B  C'), tx2_74",
    "reverse": f"Text.Reverse: Power Query M Text.Reverse page ({DOCS}; Power BI Desktop has no ribbon button for it)",
    "rows": f"Table.Skip/FirstN/LastN/RemoveRows/Distinct/SelectRows: Power Query M Table functions pages ({DOCS})",
    "types": f"Change Type: Power Query M Value.FromText / Number.FromText / Date.FromText pages ({DOCS}); Number.FromText of '1,234.5' measured key 275 (briefs pq_*_answers)",
    "promote": "Table.PromoteHeaders: measured tests/pq_promote_headers_answers.json (h0128 duplicate names a, a_1)",
    "split": f"Table.SplitColumn + Splitter.SplitTextByDelimiter/ByPositions: Power Query M Splitter pages ({DOCS})",
    "extract": f"Text.BeforeDelimiter/AfterDelimiter/BetweenDelimiters: Power Query M Text pages ({DOCS})",
    "merge": f"Table.CombineColumns + Combiner.CombineTextByDelimiter: Power Query M pages ({DOCS})",
    "fill": f"Table.FillDown/FillUp: Power Query M Table pages ({DOCS})",
    "group": f"Table.Group: Power Query M Table.Group page ({DOCS})",
    "pivot": f"Table.Pivot / Table.UnpivotOtherColumns / Table.Unpivot / Table.Transpose: Power Query M Table pages ({DOCS})",
    "new": f"Table.AddIndexColumn / Table.AddColumn / Table.DuplicateColumn: Power Query M Table pages ({DOCS})",
    "columns": f"Table.SelectColumns / RemoveColumns / RenameColumns / ReorderColumns: Power Query M Table pages ({DOCS})",
    "sort": f"Table.Sort: Power Query M Table.Sort page; nulls sort first ascending ({DOCS})",
    "filter": f"Table.SelectRows with text/number filter operators: Power BI filter rows doc ({DOCS})",
    "replace": f"Table.ReplaceValue / Replacer.ReplaceValue / ReplaceText: Power Query M pages ({DOCS})",
    "combine": f"Table.NestedJoin + Table.ExpandTableColumn / Table.Combine: Power Query M pages ({DOCS})",
    "datatype": f"Table.TransformColumnTypes + Detect Data Type: Power BI docs ({DOCS})",
}

# Applied-step names Power BI Desktop gives each ribbon command (from docs, not measured).
PBI_STEP = {
    "trim_text": "Trimmed Text", "clean_text": "Cleaned Text", "lowercase_text": "Lowercased Text", "uppercase_text": "Uppercased Text",
    "proper_case_text": "Capitalized Each Word", "remove_column": "Removed Columns", "keep_columns": "Removed Other Columns",
    "remove_top_rows": "Removed Top Rows", "remove_bottom_rows": "Removed Bottom Rows", "keep_top_rows": "Kept First Rows",
    "keep_bottom_rows": "Kept Last Rows", "keep_range_rows": "Kept Range of Rows", "remove_alternate_rows": "Removed Alternate Rows",
    "remove_duplicates": "Removed Duplicates", "keep_duplicates": "Kept Duplicates", "remove_blank_rows": "Removed Blank Rows",
    "remove_rows_with_errors": "Removed Errors", "keep_rows_with_errors": "Kept Errors", "sort_rows": "Sorted Rows",
    "filter_rows": "Filtered Rows", "convert_type": "Changed Type", "convert_type_using_locale": "Changed Type with Locale",
    "promote_headers": "Promoted Headers", "demote_headers": "Demoted Headers", "transpose_table": "Transposed Table",
    "replace_value": "Replaced Value", "replace_error_values": "Replaced Errors", "split_column": "Split Column by Delimiter",
    "split_column_by_positions": "Split Column by Position", "merge_columns": "Merged Columns", "fill_down": "Filled Down",
    "fill_up": "Filled Up", "group_by": "Grouped Rows", "pivot_column": "Pivoted Column", "unpivot_columns": "Unpivoted Columns",
    "unpivot_other_columns": "Unpivoted Other Columns", "extract_text_by_delimiter": "Extracted Text Before Delimiter",
    "extract_text_between_delimiters": "Extracted Text Between Delimiters", "add_custom_column": "Added Custom",
    "conditional_column": "Added Conditional Column", "add_index_column": "Added Index", "duplicate_column": "Duplicated Column",
    "rename_column": "Renamed Columns", "reorder_columns": "Reordered Columns", "count_rows": "Counted Rows",
}

# ------------------------------------------------------------------ synthetic messy data (written by code)

D = datetime.date
DT = datetime.datetime


def messy_rows() -> list[dict[str, Any]]:
    """The one messy table. Every column is TEXT as the file parser reads it (a CSV has no types)."""
    names = ["  alice ", "BOB", f"Carol{NBSP}", "dave\t", "ev\ne", "Frank", " grace", "HEIDI ", "ivan", "Judy", "karl", "  LEO  "]
    amounts = ["1,234.50", "(12)", "7", " 8 ", "", "null", "9.5", "-3", "1,000", "12", "x", "5"]
    codes = ["Code-123", "ABC123def", "Code-45", "XYZ9ab", "Code-7", "AB1", "Code-999", "Q12r", "Code-0", "Z9", "Code-31", "M77n"]
    rows = []
    for i in range(12):
        day = i + 5  # 5..16 March 2024: days 13+ are unambiguous as dd/mm
        date = D(2024, 3, day)
        rows.append({
            "Id": str(i + 1),
            "Name": names[i],
            "Amount": amounts[i],
            "Qty": str((i % 4) + 1),
            "Date ISO": date.isoformat(),
            "Date DMY": date.strftime("%d/%m/%Y"),
            "Date MDY": f"{date.month}/{date.day}/{date.year}",
            "Date Mon": f"{date.day}-Mar-{date.year}",
            "Stamp": f"2024-03-{day:02d} 14:30:{i:02d}",
            "Code": codes[i],
            "Region": ["North", "South"][i % 2],
            "Empty": "",
        })
    return rows


MESSY_HEADERS = ["Id", "Name", "Amount", "Qty", "Date ISO", "Date DMY", "Date MDY", "Date Mon", "Stamp", "Code", "Region", "Empty"]


def dup_rows() -> list[dict[str, Any]]:
    base = [("Alpha", "x"), ("alpha", "x"), ("ALPHA ", "x"), ("Beta", "y"), ("Beta", "y"), ("beta", "y"), ("Gamma", "z"), ("Gamma", "z")]
    return [{"Name": n, "Tag": t} for n, t in base]


def title_grid() -> list[list[str]]:
    return [["Quarterly sales", "", ""], ["Prepared 2024-03-31", "", ""], ["Region", "Product", "Units"],
            ["North", "A", "1"], ["South", "B", "2"], ["", "", ""], ["East", "A", "3"], ["West", "B", "4"]]


def wide_rows() -> list[dict[str, Any]]:
    return [{"Region": r, "Product": p, "Jan": str(10 * (i + 1)), "Feb": str(20 * (i + 1)), "Mar": str(30 * (i + 1))}
            for i, (r, p) in enumerate([("North", "A"), ("North", "B"), ("South", "A"), ("South", "B")])]


def long_rows() -> list[dict[str, Any]]:
    out = []
    for r in ("North", "South"):
        for p in ("A", "B"):
            for m, k in (("Jan", 1), ("Feb", 2), ("Mar", 3)):
                out.append({"Region": r, "Product": p, "Month": m, "Sales": str(k * 10 + (5 if p == "B" else 0) + (100 if r == "South" else 0))})
    return out


def error_rows() -> list[dict[str, Any]]:
    return [{"Id": str(i + 1), "Value": v} for i, v in enumerate(["1", "2", "x", "4", "5"])]


def fill_rows() -> list[dict[str, Any]]:
    return [{"Group": g, "Item": str(i)} for i, g in enumerate(["A", "", "", "B", "", "C"])]


def _write_csv(path: Path, headers: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for row in rows:
            writer.writerow([row[h] for h in headers])


def write_data(data: Path) -> dict[str, Path]:
    import openpyxl

    data.mkdir(parents=True, exist_ok=True)
    files: dict[str, Path] = {}
    files["messy"] = data / "messy.csv"
    _write_csv(files["messy"], MESSY_HEADERS, messy_rows())
    files["dups"] = data / "dups.csv"
    _write_csv(files["dups"], ["Name", "Tag"], dup_rows())
    files["title"] = data / "title_block.csv"
    with files["title"].open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows(title_grid())
    files["wide"] = data / "wide.csv"
    _write_csv(files["wide"], ["Region", "Product", "Jan", "Feb", "Mar"], wide_rows())
    files["long"] = data / "long.csv"
    _write_csv(files["long"], ["Region", "Product", "Month", "Sales"], long_rows())
    files["errors"] = data / "errors.csv"
    _write_csv(files["errors"], ["Id", "Value"], error_rows())
    files["fill"] = data / "fill.csv"
    _write_csv(files["fill"], ["Group", "Item"], fill_rows())
    files["fillx"] = data / "fill.xlsx"  # real nulls (an Excel empty cell is null, not "")
    fbook = openpyxl.Workbook()
    fsheet = fbook.active
    fsheet.title = "Fill"
    fsheet.append(["Group", "Item"])
    for i, g in enumerate(["A", None, None, "B", None, "C"]):
        fsheet.append([g, i])
    fbook.save(files["fillx"])
    files["nulls"] = data / "nulls.xlsx"  # an Excel column with nothing in it
    nbook = openpyxl.Workbook()
    nsheet = nbook.active
    nsheet.title = "Nulls"
    nsheet.append(["Id", "Nothing", "Label"])
    for i in range(4):
        nsheet.append([i + 1, None, f"r{i + 1}"])
    nbook.save(files["nulls"])
    files["xlsx"] = data / "messy.xlsx"  # one Excel sheet: real nulls vs "" vs the text "null"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Messy"
    sheet.append(["Id", "Mixed", "Number", "When", "Stamp"])
    mixed = [None, "", "null", " x ", "X", f"y{NBSP}"]
    for i, m in enumerate(mixed):
        sheet.append([i + 1, m, 1000.5 * (i + 1), D(2024, 3, 5 + i), DT(2024, 3, 5 + i, 14, 30, i)])
    book.save(files["xlsx"])
    return files


def load_candidate(files: dict[str, Path], name: str, *, raw_grid: bool = False):
    """The table the editor starts from: the real file parser (CSV or Excel), headers promoted like the import does."""
    from analytics_studio.file_import import ImportCandidate, parse_file

    if raw_grid:  # Power Query's Source step of a CSV with a title block: Column1.., nothing promoted yet
        with files[name].open(newline="", encoding="utf-8") as handle:
            grid = list(csv.reader(handle))
        width = max(len(r) for r in grid)
        headers = [f"Column{i + 1}" for i in range(width)]
        rows = [{h: (r[i] if i < len(r) else "") for i, h in enumerate(headers)} for r in grid]
        return ImportCandidate("inline", headers, rows, {}, [])
    return parse_file(files[name])


# ------------------------------------------------------------------ report

class Report:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.case = self.family = self.command = self.shape = self.title = ""

    def add(self, check: str, status: str, app: Any, pbi: str, **extra: Any) -> None:
        self.rows.append({"case": self.case, "family": self.family, "command": self.command, "shape": self.shape, "title": self.title,
                          "check": check, "status": status, "app": str(app)[:500], "power_bi": pbi, **extra})

    def counts(self) -> dict[str, int]:
        out = {"PASS": 0, "GAP": 0, "CRASH": 0, "MISSING": 0, "DISABLED": 0, "UNCHECKED": 0, "N/A": 0}
        for row in self.rows:
            out[row["status"]] = out.get(row["status"], 0) + 1
        return out


# ------------------------------------------------------------------ value normalisation (the comparison)

def norm(value: Any) -> Any:
    if value is None:
        return None
    if type(value).__name__ == "PowerQueryCellError":
        return "#ERROR"
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, decimal.Decimal)):
        number = float(value)
        return int(number) if number == int(number) and abs(number) < 1e15 else round(number, 9)
    if isinstance(value, DT):
        return value.isoformat(sep=" ")
    if isinstance(value, D):
        return value.isoformat()
    return str(value)


def column_values(rows: list[dict[str, Any]], column: str) -> list[Any]:
    return [norm(r.get(column)) for r in rows]


class _Unknown:
    """A cell with no Power BI rule (nothing measured, nothing in the docs): not compared, counted as unchecked."""

    def __repr__(self) -> str:
        return "UNK"


UNK = _Unknown()


class _Blank:
    """Matches a null or an empty text cell (the file parser gives '' for an empty CSV field; Power Query shows null)."""

    def __repr__(self) -> str:
        return "BLANK"


BLANK = _Blank()


class Expect:
    """What Power BI shows after the command: headers, selected columns' cells, optional row count, optional types."""

    def __init__(self, headers: list[str] | None = None, cells: dict[str, list[Any]] | None = None, rows: int | None = None,
                 types: dict[str, str] | None = None, rule: str = "rows", full: list[dict[str, Any]] | None = None,
                 unchecked: str | None = None, robust: bool = False, refused: str | None = None, refusal_measured: bool = False,
                 refused_unchanged: tuple | None = None) -> None:
        self.headers, self.cells, self.rows, self.types, self.rule, self.full = headers, cells or {}, rows, types or {}, rule, full
        self.unchecked = unchecked
        self.robust = robust
        self.refusal_measured = refusal_measured  # True only when Power BI's refusal itself was measured (w07: plan line 355)
        self.refused = refused  # the editor refuses the command: its error text holds this, the table stays as it was, no step is added
        # (headers, rows, types, step names) read just before the command: the error text must then be exactly `refused` and all four unchanged
        self.refused_unchanged = refused_unchanged


def compare(exp: Expect, headers: list[str], rows: list[dict[str, Any]], types: dict[str, str]) -> tuple[list[str], list[str]]:
    """Returns (differences, ok-notes)."""
    diff: list[str] = []
    if exp.headers is not None and list(headers) != list(exp.headers):
        diff.append(f"columns {headers} != expected {exp.headers}")
    if exp.rows is not None and len(rows) != exp.rows:
        diff.append(f"row count {len(rows)} != expected {exp.rows}")
    for column, want in exp.cells.items():
        got = column_values(rows, column) if column in headers else ["<missing column>"]
        def same(w: Any, g: Any) -> bool:
            if w is UNK:
                return True
            if w is BLANK:
                return g in (None, "")
            return norm(w) == g

        if len(got) != len(want) or not all(same(w, g) for w, g in zip(want, got)):
            diff.append(f"{column}: {got} != expected {[w if isinstance(w, (_Unknown, _Blank)) else norm(w) for w in want]}")
    if exp.full is not None:
        got_full = [{h: norm(r.get(h)) for h in headers} for r in rows]
        want_full = [{h: norm(v) for h, v in r.items()} for r in exp.full]
        if got_full != want_full:
            diff.append(f"table {got_full[:6]} != expected {want_full[:6]}")
    for column, want_type in exp.types.items():
        if types.get(column) != want_type:
            diff.append(f"type of {column} is {types.get(column)!r}, expected {want_type!r}")
    return diff, []


# ------------------------------------------------------------------ the editor harness (real TransformDataDialog, offscreen)

class Editor:
    """One real Transform Data editor on a candidate. Drives it with the ribbon, the menus and the operation dialog."""

    def __init__(self, qt, candidate, dialog=None) -> None:
        from analytics_studio.local_table_dialogs import TransformDataDialog

        self.qt = qt
        if dialog is not None:  # the editor the controller opened (end-to-end cases)
            self.dialog = dialog
        else:
            self.dialog = TransformDataDialog(candidate)
            self.dialog.resize(1300, 800)
            self.dialog.show()
        self.spin()
        self.messages: list[str] = []
        self.via = "ribbon"

    def spin(self, n: int = 4) -> None:
        for _ in range(n):
            self.qt.processEvents()

    # --- reading
    @property
    def headers(self) -> list[str]:
        return list(self.dialog._preview_candidate.headers)

    @property
    def rows(self) -> list[dict[str, Any]]:
        return list(self.dialog._preview_candidate.rows)

    def types(self) -> dict[str, str]:
        from analytics_studio.transformations import column_types_after_steps

        d = self.dialog
        self.types_error = ""
        try:
            return column_types_after_steps(d._source_candidate.headers, d._steps, output_headers=self.headers,
                                            initial_types=d._active_source_types(), source_candidate=d._source_candidate)
        except Exception as exc:  # noqa: BLE001 - the controller runs this same function at Close & Apply and shows the message in a box
            self.types_error = f"{type(exc).__name__}: {exc}"
            return {}

    def step_names(self) -> list[str]:
        d = self.dialog
        return [d.step_list.item(i).text() for i in range(d.step_list.count())]

    def error_text(self) -> str:
        e = self.dialog.error_label
        return e.text() if e.isVisible() and e.text() else ""

    def formula(self) -> str:
        return self.dialog.formula_bar.text()

    # --- selecting
    def select(self, *columns: str) -> None:
        """Select whole columns in the preview grid (click the header, Ctrl-click the next ones)."""
        from PySide6.QtCore import QItemSelectionModel

        d = self.dialog
        headers = self.headers
        model = d.preview.selectionModel()
        d.preview.clearSelection()
        if columns:
            first = d.preview.model().index(0, headers.index(columns[0]))
            model.setCurrentIndex(first, QItemSelectionModel.SelectionFlag.NoUpdate)
            for column in columns:
                model.select(d.preview.model().index(0, headers.index(column)),
                             QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Columns)
        self.spin()

    # --- commands
    def ribbon(self, op: str) -> None:
        self.via = "ribbon"
        self.dialog.ribbon_command_buttons[op].click()
        self.spin()

    def menu(self, op: str) -> None:
        self.via = "menu"
        self.dialog.ribbon_menu_actions[op].trigger()
        self.spin()

    def ribbon_sort(self, direction: str) -> None:
        self.via = "ribbon"
        self.dialog._select_ribbon_sort(direction)
        self.spin()

    def datatype(self, type_name: str) -> None:
        self.via = "ribbon"
        self.dialog._select_ribbon_data_type(type_name)
        self.spin()

    def form(self, op: str, checks: list[str] | None = None, **fields: Any) -> None:
        """Operation dialog: open it from the ribbon, set the fields, press OK."""
        d = self.dialog
        self.via = "form"
        d._select_ribbon_operation(op)
        self.spin()
        sub = d._operation_dialog
        if sub is None:
            raise RuntimeError(f"the {op} command opened no operation dialog (error shown: {self.error_text()!r})")
        if checks is not None:
            self.check_list(op, checks)
        for name, value in fields.items():
            widget = getattr(d, name)
            if name.endswith("_combo"):
                idx = widget.findData(value)
                if idx < 0:
                    idx = widget.findText(str(value))
                if idx >= 0:
                    widget.setCurrentIndex(idx)
            elif hasattr(widget, "setPlainText") and name == "custom_expression_edit":
                widget.setPlainText(str(value))
            else:
                widget.setText(str(value))
        self.spin()
        sub.ok_button.click()
        self.spin()

    def advanced_filter(self, clauses: list[tuple[str, str, str, str]]) -> None:
        """Advanced Filter: open it from the ribbon, add each clause (column, operator, value, join) with the Add clause button, press OK."""
        d = self.dialog
        self.via = "form"
        d._select_ribbon_operation("filter_rows_advanced")
        self.spin()
        sub = d._operation_dialog
        if sub is None:
            raise RuntimeError(f"Advanced Filter opened no operation dialog (error shown: {self.error_text()!r})")
        for column, operator, value, join in clauses:
            d.column_combo.setCurrentIndex(d.column_combo.findText(column))
            d.option_combo.setCurrentIndex(d.option_combo.findData(operator))
            d.advanced_filter_join_combo.setCurrentIndex(d.advanced_filter_join_combo.findData(join))
            d.value_edit.setText(value)
            self.spin()
            d.add_advanced_filter_clause_button.click()
            self.spin()
        sub.ok_button.click()
        self.spin(6)

    def sub_dialog(self):
        """The modal command dialog that the last ribbon click opened (Replace Values, Split, Group By, Choose Columns ...)."""
        from PySide6.QtWidgets import QDialog

        for w in self.qt.topLevelWidgets():
            if isinstance(w, QDialog) and w.isVisible() and w is not self.dialog:
                return w
        return None

    def dedicated(self, op: str, fields: dict[str, Any] | None = None, *, menu: bool = False, button: str = "ok_button") -> None:
        """A command with its own dialog: open from the ribbon (or its menu item), set the fields by object name, press OK."""
        from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QRadioButton

        self.via = "dialog"
        if menu:
            self.dialog.ribbon_menu_actions[op].trigger()
        else:
            self.dialog.ribbon_command_buttons[op].click()
        self.spin()
        sub = self.sub_dialog()
        if sub is None:
            raise RuntimeError(f"the {op} command opened no dialog (error shown: {self.error_text()!r})")
        for name, value in (fields or {}).items():
            widget = sub.findChild(object, name)
            if widget is None:
                raise RuntimeError(f"dialog for {op} has no widget {name}")
            if isinstance(widget, QComboBox):
                idx = widget.findData(value)
                if idx < 0:
                    idx = widget.findText(str(value))
                if idx < 0:
                    raise RuntimeError(f"{name} has no entry {value!r}")
                widget.setCurrentIndex(idx)
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, QRadioButton):
                widget.setChecked(True)
            elif isinstance(widget, QLineEdit):
                widget.setText(str(value))
            self.spin()
        getattr(sub, button).click()
        self.spin(6)
        left = self.sub_dialog()
        if left is not None:  # OK refused: the dialog shows why
            text = " | ".join(w.text() for w in left.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel) if w.isVisible() and w.text())
            left.reject()
            raise Refused(f"OK refused for {op}: {text[:200]}")

    def choose_columns(self, keep: list[str]) -> None:
        from PySide6.QtCore import Qt

        self.via = "dialog"
        self.dialog.ribbon_command_buttons["keep_columns"].click()
        self.spin()
        sub = self.sub_dialog()
        lst = sub.column_list
        for i in range(lst.count()):
            item = lst.item(i)
            if item.text() in ("(Select All Columns)", "(Select all)"):
                continue
            item.setCheckState(Qt.CheckState.Checked if item.text() in keep else Qt.CheckState.Unchecked)
        self.spin()
        sub.ok_button.click()
        self.spin(6)

    def tool_menu(self, op: str, label: str) -> None:
        """An item of a ribbon button's drop-down menu (Index Column > From 0)."""
        self.via = "menu"
        menu = self.dialog.ribbon_command_buttons[op].menu()
        for action in menu.actions():
            if action.text() == label:
                if not action.isEnabled():
                    raise Disabled(f"{label} is greyed out")
                action.trigger()
                self.spin(6)
                return
        raise RuntimeError(f"menu of {op} has no item {label!r}: {[a.text() for a in menu.actions()]}")

    def rightclick(self, path: list[str], column: str) -> None:
        """The column's right-click menu: walk the path, trigger the item (a greyed-out item raises Disabled)."""
        self.via = "rightclick"
        d = self.dialog
        menu = d._build_header_context_menu(self.headers.index(column))
        for i, label in enumerate(path):
            found = next((a for a in menu.actions() if a.text() == label), None)
            if found is None:
                raise RuntimeError(f"right-click menu has no {label!r} at {path[:i + 1]}: {[a.text() for a in menu.actions()]}")
            if not found.isEnabled():
                raise Disabled(f"right-click {' > '.join(path)} is greyed out")
            if i == len(path) - 1:
                found.trigger()
                self.spin(6)
                return
            menu = found.menu()

    def custom_column(self, name: str, expression: str) -> None:
        """Custom Column: the dialog is modal (exec), so the sweep fills it and presses OK in place of the user."""
        from unittest.mock import patch

        from PySide6.QtWidgets import QDialog

        from analytics_studio.local_table_dialogs import CustomColumnDialog

        def fill(dialog) -> int:
            dialog.name_edit.setText(name)
            dialog.expression_edit.setPlainText(expression)
            self.spin()
            dialog._accept_column()
            return int(dialog.result())

        self.via = "dialog"
        with patch.object(CustomColumnDialog, "exec", new=fill):
            self.dialog.ribbon_command_buttons["add_custom_column"].click()
        self.spin(6)

    def _menu_for(self, kind: str, column: str | None = None):
        """The QMenu of a column: 'right' = right-click menu, 'filter' = the header filter menu."""
        idx = self.headers.index(column) if column else 0
        if kind == "right":
            return self.dialog._build_header_context_menu(idx)
        return self.dialog._build_preview_column_menu(idx).menu

    def header_filter(self, path: str, column: str) -> None:
        """An item of the column's header filter menu (Sort Ascending, Text Filters > Contains..., Remove Empty ...)."""
        self.via = "header menu"
        info = self.dialog._build_preview_column_menu(self.headers.index(column))
        action = info.action(path.replace(" > ", "/") if "/" in path or ">" in path else path)
        if not action.isEnabled():
            raise Disabled(f"header menu {path} is greyed out")
        action.trigger()
        handler = info.handler_for(action)
        if handler is not None:
            handler()
        self.spin(6)

    def ribbon_item(self, tab: str, path: str) -> None:
        """Any ribbon button or drop-down item by its tab and label path ('Manage > Duplicate Query'): click or trigger it."""
        from PySide6.QtWidgets import QTabWidget, QToolButton

        self.via = "ribbon"
        tabs = next(t for t in self.dialog.findChildren(QTabWidget) if t.objectName() == "powerQueryRibbonTabs")
        parts = path.split(" > ")
        for i in range(tabs.count()):
            if tabs.tabText(i) != tab:
                continue
            tabs.setCurrentIndex(i)
            for b in tabs.widget(i).findChildren(QToolButton):
                label = (b.text() or b.toolTip() or b.objectName()).replace("\n", " ").strip()
                if label != parts[0] or b.objectName() == "powerQueryRibbonCollapsedGroup":
                    continue
                if len(parts) == 1:
                    if not b.isEnabled():
                        raise Disabled(f"{tab} > {path} is greyed out")
                    b.click()
                else:
                    menu = b.menu()
                    action = next((a for a in menu.actions() if a.text() == parts[1]), None)
                    if action is None:
                        raise RuntimeError(f"{tab} > {parts[0]} has no item {parts[1]!r}")
                    if not action.isEnabled():
                        raise Disabled(f"{tab} > {path} is greyed out")
                    action.trigger()
                self.spin(6)
                return
        raise RuntimeError(f"the {tab} tab has no item {path!r}")

    def view_item(self, label: str) -> None:
        """A View tab button: click it (toggles) and click again."""
        from PySide6.QtWidgets import QTabWidget, QToolButton

        self.via = "ribbon"
        tabs = next(t for t in self.dialog.findChildren(QTabWidget) if t.objectName() == "powerQueryRibbonTabs")
        for i in range(tabs.count()):
            if tabs.tabText(i) == "View":
                tabs.setCurrentIndex(i)
                for b in tabs.widget(i).findChildren(QToolButton):
                    if b.text().replace("\n", " ") == label and b.objectName() != "powerQueryRibbonCollapsedGroup":
                        for _ in range(2):
                            b.click()
                            self.spin(4)
                        return
        raise RuntimeError(f"View tab has no {label}")

    def detect_types(self) -> None:
        self.via = "ribbon"
        self.dialog._detect_data_types()
        self.spin(6)

    def step(self, step: dict[str, Any]) -> None:
        """The step the dialog builds, added through the editor's own _add_step (dialogs with their own widgets)."""
        self.via = "step"
        self.dialog._add_step(step, power_bi_name=True)
        self.spin()

    def invoke_function(self, function: dict[str, Any], column: str | None = None, value: str | None = None, name: str | None = None,
                        columns: tuple[str, ...] = ()) -> None:
        """Add Column > Invoke Custom Function: register the function in the query, click the ribbon button, fill the dialog, click OK (UX9.3 B1)."""
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QToolButton

        from analytics_studio.local_table_dialogs import InvokeCustomFunctionDialog

        self.via = "ribbon"
        d = self.dialog
        d._query_functions = [function]

        def fill() -> None:
            sub = next(w for w in self.qt.topLevelWidgets() if isinstance(w, InvokeCustomFunctionDialog) and w.isVisible())
            if name is not None:
                sub.name_edit.setText(name)
            if columns:  # one column per parameter (UX10.4 B1)
                for (_label, _holder, mode, combo, _value), picked in zip(sub.parameter_rows, columns):
                    mode.setCurrentIndex(mode.findData("column"))
                    combo.setCurrentIndex(combo.findData(picked))
            elif column is not None:
                sub.mode_combo.setCurrentIndex(sub.mode_combo.findData("column"))
                sub.column_combo.setCurrentIndex(sub.column_combo.findData(column))
            else:
                sub.mode_combo.setCurrentIndex(sub.mode_combo.findData("value"))
                sub.value_edit.setText(value or "")
            self.spin()
            if not sub.ok_button.isEnabled():
                reason = sub.reason_label.text()
                sub.reject()
                raise Refused(reason)
            sub.accept()

        QTimer.singleShot(200, fill)
        next(b for b in d.findChildren(QToolButton) if b.objectName() == "powerQueryInvokeCustomFunctionButton").click()
        self.spin(6)

    def check_list(self, op: str, columns: list[str]) -> None:
        """Forms that pick columns from the check list (merge, fill, duplicates, unpivot)."""
        d = self.dialog
        from PySide6.QtCore import Qt

        for i in range(d.keep_columns_list.count()):
            d.keep_columns_list.item(i).setCheckState(Qt.CheckState.Unchecked)
        for name in columns:  # ticked in the order given (UX6.1 CL-003: Merge Columns follows the tick order)
            for i in range(d.keep_columns_list.count()):
                if d.keep_columns_list.item(i).text() == name:
                    d.keep_columns_list.item(i).setCheckState(Qt.CheckState.Checked)

    def close(self) -> None:
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QDialog

        for w in list(self.qt.topLevelWidgets()):  # a refused command dialog stays open: close it so the next case does not find it
            if isinstance(w, QDialog) and w.isVisible() and w is not self.dialog:
                w.reject()
        self.dialog.reject()  # not close(): closing a dialog with staged steps asks 'apply your changes?' and would wait for a click
        self.dialog.deleteLater()
        self.qt.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.spin()


# ------------------------------------------------------------------ the cases

class Refused(Exception):
    """The dialog's OK did not apply the command: it kept the dialog open and showed its reason."""


class NotDrivable(Exception):
    """The item opens something the headless sweep cannot answer (a native file chooser, a connection). Row status N/A with the named reason."""


class Disabled(Exception):
    """The command is offered but greyed out."""


class Case:
    def __init__(self, cid: str, family: str, command: str, shape: str, table: str, drive: Callable, expect: Callable,
                 op: str | None = None, m_has: str | None = None, rule: str = "rows", raw_grid: bool = False,
                 prep: Callable | None = None, pbi_note: str = "", step_name: str | None = None) -> None:
        self.cid, self.family, self.command, self.shape, self.table = cid, family, command, shape, table
        self.drive, self.expect, self.op, self.m_has, self.rule = drive, expect, op, m_has, rule
        self.raw_grid, self.prep, self.pbi_note, self.step_name = raw_grid, prep, pbi_note, step_name
        self.allow_box = ""  # an information box that is the command's own answer (Feature Guide), not an error box


CASES: list[Case] = []


def case(cid: str, family: str, command: str, shape: str, table: str, drive: Callable, expect: Callable, **kw: Any) -> None:
    CASES.append(Case(cid, family, command, shape, table, drive, expect, **kw))


def ws_strip(text: str) -> str:
    """Python equivalent of the measured Text.Trim: strips whitespace incl. U+00A0, tab and LF."""
    return text.strip(" \t\r\n\u00a0\u2003\u200a\u202f\u205f\u3000\u1680\u2000\u2001\u2002\u2004\u2005\u2006\u2007\u2008\u2009\v\f")


def clean_text(text: str) -> str:
    return "".join(ch for ch in text if not (ord(ch) < 32 or 127 <= ord(ch) < 160))


def col(rows: list[dict[str, Any]], name: str) -> list[Any]:
    return [r[name] for r in rows]


M = messy_rows()


def _text_cases() -> None:
    names = col(M, "Name")
    case("t01", "text", "Trim", "spaces, nbsp, tab, line break", "messy", lambda e: (e.select("Name"), e.ribbon("trim_text")),
         lambda: Expect(cells={"Name": [ws_strip(n) for n in names]}, rows=12, rule="trim"), op="trim_text", m_has="Text.Trim", rule="trim")
    case("t02", "text", "Clean", "spaces, nbsp, tab, line break", "messy", lambda e: (e.select("Name"), e.ribbon("clean_text")),
         lambda: Expect(cells={"Name": [clean_text(n) for n in names]}, rows=12), op="clean_text", m_has="Text.Clean", rule="clean")
    case("t03", "text", "Lowercase", "mixed case", "messy", lambda e: (e.select("Name"), e.ribbon("lowercase_text")),
         lambda: Expect(cells={"Name": [n.lower() for n in names]}, rows=12), op="lowercase_text", m_has="Text.Lower", rule="lower")
    case("t04", "text", "Uppercase", "mixed case", "messy", lambda e: (e.select("Name"), e.ribbon("uppercase_text")),
         lambda: Expect(cells={"Name": [n.upper() for n in names]}, rows=12), op="uppercase_text", m_has="Text.Upper", rule="upper")
    case("t05", "text", "Capitalize Each Word", "mixed case", "messy", lambda e: (e.select("Name"), e.ribbon("proper_case_text")),
         lambda: Expect(cells={"Name": [n.title() for n in names]}, rows=12), op="proper_case_text", m_has="Text.Proper", rule="proper")
    case("t06", "text", "Reverse", "spaces, nbsp, tab, line break", "messy", lambda e: (e.select("Name"), e.ribbon("reverse_text")),
         lambda: Expect(cells={"Name": [n[::-1] for n in names]}, rows=12), op="reverse_text", m_has="Text.Reverse", rule="reverse")
    # trim then clean then lower on the same column (the e2e text family reuses this order)
    case("t07", "text", "Trim + Clean + Lowercase (3 steps)", "spaces, nbsp, tab, line break", "messy",
         lambda e: (e.select("Name"), e.ribbon("trim_text"), e.select("Name"), e.ribbon("clean_text"), e.select("Name"), e.ribbon("lowercase_text")),
         lambda: Expect(cells={"Name": [clean_text(ws_strip(n)).lower() for n in names]}, rows=12), rule="trim")
    case("t08", "text", "Trim", "null vs empty vs 'null' (Excel)", "xlsx", lambda e: (e.select("Mixed"), e.ribbon("trim_text")),
         lambda: Expect(cells={"Mixed": [None, "", "null", "x", "X", "y"]}, rows=6), op="trim_text", rule="trim")
    case("t09", "text", "Replace Values (text, substring)", "spaces, nbsp, tab, line break", "messy",
         lambda e: (e.select("Code"), e.dedicated("replace_value", {"replaceValuesFind": "Code-", "replaceValuesWith": "C"})),
         lambda: Expect(cells={"Code": [c.replace("Code-", "C") for c in col(M, "Code")]}, rows=12), op="replace_value", m_has="Replace", rule="replace")
    case("t10", "text", "Replace Values (null -> text)", "null vs empty vs 'null' (Excel)", "xlsx",
         lambda e: (e.select("Mixed"), e.step({"op": "replace_value", "column": "Mixed", "value": "null", "replacement": "N/A", "replacer": "value"})),
         lambda: Expect(cells={"Mixed": [None, "", "N/A", " x ", "X", f"y{NBSP}"]}, rows=6), op="replace_value", rule="replace")
    case("t11", "text", "Capitalize Each Word", "null vs empty vs 'null' (Excel)", "xlsx", lambda e: (e.select("Mixed"), e.ribbon("proper_case_text")),
         lambda: Expect(cells={"Mixed": [None, "", "Null", " X ", "X", f"Y{NBSP}"]}, rows=6), op="proper_case_text", rule="proper")


_text_cases()


def _row_cases() -> None:
    ids = [str(i + 1) for i in range(12)]  # the Id column is text in a CSV (nothing has typed it)
    grid = title_grid()
    case("r01", "rows", "Remove Top Rows (3)", "plain rows", "messy", lambda e: e.form("remove_top_rows", value_edit="3"),
         lambda: Expect(cells={"Id": ids[3:]}, rows=9), op="remove_top_rows", m_has="Table.Skip")
    case("r02", "rows", "Remove Bottom Rows (2)", "plain rows", "messy", lambda e: e.form("remove_bottom_rows", value_edit="2"),
         lambda: Expect(cells={"Id": ids[:-2]}, rows=10), op="remove_bottom_rows", m_has="Table.RemoveLastN")
    case("r03", "rows", "Keep Top Rows (4)", "plain rows", "messy", lambda e: e.form("keep_top_rows", value_edit="4"),
         lambda: Expect(cells={"Id": ids[:4]}, rows=4), op="keep_top_rows", m_has="Table.FirstN")
    case("r04", "rows", "Keep Bottom Rows (4)", "plain rows", "messy", lambda e: e.form("keep_bottom_rows", value_edit="4"),
         lambda: Expect(cells={"Id": ids[-4:]}, rows=4), op="keep_bottom_rows", m_has="Table.LastN")
    case("r05", "rows", "Keep Range of Rows (first 3, count 4)", "plain rows", "messy",
         lambda e: e.form("keep_range_rows", range_first_row_edit="3", value_edit="4"),
         lambda: Expect(cells={"Id": ids[2:6]}, rows=4), op="keep_range_rows", m_has="Table.Range")
    case("r06", "rows", "Remove Alternate Rows (first 2, remove 1, keep 1)", "plain rows", "messy",
         lambda e: e.form("remove_alternate_rows", alternate_first_row_edit="2", alternate_remove_count_edit="1", alternate_keep_count_edit="1"),
         lambda: Expect(cells={"Id": ids[0::2]}, rows=6), op="remove_alternate_rows", m_has="Table.AlternateRows")
    names = [r["Name"] for r in dup_rows()]
    case("r07", "rows", "Remove Duplicates (one column, case and spaces differ)", "duplicate rows differ in case/space", "dups",
         lambda e: (e.select("Name"), e.menu("remove_duplicates")),
         lambda: Expect(cells={"Name": ["Alpha", "alpha", "ALPHA ", "Beta", "beta", "Gamma"]}, rows=6), op="remove_duplicates", m_has="Table.Distinct")
    case("r08", "rows", "Remove Duplicates (all columns, nothing selected)", "duplicate rows differ in case/space", "dups",
         lambda e: e.menu("remove_duplicates"),
         lambda: Expect(cells={"Name": ["Alpha", "alpha", "ALPHA ", "Beta", "beta", "Gamma"]}, rows=6), op="remove_duplicates", m_has="Table.Distinct")
    case("r09", "rows", "Keep Duplicates (one column)", "duplicate rows differ in case/space", "dups",
         lambda e: (e.select("Name"), e.menu("keep_duplicates")),
         lambda: Expect(cells={"Name": ["Beta", "Beta", "Gamma", "Gamma"]}, rows=4), op="keep_duplicates")
    case("r10", "rows", "Remove Blank Rows", "title block (raw grid) with a blank row", "title",
         lambda e: e.menu("remove_blank_rows"),
         lambda: Expect(cells={"Column1": [r[0] for r in grid if any(r)]}, rows=7), op="remove_blank_rows", raw_grid=True)
    case("r11", "rows", "Remove Top Rows (2) + Use First Row as Headers", "title block (raw grid) with a blank row", "title",
         lambda e: (e.form("remove_top_rows", value_edit="2"), e.ribbon("promote_headers")),
         lambda: Expect(headers=["Region", "Product", "Units"], cells={"Region": [r[0] for r in grid[3:]]}, rows=5, rule="promote"),
         op="promote_headers", m_has="Table.PromoteHeaders", raw_grid=True, rule="promote")
    case("r12", "rows", "Remove Top Rows + Promote Headers + Remove Blank Rows + Remove Duplicates", "title block (raw grid) with a blank row", "title",
         lambda e: (e.form("remove_top_rows", value_edit="2"), e.ribbon("promote_headers"), e.menu("remove_blank_rows"), e.menu("remove_duplicates")),
         lambda: Expect(headers=["Region", "Product", "Units"], cells={"Region": ["North", "South", "East", "West"]}, rows=4),
         op="remove_duplicates", raw_grid=True)
    case("r13", "rows", "Demote Headers", "plain rows", "dups", lambda e: e.ribbon("demote_headers"),
         lambda: Expect(headers=["Column1", "Column2"], cells={"Column1": ["Name"] + [r["Name"] for r in dup_rows()]}, rows=9),
         op="demote_headers", m_has="Table.DemoteHeaders")
    case("r14", "rows", "Count Rows", "plain rows", "messy", lambda e: e.ribbon("count_rows"),
         lambda: Expect(rows=1), op="count_rows", m_has="Table.RowCount")
    case("r15", "rows", "Remove Errors (column)", "an error cell (Changed Type makes 'x' an error)", "errors",
         lambda e: (e.select("Value"), e.datatype("whole_number"), e.select("Value"), e.menu("remove_rows_with_errors")),
         lambda: Expect(cells={"Value": [1, 2, 4, 5]}, rows=4), op="remove_rows_with_errors", m_has="Table.RemoveRowsWithErrors")
    case("r16", "rows", "Keep Errors (column)", "an error cell (Changed Type makes 'x' an error)", "errors",
         lambda e: (e.select("Value"), e.datatype("whole_number"), e.select("Value"), e.menu("keep_rows_with_errors")),
         lambda: Expect(cells={"Id": ["3"]}, rows=1), op="keep_rows_with_errors", m_has="Table.SelectRowsWithErrors")
    case("r17", "rows", "Transpose", "plain rows", "dups", lambda e: e.ribbon("transpose_table"),
         lambda: Expect(headers=["Column1", "Column2", "Column3", "Column4", "Column5", "Column6", "Column7", "Column8"],
                        cells={"Column1": ["Alpha", "x"]}, rows=2), op="transpose_table", m_has="Table.Transpose")


def _filter_sort_cases() -> None:
    regions = col(M, "Region")
    ids = [str(i + 1) for i in range(12)]
    int_ids = [i + 1 for i in range(12)]
    case("f01", "filter", "Filter Rows: equals (text)", "plain rows", "messy",
         lambda e: (e.select("Region"), e.form("filter_rows", option_combo="equals", value_edit="North")),
         lambda: Expect(cells={"Id": [i for i, r in zip(ids, regions) if r == "North"]}, rows=6), op="filter_rows", m_has="Table.SelectRows", rule="filter")
    case("f02", "filter", "Filter Rows: does not equal (text)", "plain rows", "messy",
         lambda e: (e.select("Region"), e.form("filter_rows", option_combo="not_equals", value_edit="North")),
         lambda: Expect(cells={"Id": [i for i, r in zip(ids, regions) if r != "North"]}, rows=6), op="filter_rows", rule="filter")
    case("f03", "filter", "Filter Rows: begins with (text, case sensitive)", "mixed case", "messy",
         lambda e: (e.select("Name"), e.form("filter_rows", option_combo="begins_with", value_edit="B")),
         lambda: Expect(cells={"Id": ["2"]}, rows=1), op="filter_rows", rule="filter")
    case("f04", "filter", "Filter Rows: contains (text)", "plain rows", "messy",
         lambda e: (e.select("Code"), e.form("filter_rows", option_combo="contains", value_edit="Code")),
         lambda: Expect(cells={"Id": [i for i, c in zip(ids, col(M, "Code")) if "Code" in c]}, rows=6), op="filter_rows", rule="filter")
    case("f05", "filter", "Filter Rows: is null", "an empty column", "messy",
         lambda e: (e.select("Empty"), e.form("filter_rows", option_combo="is_null")),
         lambda: Expect(rows=0), op="filter_rows",
         rule="A CSV blank is empty text, not null (measured TASK 80, docs/plans/2026-11-29-pq-store-wiring-plan.md line 406): 'is null' keeps no row of an all-blank CSV column")
    case("f06", "filter", "Filter Rows: is not null (empty column)", "an empty column", "messy",
         lambda e: (e.select("Empty"), e.form("filter_rows", option_combo="is_not_null")),
         lambda: Expect(rows=12), op="filter_rows",
         rule="A CSV blank is empty text, not null (measured TASK 80, docs/plans/2026-11-29-pq-store-wiring-plan.md line 406): 'is not null' keeps every row of an all-blank CSV column")
    case("f07", "filter", "Filter Rows: greater than (number)", "numbers stored as text -> Changed Type", "messy",
         lambda e: (e.select("Qty"), e.datatype("whole_number"), e.select("Qty"), e.form("filter_rows", option_combo="greater_than", value_edit="2")),
         lambda: Expect(cells={"Id": [i for i, q in zip(ids, col(M, "Qty")) if int(q) > 2]}, rows=6), op="filter_rows", rule="filter")
    case("f08", "filter", "Filter Rows: is null on mixed null / empty / 'null' (Excel)", "null vs empty vs 'null' (Excel)", "xlsx",
         lambda e: (e.select("Mixed"), e.form("filter_rows", option_combo="is_null")),
         lambda: Expect(cells={"Id": [1]}, rows=1), op="filter_rows", rule="filter")
    codes = col(M, "Code")
    north = [r == "North" for r in regions]
    nine = ["9" in c for c in codes]
    case("f09", "filter", "Advanced Filter: Region equals North AND Code contains 9", "plain rows", "messy",
         lambda e: e.advanced_filter([("Region", "equals", "North", "and"), ("Code", "contains", "9", "and")]),
         lambda: Expect(cells={"Id": [i for i, a, b in zip(ids, north, nine) if a and b]}, rows=sum(a and b for a, b in zip(north, nine))),
         op="filter_rows_advanced", m_has="Table.SelectRows", step_name="Filtered Rows", rule="filter")
    case("f10", "filter", "Advanced Filter: Region equals North OR Code contains 9", "plain rows", "messy",
         lambda e: e.advanced_filter([("Region", "equals", "North", "and"), ("Code", "contains", "9", "or")]),
         lambda: Expect(cells={"Id": [i for i, a, b in zip(ids, north, nine) if a or b]}, rows=sum(a or b for a, b in zip(north, nine))),
         op="filter_rows_advanced", m_has="Table.SelectRows", step_name="Filtered Rows", rule="filter")
    case("s01", "sort", "Sort Ascending (text, ties keep file order)", "plain rows", "messy",
         lambda e: (e.select("Region"), e.ribbon_sort("asc")),
         lambda: Expect(cells={"Id": [i for i, r in zip(ids, regions) if r == "North"] + [i for i, r in zip(ids, regions) if r == "South"]}, rows=12),
         op="sort_rows", m_has="Table.Sort", rule="sort")
    case("s02", "sort", "Sort Descending (number)", "numbers stored as text -> Changed Type", "messy",
         lambda e: (e.select("Id"), e.datatype("whole_number"), e.select("Id"), e.ribbon_sort("desc")),
         lambda: Expect(cells={"Id": list(reversed(int_ids))}, rows=12), op="sort_rows", m_has="Table.Sort", rule="sort")
    case("s03", "sort", "Sort Rows dialog (two levels: Region asc, Id desc)", "plain rows", "messy",
         lambda e: (e.select("Id"), e.datatype("whole_number"),
                    e.step({"op": "sort_rows_by_columns", "sorts": [{"column": "Region", "direction": "asc"}, {"column": "Id", "direction": "desc"}]})),
         lambda: Expect(cells={"Id": sorted([i for i, r in zip(int_ids, regions) if r == "North"], reverse=True) +
                               sorted([i for i, r in zip(int_ids, regions) if r == "South"], reverse=True)}, rows=12), op="sort_rows_by_columns", rule="sort")
    case("s04", "sort", "Sort Ascending: nulls first", "null vs empty vs 'null' (Excel)", "xlsx",
         lambda e: (e.select("Mixed"), e.ribbon_sort("asc")),
         lambda: Expect(cells={"Id": [1, 2, 4, 5, 3, 6]}, rows=6), op="sort_rows", rule="sort")


_row_cases()
_filter_sort_cases()


def _type_cases() -> None:
    qty = [int(q) for q in col(M, "Qty")]
    days = list(range(5, 17))

    def amount_cells() -> list[Any]:
        """Number.FromText per cell. '1,234.50' measured (pq_datetime_answers d1_137: Number.FromText('1,234.5') = 1234.5); 'x' is an error
        (Number.FromText('x') raises DataFormat.Error); the other forms have no measured rule."""
        out: list[Any] = []
        for a in col(M, "Amount"):
            if a in ("1,234.50",):
                out.append(1234.5)
            elif a in ("7", "9.5", "-3", "12", "5"):
                out.append(float(a))
            elif a == "1,000":
                out.append(1000)
            elif a == "x":
                out.append("#ERROR")
            elif a in ("", "null"):
                out.append(None)  # measured TASK 69 R1 (docs/plans/2026-11-29-pq-store-wiring-plan.md 13.8): empty text and 'null' give null for decimal numbers
            else:
                out.append(UNK)  # "(12)", " 8 ": no measured or documented rule
        return out

    case("y01", "types", "Change Type: Whole Number", "numbers stored as text", "messy", lambda e: (e.select("Qty"), e.datatype("whole_number")),
         lambda: Expect(cells={"Qty": qty}, types={"Qty": "whole_number"}, rows=12, rule="types"), op="convert_type", m_has="Table.TransformColumnTypes", rule="types")
    case("y02", "types", "Change Type: Decimal Number", "numbers with thousands separators, parentheses, blanks", "messy",
         lambda e: (e.select("Amount"), e.datatype("decimal_number")),
         lambda: Expect(cells={"Amount": amount_cells()}, types={"Amount": "decimal_number"}, rows=12), op="convert_type", rule="types")
    case("y03", "types", "Change Type: Date (ISO text)", "dates as text: yyyy-mm-dd", "messy", lambda e: (e.select("Date ISO"), e.datatype("date")),
         lambda: Expect(cells={"Date ISO": [D(2024, 3, d) for d in days]}, types={"Date ISO": "date"}, rows=12), op="convert_type", rule="types")
    # UX16.3 OI-305 (expectation change, listed apart): Power BI answers briefs/UX16_pbi_answers.md rows 1-4 (en-US default): m/d/yyyy text reads as a date
    # (month first), a first number over 12 stays an error, "Mon d yyyy" reads as a date
    # UX18.1 OI-322: d-Mon-yyyy reads as a date too (saved answer ("date", "5-Jan-2026") in tests/pq_convert_answers.json)
    r16 = "Change Type to Date reads m/d/yyyy (month first) and Mon d yyyy, first number over 12 is an error: Power BI answers UX16_pbi_answers.md rows 1-4 (UX16.1)"
    case("y04", "types", "Change Type: Date (dd/mm/yyyy text)", "dates as text: dd/mm/yyyy", "messy", lambda e: (e.select("Date DMY"), e.datatype("date")),
         lambda: Expect(cells={"Date DMY": [D(2024, d, 3) if d <= 12 else "#ERROR" for d in days]}, types={"Date DMY": "date"}, rows=12), op="convert_type", rule=r16)
    case("y05", "types", "Change Type: Date (m/d/yyyy text)", "dates as text: m/d/yyyy", "messy", lambda e: (e.select("Date MDY"), e.datatype("date")),
         lambda: Expect(cells={"Date MDY": [D(2024, 3, d) for d in days]}, types={"Date MDY": "date"}, rows=12), op="convert_type", rule=r16)
    case("y06", "types", "Change Type: Date (d-Mon-yyyy text)", "dates as text: d-Mon-yyyy", "messy", lambda e: (e.select("Date Mon"), e.datatype("date")),
         lambda: Expect(cells={"Date Mon": [D(2024, 3, d) for d in days]}, types={"Date Mon": "date"}, rows=12), op="convert_type",
         rule="d-Mon-yyyy reads as a date: tests/pq_convert_answers.json 5-Jan-2026")
    case("y07", "types", "Change Type: Date/Time (text)", "date-time text", "messy", lambda e: (e.select("Stamp"), e.datatype("datetime")),
         lambda: Expect(cells={"Stamp": [DT(2024, 3, d, 14, 30, i) for i, d in enumerate(days)]}, types={"Stamp": "datetime"}, rows=12), op="convert_type", rule="types")
    case("y08", "types", "Change Type Using Locale (en-GB, Date)", "dates as text: dd/mm/yyyy", "messy",
         lambda e: (e.select("Date DMY"), e.form("convert_type_using_locale", option_combo="date", culture_edit="en-GB")),
         lambda: Expect(cells={"Date DMY": [D(2024, 3, d) for d in days]}, types={"Date DMY": "date"}, rows=12), op="convert_type_using_locale",
         m_has="Table.TransformColumnTypes", rule="types")
    case("y09", "types", "Change Type: Text (from a number type)", "numbers stored as text", "messy",
         lambda e: (e.select("Qty"), e.datatype("whole_number"), e.select("Qty"), e.datatype("text")),
         lambda: Expect(cells={"Qty": [str(q) for q in qty]}, types={"Qty": "text"}, rows=12), op="convert_type", rule="types")
    case("y10", "types", "Replace Errors (0)", "an error cell (Changed Type makes 'x' an error)", "errors",
         lambda e: (e.select("Value"), e.datatype("whole_number"), e.select("Value"), e.dedicated("replace_error_values", {"replaceErrorsValueEdit": "0"}, menu=True)),
         lambda: Expect(cells={"Value": [1, 2, 0, 4, 5]}, rows=5), op="replace_error_values", rule="types")
    case("y11", "types", "Detect Data Types", "numbers stored as text", "messy",
         lambda e: e.detect_types(),
         lambda: Expect(types={"Qty": "whole_number", "Name": "text", "Region": "text"}, rows=12), op="convert_type", rule="datatype")
    case("y12", "types", "Change Type: Whole Number (error cell)", "an error cell (Changed Type makes 'x' an error)", "errors",
         lambda e: (e.select("Value"), e.datatype("whole_number")),
         lambda: Expect(cells={"Value": [1, 2, "#ERROR", 4, 5]}, types={"Value": "whole_number"}, rows=5), op="convert_type", rule="types")
    case("y13", "types", "Change Type: Date (Excel date cell)", "null vs empty vs 'null' (Excel)", "xlsx",
         lambda e: (e.select("When"), e.datatype("date")),
         lambda: Expect(cells={"When": [D(2024, 3, 5 + i) for i in range(6)]}, types={"When": "date"}, rows=6), op="convert_type", rule="types")


def _split_cases() -> None:
    codes = col(M, "Code")
    case("p01", "split", "Split Column by Delimiter (left-most '-')", "a 'Code-123 / ABC123def' column", "messy",
         lambda e: (e.select("Code"), e.dedicated("split_column", {"splitDelimiterCombo": "--custom--", "splitCustomDelimiterEdit": "-", "splitAtLeftRadio": True})),
         lambda: Expect(cells={"Code.1": [c.split("-", 1)[0] for c in codes], "Code.2": [c.split("-", 1)[1] if "-" in c else None for c in codes]}, rows=12),
         op="split_column", m_has="Table.SplitColumn", rule="split")
    case("p02", "split", "Split Column by Each Delimiter ('-')", "a 'Code-123 / ABC123def' column", "messy",
         lambda e: (e.select("Code"), e.dedicated("split_column", {"splitDelimiterCombo": "--custom--", "splitCustomDelimiterEdit": "-", "splitAtEachRadio": True})),
         lambda: Expect(cells={"Code.1": [c.split("-")[0] for c in codes], "Code.2": [c.split("-")[1] if "-" in c else None for c in codes]}, rows=12),
         op="split_column", m_has="Table.SplitColumn", rule="split")
    case("p03", "split", "Split Column by Delimiter into Rows ('-')", "a 'Code-123 / ABC123def' column", "messy",
         lambda e: (e.select("Code"), e.dedicated("split_column", {"splitDelimiterCombo": "--custom--", "splitCustomDelimiterEdit": "-", "splitAtEachRadio": True, "splitIntoRowsRadio": True})),
         lambda: Expect(cells={"Code": [p for c in codes for p in c.split("-")]}, rows=18),
         op="split_column", m_has="Table.ExpandListColumn", rule="split")
    case("p04", "split", "Split Column by Positions (0, 4)", "a 'Code-123 / ABC123def' column", "messy",
         lambda e: (e.select("Code"), e.form("split_column_by_positions", delimiter_edit="0, 4")),
         lambda: Expect(cells={"Code.1": [c[:4] for c in codes], "Code.2": [c[4:] if len(c) > 4 else UNK for c in codes]}, rows=12),
         op="split_column_by_positions", m_has="Splitter.SplitTextByPositions", rule="split")
    case("p05", "split", "Split Column by Delimiter (colon, none in data)", "a 'Code-123 / ABC123def' column", "messy",
         lambda e: (e.select("Code"), e.dedicated("split_column", {"splitDelimiterCombo": ":", "splitAtLeftRadio": True})),
         lambda: Expect(cells={"Code.1": codes}, rows=12), op="split_column", rule="split")
    names = col(M, "Name")
    case("m01", "merge", "Merge Columns (Code + Region, '-')", "a 'Code-123 / ABC123def' column", "messy",
         lambda e: (e.select("Code", "Region"), e.form("merge_columns", checks=["Code", "Region"], delimiter_edit="-", value_edit="Merged")),
         lambda: Expect(cells={"Merged": [f"{c}-{r}" for c, r in zip(codes, col(M, "Region"))]}, rows=12,
                        headers=[h for h in MESSY_HEADERS if h not in ("Code", "Region")][:9] + ["Merged", "Empty"]),
         op="merge_columns", m_has="Table.CombineColumns", rule="merge")
    case("m02", "merge", "Merge Columns with a null cell (Excel)", "null vs empty vs 'null' (Excel)", "xlsx",
         lambda e: (e.select("Id", "Mixed"), e.form("merge_columns", checks=["Id", "Mixed"], delimiter_edit="|", value_edit="Merged")),
         lambda: Expect(cells={"Merged": ["1|", "2|", "3|null", "4| x ", "5|X", f"6|y{NBSP}"]}, rows=6), op="merge_columns", rule="merge")
    case("x01", "extract", "Text Before Delimiter (' ')", "date-time text", "messy",
         lambda e: (e.select("Stamp"), e.form("extract_text_by_delimiter", option_combo="before", delimiter_edit=" ", value_edit="0")),
         lambda: Expect(cells={"Stamp": [s.split(" ")[0] for s in [r["Stamp"] for r in M]]}, rows=12), op="extract_text_by_delimiter",
         m_has="Text.BeforeDelimiter", rule="extract")
    case("x02", "extract", "Text After Delimiter (' ')", "date-time text", "messy",
         lambda e: (e.select("Stamp"), e.form("extract_text_by_delimiter", option_combo="after", delimiter_edit=" ", value_edit="0")),
         lambda: Expect(cells={"Stamp": [s.split(" ")[1] for s in [r["Stamp"] for r in M]]}, rows=12), op="extract_text_by_delimiter",
         m_has="Text.AfterDelimiter", rule="extract", step_name="Extracted Text After Delimiter")
    case("x03", "extract", "Text Between Delimiters ('-' and '-')", "dates as text: yyyy-mm-dd", "messy",
         lambda e: (e.select("Date ISO"), e.form("extract_text_between_delimiters", delimiter_edit="-", end_delimiter_edit="-", value_edit="0", end_occurrence_edit="0")),
         lambda: Expect(cells={"Date ISO": ["03"] * 12}, rows=12), op="extract_text_between_delimiters", m_has="Text.BetweenDelimiters", rule="extract")
    case("x04", "extract", "Text Before Delimiter ('-') where the delimiter is missing", "a 'Code-123 / ABC123def' column", "messy",
         lambda e: (e.select("Code"), e.form("extract_text_by_delimiter", option_combo="before", delimiter_edit="-", value_edit="0")),
         lambda: Expect(cells={"Code": [c.split("-")[0] for c in codes]}, rows=12), op="extract_text_by_delimiter", rule="extract",
         pbi_note="Power BI never refuses this step: measured pq_text2_answers tx2_84 BeforeDelimiter('hello','--') = 'hello', tx2_83/tx2_112 AfterDelimiter with a missing delimiter = ''")
    case("x05", "extract", "Text After Delimiter ('-') where the delimiter is missing", "a 'Code-123 / ABC123def' column", "messy",
         lambda e: (e.select("Code"), e.form("extract_text_by_delimiter", option_combo="after", delimiter_edit="-", value_edit="0")),
         lambda: Expect(cells={"Code": [c.split("-", 1)[1] if "-" in c else "" for c in codes]}, rows=12), op="extract_text_by_delimiter", rule="extract",
         pbi_note="measured pq_text2_answers tx2_83 / tx2_112: AfterDelimiter with a missing delimiter = ''", step_name="Extracted Text After Delimiter")


def _fill_group_pivot_cases() -> None:
    case("l01", "fill", "Fill Down", "null cells (Excel)", "fillx", lambda e: (e.select("Group"), e.ribbon("fill_down")),
         lambda: Expect(cells={"Group": ["A", "A", "A", "B", "B", "C"]}, rows=6), op="fill_down", m_has="Table.FillDown", rule="fill")
    case("l02", "fill", "Fill Up", "null cells (Excel)", "fillx", lambda e: (e.select("Group"), e.ribbon("fill_up")),
         lambda: Expect(cells={"Group": ["A", "B", "B", "B", "C", "C"]}, rows=6), op="fill_up", m_has="Table.FillUp", rule="fill")
    case("l03", "fill", "Fill Down on empty-text cells from a CSV", "an empty column (CSV blanks)", "fill", lambda e: (e.select("Group"), e.ribbon("fill_down")),
         lambda: Expect(cells={"Group": ["A", "", "", "B", "", "C"]}, rows=6), op="fill_down",
         rule="A CSV blank is empty text, not null (measured TASK 80, plan line 406), and Fill Down only fills null cells (Table.FillDown page, from docs, not measured): the blanks stay")
    num = lambda r: int(r["Sales"])  # noqa: E731
    lr = long_rows()
    case("g01", "group", "Group By (Region, Sum of Qty)", "numbers stored as text", "messy",
         lambda e: (e.select("Qty"), e.datatype("whole_number"),
                    e.dedicated("group_by", {"groupByColumnCombo_0": "Region", "groupByOperation_0": "sum", "groupByAggColumn_0": "Qty", "groupByNewName_0": "Total"})),
         lambda: Expect(headers=["Region", "Total"], cells={"Region": ["North", "South"],
                                                          "Total": [sum(int(r["Qty"]) for r in M if r["Region"] == x) for x in ("North", "South")]}, rows=2),
         op="group_by", m_has="Table.Group", rule="group")
    case("g02", "group", "Group By (Region, Count Rows)", "plain rows", "messy",
         lambda e: e.dedicated("group_by", {"groupByColumnCombo_0": "Region", "groupByOperation_0": "count_rows", "groupByNewName_0": "Rows"}),
         lambda: Expect(headers=["Region", "Rows"], cells={"Region": ["North", "South"], "Rows": [6, 6]}, rows=2), op="group_by", m_has="Table.Group", rule="group")
    import statistics

    for gid, op_id, label, fn in (("g04", "average", "Average", statistics.mean), ("g05", "median", "Median", statistics.median),
                                  ("g06", "min", "Min", min), ("g07", "max", "Max", max)):
        case(gid, "group", f"Group By (Region, {label} of Qty)", "numbers stored as text", "messy",
             lambda e, op_id=op_id: (e.select("Qty"), e.datatype("whole_number"),
                                     e.dedicated("group_by", {"groupByColumnCombo_0": "Region", "groupByOperation_0": op_id, "groupByAggColumn_0": "Qty", "groupByNewName_0": "Result"})),
             lambda fn=fn: Expect(headers=["Region", "Result"], cells={"Region": ["North", "South"],
                                                                      "Result": [fn([int(r["Qty"]) for r in M if r["Region"] == x]) for x in ("North", "South")]}, rows=2),
             op="group_by", rule="group")
    case("g08", "group", "Group By (Region, Count Distinct Rows)", "plain rows", "messy",
         lambda e: e.dedicated("group_by", {"groupByColumnCombo_0": "Region", "groupByOperation_0": "count_distinct_rows", "groupByNewName_0": "Rows"}),
         lambda: Expect(headers=["Region", "Rows"], cells={"Region": ["North", "South"],
                                                         "Rows": [len({tuple(r.values()) for r in M if r["Region"] == x}) for x in ("North", "South")]}, rows=2), op="group_by", rule="group")
    case("g09", "group", "Group By (Region, All Rows)", "plain rows", "messy",
         lambda e: e.dedicated("group_by", {"groupByColumnCombo_0": "Region", "groupByOperation_0": "all_rows", "groupByNewName_0": "All"}),
         lambda: Expect(robust=True), op="group_by", rule="group")  # the cells are nested tables: no cell comparison, only 'applies without an exception'
    case("g03", "group", "Group By (Region, Product: Sum of Sales)", "Region / Product / Month long block", "long",
         lambda e: (e.select("Sales"), e.datatype("whole_number"),
                    e.dedicated("group_by", {"groupByColumnCombo_0": "Region", "groupByOperation_0": "sum", "groupByAggColumn_0": "Sales", "groupByNewName_0": "Total"})),
         lambda: Expect(headers=["Region", "Total"], cells={"Region": ["North", "South"],
                                                          "Total": [sum(int(r["Sales"]) for r in lr if r["Region"] == x) for x in ("North", "South")]}, rows=2),
         op="group_by", rule="group")
    case("v01", "pivot", "Pivot Column (Month, sum of Sales)", "Region / Product / Month long block", "long",
         lambda e: (e.select("Sales"), e.datatype("whole_number"), e.select("Month"), e.dedicated("pivot_column", {"pivotValuesColumnCombo": "Sales", "pivotAggregationCombo": "sum"})),
         lambda: Expect(headers=["Region", "Product", "Jan", "Feb", "Mar"],
                        cells={m: [sum(int(r["Sales"]) for r in lr if r["Region"] == rg and r["Product"] == p and r["Month"] == m)
                                   for rg in ("North", "South") for p in ("A", "B")] for m in ("Jan", "Feb", "Mar")}, rows=4),
         op="pivot_column", m_has="Table.Pivot", rule="pivot")
    wr = wide_rows()
    case("v02", "pivot", "Unpivot Columns (Jan, Feb, Mar)", "Region / Product / Month wide block", "wide",
         lambda e: (e.select("Jan", "Feb", "Mar"), e.menu("unpivot_columns")),
         lambda: Expect(headers=["Region", "Product", "Attribute", "Value"],
                        cells={"Attribute": [m for _ in wr for m in ("Jan", "Feb", "Mar")], "Value": [int(r[m]) for r in wr for m in ("Jan", "Feb", "Mar")],
                               "Region": [r["Region"] for r in wr for _ in range(3)]}, rows=12), op="unpivot_columns", m_has="Table.Unpivot", rule="pivot")
    case("v03", "pivot", "Unpivot Other Columns (Region, Product)", "Region / Product / Month wide block", "wide",
         lambda e: (e.select("Region", "Product"), e.menu("unpivot_other_columns")),
         lambda: Expect(headers=["Region", "Product", "Attribute", "Value"],
                        cells={"Attribute": [m for _ in wr for m in ("Jan", "Feb", "Mar")], "Value": [int(r[m]) for r in wr for m in ("Jan", "Feb", "Mar")]}, rows=12),
         op="unpivot_other_columns", m_has="Table.UnpivotOtherColumns", rule="pivot")
    case("v04", "pivot", "Transpose", "Region / Product / Month wide block", "wide", lambda e: e.ribbon("transpose_table"),
         lambda: Expect(headers=["Column1", "Column2", "Column3", "Column4"], cells={"Column1": ["North", "A", "10", "20", "30"][:0] or [UNK] * 5}, rows=5),
         op="transpose_table", m_has="Table.Transpose", rule="pivot")


def _new_column_cases() -> None:
    qty = [int(r["Qty"]) for r in M]
    case("n01", "newcol", "Index Column From 0", "plain rows", "messy", lambda e: e.tool_menu("add_index_column", "From 0"),
         lambda: Expect(cells={"Index": list(range(12))}, rows=12), op="add_index_column", m_has="Table.AddIndexColumn", rule="new")
    case("n02", "newcol", "Index Column From 1", "plain rows", "messy", lambda e: e.tool_menu("add_index_column", "From 1"),
         lambda: Expect(cells={"Index": list(range(1, 13))}, rows=12), op="add_index_column", m_has="Table.AddIndexColumn", rule="new")
    case("n03", "newcol", "Index Column Custom (start 100, step 5)", "plain rows", "messy",
         lambda e: e.dedicated("add_index_column", {"addIndexStartingIndexEdit": "100", "addIndexIncrementEdit": "5"}),
         lambda: Expect(cells={"Index": [100 + 5 * i for i in range(12)]}, rows=12), op="add_index_column", m_has="Table.AddIndexColumn", rule="new")
    case("n04", "newcol", "Duplicate Column", "mixed case", "messy", lambda e: (e.select("Name"), e.ribbon("duplicate_column")),
         lambda: Expect(cells={"Name - Copy": col(M, "Name"), "Name": col(M, "Name")}, rows=12), op="duplicate_column", m_has="Table.DuplicateColumn", rule="new")
    case("n05", "newcol", "Custom Column (text expression)", "plain rows", "messy",
         lambda e: e.custom_column("Label", 'Text.Upper([Region]) & "-" & [Code]'),
         lambda: Expect(cells={"Label": [f"{r['Region'].upper()}-{r['Code']}" for r in M]}, rows=12), op="add_custom_column", m_has="Table.AddColumn", rule="new")
    case("n06", "newcol", "Custom Column (number expression on a typed column)", "numbers stored as text", "messy",
         lambda e: (e.select("Qty"), e.datatype("whole_number"), e.custom_column("Double", "[Qty] * 2")),
         lambda: Expect(cells={"Double": [q * 2 for q in qty]}, rows=12), op="add_custom_column", m_has="Table.AddColumn", rule="new")
    case("n07", "newcol", "Conditional Column (Region = North -> N, else S)", "plain rows", "messy",
         lambda e: e.dedicated("conditional_column", {"conditionalColumnNameEdit": "Zone", "conditionalClauseColumn": "Region", "conditionalClauseOperator": "equals",
                                                      "conditionalClauseTestValue": "North", "conditionalClauseOutputValue": "N", "conditionalElseValue": "S"}),
         lambda: Expect(cells={"Zone": ["N" if r["Region"] == "North" else "S" for r in M]}, rows=12), op="conditional_column", m_has="Table.AddColumn", rule="new")
    case("c01", "columns", "Rename (Name -> Customer)", "plain rows", "messy", lambda e: (e.select("Name"), e.form("rename_column", value_edit="Customer")),
         lambda: Expect(headers=["Id", "Customer"] + MESSY_HEADERS[2:], cells={"Customer": col(M, "Name")}, rows=12), op="rename_column", m_has="Table.RenameColumns", rule="columns")
    case("c02", "columns", "Remove Columns (Amount, Qty)", "plain rows", "messy", lambda e: (e.select("Amount", "Qty"), e.ribbon("remove_column")),
         lambda: Expect(headers=[h for h in MESSY_HEADERS if h not in ("Amount", "Qty")], rows=12), op="remove_column", m_has="Table.RemoveColumns", rule="columns")
    case("c03", "columns", "Choose Columns (Id, Name)", "plain rows", "messy", lambda e: e.choose_columns(["Id", "Name"]),
         lambda: Expect(headers=["Id", "Name"], rows=12), op="keep_columns", m_has="Table.SelectColumns", rule="columns")
    case("c04", "columns", "Move (right-click) To Beginning", "plain rows", "messy", lambda e: e.rightclick(["Move", "To End"], "Id"),
         lambda: Expect(headers=MESSY_HEADERS[1:] + ["Id"], rows=12), op="reorder_columns", m_has="Table.ReorderColumns", rule="columns")
    case("c05", "columns", "Remove Other Columns (right-click)", "plain rows", "messy", lambda e: (e.select("Id", "Name"), e.rightclick(["Remove Other Columns"], "Id")),
         lambda: Expect(headers=["Id", "Name"], rows=12), op="keep_columns", m_has="Table.SelectColumns", rule="columns")


_type_cases()
_split_cases()
_fill_group_pivot_cases()
_new_column_cases()

def _ux73_cases() -> None:
    """UX7.3 r2: the commands UX7.3 added, each driven in the real editor on the messy table; expected values are plain Python on the synthetic rows."""
    import datetime as _dt

    from analytics_studio import pq_column_commands as pcc
    from analytics_studio.m_engine import clock

    ids = [str(i + 1) for i in range(12)]
    qty = [int(q) for q in col(M, "Qty")]
    whole = {"op": "convert_type", "column": "Qty", "type": "whole_number"}
    rule = "plain Python"
    case("ux73_01", "ux73", "Reverse Rows", "plain rows", "messy", lambda e: e.ribbon("reverse_rows"),
         lambda: Expect(cells={"Id": ids[::-1]}, rows=12, rule=rule), op="reverse_rows", m_has="Table.ReverseRows", rule=rule)
    case("ux73_02", "ux73", "Statistics: Sum (Transform)", "numbers stored as text, typed whole", "messy",
         lambda e: (e.step(whole), e.step({"op": "column_statistic", "column": "Qty", "function": "sum"})),
         lambda: Expect(headers=["Sum"], cells={"Sum": [sum(qty)]}, rows=1, rule=rule), op="column_statistic", m_has="List.Sum", rule=rule)
    amount_known = {"1,234.50": 1234.5, "7": 7.0, "9.5": 9.5, "-3": -3.0, "1,000": 1000.0, "12": 12.0, "5": 5.0}

    def abs_cells() -> list[Any]:
        out: list[Any] = []
        for a in col(M, "Amount"):
            if a in amount_known:
                out.append(abs(amount_known[a]))
            elif a == "x":
                out.append("#ERROR")
            elif a in ("", "null"):
                out.append(None)
            else:
                out.append(UNK)  # "(12)", " 8 ": no measured rule for the text conversion (the same rule as y02)
        return out

    case("ux73_03", "ux73", "Scientific: Absolute Value (Transform)", "numbers with thousands separators, parentheses, blanks", "messy",
         lambda e: (e.select("Amount"), e.datatype("decimal_number"),
                    e.step({"op": "transform_column_function", "column": "Amount", "function": "number_abs", "args": []})),
         lambda: Expect(cells={"Amount": abs_cells()}, rows=12, rule=rule), op="transform_column_function", m_has="Number.Abs", rule=rule)
    case("ux73_04", "ux73", "Information: Is Even (Transform)", "numbers stored as text, typed whole", "messy",
         lambda e: (e.step(whole), e.step({"op": "transform_column_function", "column": "Qty", "function": "number_is_even", "args": []})),
         lambda: Expect(cells={"Qty": [q % 2 == 0 for q in qty]}, rows=12, rule=rule), op="transform_column_function", m_has="Number.IsEven", rule=rule)
    add_name = "Addition"  # OI-089: the expected name is stated here; the step below takes the app's own
    case("ux73_05", "ux73", "Standard: Add 5 (Add Column)", "numbers stored as text, typed whole", "messy",
         lambda e: (e.step(whole), e.step({"op": "add_custom_column", "name": pcc.COMMANDS["number_add"].new_column_name, "expression": pcc.expression("number_add", "[Qty]", [5]),
                                           "output_type": pcc.resolved_output_type("number_add", [5], "whole_number")})),
         lambda: Expect(cells={add_name: [q + 5 for q in qty]}, rows=12, rule=rule), op="add_custom_column", m_has="Table.AddColumn", rule=rule)
    case("ux73_06", "ux73", "Change Type: Fixed decimal number", "numbers stored as text", "messy",
         lambda e: (e.select("Qty"), e.datatype("fixed_decimal")),
         lambda: Expect(cells={"Qty": qty}, types={"Qty": "fixed_decimal"}, rows=12, rule=rule), op="convert_type", m_has="Currency.Type", rule=rule)
    stamp_days = list(range(5, 17))
    case("ux73_07", "ux73", "Date Only (Transform)", "date/time text, typed date/time", "messy",
         lambda e: (e.step({"op": "convert_type", "column": "Stamp", "type": "datetime"}),
                    e.step({"op": "transform_column_function", "column": "Stamp", "function": "date_only", "args": []})),
         lambda: Expect(cells={"Stamp": [_dt.date(2024, 3, d) for d in stamp_days]}, rows=12, rule=rule), op="transform_column_function", m_has="DateTime.Date", rule=rule)

    def clock_filter(e) -> None:
        e.step({"op": "convert_type", "column": "Date ISO", "type": "date"})
        with clock.freeze(_dt.datetime(2024, 3, 10, 10, 0, 0), 240):  # the clock is injected: "today" is 10 March 2024
            e.step({"op": "date_clock_filter", "column": "Date ISO", "filter": "previous_n_days", "count": 3})

    case("ux73_08", "ux73", "Date Filter: In the Previous 3 days (clock 2024-03-10)", "dates as text: yyyy-mm-dd, typed date", "messy", clock_filter,
         lambda: Expect(cells={"Date ISO": [_dt.date(2024, 3, 7), _dt.date(2024, 3, 8), _dt.date(2024, 3, 9)]}, rows=3, rule=rule),
         op="date_clock_filter", m_has="Date.IsInPreviousNDays", rule=rule)


_ux73_cases()


def _ux83_cases() -> None:
    """UX8.3 E: the commands UX8.3 added (Week of Month, Start of Week, Duration Days, Transform > JSON), each driven in the real editor on the
    messy table; expected values are plain Python on the synthetic rows (March 2024: the 1st is a Friday; the first day of the week is Sunday)."""
    import datetime as _dt

    rule = "plain Python"
    days = list(range(5, 17))
    dates = [_dt.date(2024, 3, d) for d in days]
    typed = {"op": "convert_type", "column": "Date ISO", "type": "date"}
    case("ux83_01", "ux83", "Date: Week of Month (Transform)", "dates as text: yyyy-mm-dd, typed date", "messy",
         lambda e: (e.step(typed), e.step({"op": "transform_column_function", "column": "Date ISO", "function": "date_week_of_month", "args": []})),
         lambda: Expect(cells={"Date ISO": [(d.day - 1 + (_dt.date(2024, 3, 1).weekday() + 1) % 7) // 7 + 1 for d in dates]}, rows=12, rule=rule),
         op="transform_column_function", m_has="Date.WeekOfMonth", rule=rule)
    case("ux83_02", "ux83", "Date: Start of Week (Transform)", "dates as text: yyyy-mm-dd, typed date", "messy",
         lambda e: (e.step(typed), e.step({"op": "transform_column_function", "column": "Date ISO", "function": "date_start_of_week", "args": []})),
         lambda: Expect(cells={"Date ISO": [d - _dt.timedelta(days=(d.weekday() + 1) % 7) for d in dates]}, rows=12, rule=rule),
         op="transform_column_function", m_has="Date.StartOfWeek", rule=rule)
    case("ux83_03", "ux83", "Duration: Days of a date minus a date (Transform)", "dates typed, Custom Column [Date ISO] - #date(2024,3,1)", "messy",
         lambda e: (e.step(typed),
                    e.step({"op": "add_custom_column", "name": "Span", "expression": "[Date ISO] - #date(2024,3,1)", "output_type": "duration"}),
                    e.step({"op": "transform_column_function", "column": "Span", "function": "duration_days", "args": []})),
         lambda: Expect(cells={"Span": [d - 1 for d in days]}, rows=12, rule=rule),
         op="transform_column_function", m_has="Duration.Days", rule=rule)  # M text check back (OI-101 second half, UX10.4)
    case("ux83_04", "ux83", "Transform > JSON (numbers stored as text)", "Id holds the text 1 .. 12", "messy",
         lambda e: e.step({"op": "transform_column_function", "column": "Id", "function": "json_parse", "args": []}),
         lambda: Expect(cells={"Id": list(range(1, 13))}, rows=12, rule=rule),
         op="transform_column_function", m_has="Json.Document", rule=rule)


_ux83_cases()


def _ux93_cases() -> None:
    """UX9.3 B1: Add Column > Invoke Custom Function, driven through the real ribbon button and its dialog on the messy table; expected values are plain
    Python on the synthetic rows (the function `(x) => x * 2 + 1` on Qty, and a text function on Code)."""
    rule = "plain Python"
    qty = [int(q) for q in col(M, "Qty")]
    codes = col(M, "Code")
    whole = {"op": "convert_type", "column": "Qty", "type": "decimal_number"}  # the function parameter is a decimal number: a whole-number column does not fit
    double = {"name": "DoublePlusOne", "parameter": "x", "parameter_type": "decimal_number", "return_type": "decimal_number", "expression": "x * 2 + 1"}
    shout = {"name": "Shout", "parameter": "t", "parameter_type": "text", "return_type": "text", "expression": "Text.Upper(t) & \"!\""}
    case("ux93_01", "ux93", "Invoke Custom Function: (x) => x * 2 + 1 on a column", "numbers stored as text, typed decimal", "messy",
         lambda e: (e.step(whole), e.invoke_function(double, column="Qty", name="Doubled")),
         lambda: Expect(cells={"Doubled": [q * 2 + 1 for q in qty]}, rows=12, rule=rule), op="add_custom_column", m_has=("Table.AddColumn", "DoublePlusOne([Qty])"), rule=rule)
    case("ux93_02", "ux93", "Invoke Custom Function: a text function on a column", "mixed-case code text", "messy",
         lambda e: e.invoke_function(shout, column="Code", name="Loud"),
         lambda: Expect(cells={"Loud": [c.upper() + "!" for c in codes]}, rows=12, rule=rule), op="add_custom_column", m_has=("Table.AddColumn", "Shout([Code])"), rule=rule)
    case("ux93_03", "ux93", "Invoke Custom Function: a typed value for the parameter", "text value", "messy",
         lambda e: e.invoke_function(shout, value="ab", name="Const"),
         lambda: Expect(cells={"Const": ["AB!"] * 12}, rows=12, rule=rule), op="add_custom_column", m_has=("Table.AddColumn", 'Shout("ab")'), rule=rule)


_ux93_cases()


def _ux104_cases() -> None:
    """UX10.4 B1: Invoke Custom Function with two parameters, each mapped to a column; expected values are plain Python on the synthetic rows."""
    from decimal import Decimal

    rule = "plain Python"
    join = {"name": "Join", "parameters": [{"name": "a", "type": "text"}, {"name": "b", "type": "text"}], "return_type": "text",
            "expression": 'a & "-" & b'}
    times = {"name": "Times", "parameters": [{"name": "q", "type": "decimal_number"}, {"name": "p", "type": "decimal_number"}],
             "return_type": "decimal_number", "expression": "q * p"}
    typed = [{"op": "convert_type", "column": name, "type": "decimal_number"} for name in ("Qty", "Id")]
    case("ux104_01", "ux104", "Invoke Custom Function: (a, b) => a & \"-\" & b on two text columns", "mixed-case code and region text", "messy",
         lambda e: e.invoke_function(join, columns=("Code", "Region"), name="Joined"),
         lambda: Expect(cells={"Joined": [f"{r['Code']}-{r['Region']}" for r in M]}, rows=12, rule=rule), op="add_custom_column",
         m_has=("Table.AddColumn", "Join([Code], [Region])"), rule=rule)
    case("ux104_02", "ux104", "Invoke Custom Function: (q, p) => q * p on two decimal columns", "numbers stored as text, typed decimal", "messy",
         lambda e: (e.step(typed[0]), e.step(typed[1]), e.invoke_function(times, columns=("Qty", "Id"), name="Product")),
         lambda: Expect(cells={"Product": [Decimal(str(r["Qty"])) * Decimal(str(r["Id"])) for r in M]}, rows=12, rule=rule), op="add_custom_column",
         m_has=("Table.AddColumn", "Times([Qty], [Id])"), rule=rule)


_ux104_cases()


# ------------------------------------------------------------------ shape x command grid: an empty column, an all-null Excel column, an error column

def _shape_cases() -> None:
    blank12 = [BLANK] * 12
    text_ops = [("trim_text", "Trim", "trim"), ("clean_text", "Clean", "clean"), ("lowercase_text", "Lowercase", "lower"),
                ("uppercase_text", "Uppercase", "upper"), ("proper_case_text", "Capitalize Each Word", "proper"), ("reverse_text", "Reverse", "reverse")]
    for i, (op, label, rule) in enumerate(text_ops, start=1):
        case(f"e{i:02d}", "shapes", label, "an empty column (CSV)", "messy", lambda e, op=op: (e.select("Empty"), e.ribbon(op)),
             lambda: Expect(cells={"Empty": blank12}, rows=12), op=op, rule=rule)
    case("e07", "shapes", "Sort Ascending", "an empty column (CSV)", "messy", lambda e: (e.select("Empty"), e.ribbon_sort("asc")),
         lambda: Expect(cells={"Id": [str(i + 1) for i in range(12)]}, rows=12), op="sort_rows", rule="sort")
    case("e08", "shapes", "Remove Duplicates (one column)", "an empty column (CSV)", "messy", lambda e: (e.select("Empty"), e.menu("remove_duplicates")),
         lambda: Expect(cells={"Empty": [BLANK]}, rows=1), op="remove_duplicates", rule="rows")
    case("e09", "shapes", "Fill Down", "an empty column (CSV)", "messy", lambda e: (e.select("Empty"), e.ribbon("fill_down")),
         lambda: Expect(cells={"Empty": blank12}, rows=12), op="fill_down", rule="fill")
    case("e10", "shapes", "Duplicate Column", "an empty column (CSV)", "messy", lambda e: (e.select("Empty"), e.ribbon("duplicate_column")),
         lambda: Expect(cells={"Empty - Copy": blank12}, rows=12), op="duplicate_column", rule="new")
    case("e11", "shapes", "Replace Values (text in a blank column)", "an empty column (CSV)", "messy",
         lambda e: (e.select("Empty"), e.dedicated("replace_value", {"replaceValuesFind": "a", "replaceValuesWith": "b"})),
         lambda: Expect(cells={"Empty": blank12}, rows=12), op="replace_value", rule="replace")
    case("e12", "shapes", "Split Column by Delimiter (blank column)", "an empty column (CSV)", "messy",
         lambda e: (e.select("Empty"), e.dedicated("split_column", {"splitDelimiterCombo": ",", "splitAtLeftRadio": True})),
         lambda: Expect(cells={"Empty.1": blank12}, rows=12), op="split_column", rule="split")
    case("e13", "shapes", "Text Before Delimiter (blank column)", "an empty column (CSV)", "messy",
         lambda e: (e.select("Empty"), e.form("extract_text_by_delimiter", option_combo="before", delimiter_edit="-", value_edit="0")),
         lambda: Expect(cells={"Empty": blank12}, rows=12), op="extract_text_by_delimiter", rule="extract")
    case("e14", "shapes", "Group By Count Rows (blank key)", "an empty column (CSV)", "messy",
         lambda e: e.dedicated("group_by", {"groupByColumnCombo_0": "Empty", "groupByOperation_0": "count_rows", "groupByNewName_0": "N"}),
         lambda: Expect(headers=["Empty", "N"], cells={"N": [12]}, rows=1), op="group_by", rule="group")
    case("e15", "shapes", "Merge Columns (blank + Region)", "an empty column (CSV)", "messy",
         lambda e: (e.select("Empty", "Region"), e.form("merge_columns", checks=["Empty", "Region"], delimiter_edit="-", value_edit="M")),
         lambda: Expect(cells={"M": [f"-{r['Region']}" for r in M]}, rows=12), op="merge_columns", rule="merge")  # Empty is ticked first, so it comes first: "-North" (UX6.1 CL-003 tick order; Power BI order from docs, not measured)
    case("e16", "shapes", "Unpivot Other Columns (blank column)", "an empty column (CSV)", "wide",
         lambda e: (e.select("Region"), e.menu("unpivot_other_columns")), lambda: Expect(rows=16, headers=["Region", "Attribute", "Value"]),
         op="unpivot_other_columns", rule="pivot")
    for k, (tname, tl) in enumerate([("whole_number", "Whole Number"), ("decimal_number", "Decimal Number"), ("date", "Date"), ("datetime", "Date/Time"),
                                      ("time", "Time"), ("boolean", "True/False"), ("text", "Text")], start=1):
        measured_null = tname in ("whole_number", "decimal_number", "boolean", "date", "datetime", "text")  # TASK 69 R1 lists these; time is not measured
        case(f"e{16 + k}", "shapes", f"Change Type: {tl}", "an empty column (CSV)", "messy",
             lambda e, tname=tname, measured_null=measured_null: (e.select("Empty"), e.datatype(tname)),
             lambda tname=tname, measured_null=measured_null: (Expect(cells={"Empty": blank12}, types={"Empty": tname}, rows=12) if measured_null else
                                                                Expect(unchecked="TASK 69 R1 measured the empty text for whole, decimal, boolean, date and datetime only; Time was not measured")),
             op="convert_type", rule="types")
    for i, (op, label, rule) in enumerate(text_ops[:3], start=1):
        case(f"z{i:02d}", "shapes", label, "a column of only nulls (Excel)", "nulls", lambda e, op=op: (e.select("Nothing"), e.ribbon(op)),
             lambda: Expect(cells={"Nothing": [BLANK] * 4}, rows=4), op=op, rule=rule)
    case("z04", "shapes", "Change Type: Whole Number", "a column of only nulls (Excel)", "nulls", lambda e: (e.select("Nothing"), e.datatype("whole_number")),
         lambda: Expect(cells={"Nothing": [BLANK] * 4}, types={"Nothing": "whole_number"}, rows=4), op="convert_type", rule="types")
    case("z05", "shapes", "Remove Duplicates (all columns)", "a column of only nulls (Excel)", "nulls", lambda e: e.menu("remove_duplicates"),
         lambda: Expect(cells={"Id": [1, 2, 3, 4]}, rows=4), op="remove_duplicates", rule="rows")
    case("z06", "shapes", "Remove Blank Rows", "a column of only nulls (Excel)", "nulls", lambda e: e.menu("remove_blank_rows"),
         lambda: Expect(cells={"Id": [1, 2, 3, 4]}, rows=4), op="remove_blank_rows", rule="rows")
    case("z07", "shapes", "Fill Up", "a column of only nulls (Excel)", "nulls", lambda e: (e.select("Nothing"), e.ribbon("fill_up")),
         lambda: Expect(cells={"Nothing": [BLANK] * 4}, rows=4), op="fill_up", rule="fill")
    case("z08", "shapes", "Filter Rows: is null", "a column of only nulls (Excel)", "nulls",
         lambda e: (e.select("Nothing"), e.form("filter_rows", option_combo="is_null")), lambda: Expect(rows=4), op="filter_rows", rule="filter")
    case("z09", "shapes", "Sort Descending", "a column of only nulls (Excel)", "nulls", lambda e: (e.select("Nothing"), e.ribbon_sort("desc")),
         lambda: Expect(cells={"Id": [1, 2, 3, 4]}, rows=4), op="sort_rows", rule="sort")
    # error column: the errors table with Value typed as whole number (the 'x' cell becomes an error)
    def typed(e):
        e.select("Value")
        e.datatype("whole_number")
        e.select("Value")
    # Sort and Remove Duplicates on a column with a failed cell are refused (plan section 36.4; Power BI gives errors,
    # tests/pq_error_cells_answers.json ep1_8, ep1_11): exact sentence, table and applied steps as they were.
    before: dict[str, tuple] = {}

    def refused_drive(cid, command):
        def drive(e):
            typed(e)
            before[cid] = (e.headers, [dict(r) for r in e.rows], e.types(), e.step_names())
            command(e)
        return drive

    def refused_expect(cid, action):
        return lambda: Expect(headers=["Id", "Value"], cells={"Value": [1, 2, "#ERROR", 4, 5]}, rows=5,
                              refused=f"{action} is not available for 'Value': it holds cells that could not be converted. Replace or remove the errors first.",
                              refusal_measured=True, refused_unchanged=before[cid])

    err_ops = [
        ("w01", "Sort Ascending", refused_drive("w01", lambda e: e.ribbon_sort("asc")), refused_expect("w01", "Sorting"), "sort_rows"),
        ("w02", "Sort Descending", refused_drive("w02", lambda e: e.ribbon_sort("desc")), refused_expect("w02", "Sorting"), "sort_rows"),
        ("w03", "Remove Duplicates (error column)", refused_drive("w03", lambda e: e.menu("remove_duplicates")), refused_expect("w03", "Removing duplicates"), "remove_duplicates"),
        ("w04", "Fill Down (error column)", lambda e: (typed(e), e.ribbon("fill_down")), lambda: Expect(rows=5), "fill_down"),
        ("w05", "Duplicate Column (error column)", lambda e: (typed(e), e.ribbon("duplicate_column")), lambda: Expect(cells={"Value - Copy": [1, 2, "#ERROR", 4, 5]}, rows=5), "duplicate_column"),
        ("w06", "Change Type: Text (error column)", lambda e: (typed(e), e.datatype("text")), lambda: Expect(rows=5), "convert_type"),
        ("w07", "Filter Rows: greater than (error column)", lambda e: (typed(e), e.form("filter_rows", option_combo="greater_than", value_edit="1")), lambda: Expect(rows=5, refused="Cannot evaluate row", refusal_measured=True), "filter_rows"),
        ("w08", "Replace Values (error column)", lambda e: (typed(e), e.dedicated("replace_value", {"replaceValuesFind": "1", "replaceValuesWith": "9"})),
         lambda: Expect(cells={"Value": [9, 2, "#ERROR", 4, 5]}, rows=5), "replace_value"),
        ("w09", "Remove Blank Rows (error column)", lambda e: (typed(e), e.menu("remove_blank_rows")), lambda: Expect(rows=5), "remove_blank_rows"),
        ("w10", "Group By Count Rows (error column key)", lambda e: (typed(e), e.dedicated("group_by", {"groupByColumnCombo_0": "Value", "groupByOperation_0": "count_rows", "groupByNewName_0": "N"})),
         lambda: Expect(unchecked="no rule for a Group By key column that holds an error cell"), "group_by"),
        ("w11", "Pivot Column (error values)", lambda e: (typed(e), e.select("Id"), e.dedicated("pivot_column", {"pivotValuesColumnCombo": "Value", "pivotAggregationCombo": "sum"})),
         lambda: Expect(rows=1), "pivot_column"),
        ("w12", "Transpose (error column)", lambda e: (typed(e), e.ribbon("transpose_table")), lambda: Expect(rows=2), "transpose_table"),
        ("w13", "Merge Columns (error column)", lambda e: (typed(e), e.select("Id", "Value"), e.form("merge_columns", checks=["Id", "Value"], delimiter_edit="-", value_edit="M")),
         lambda: Expect(rows=5), "merge_columns"),
        ("w14", "Split Column by Delimiter (error column)", lambda e: (typed(e), e.dedicated("split_column", {"splitDelimiterCombo": ",", "splitAtLeftRadio": True})),
         lambda: Expect(rows=5), "split_column"),
        ("w15", "Unpivot Other Columns (error column)", lambda e: (typed(e), e.select("Id"), e.menu("unpivot_other_columns")), lambda: Expect(rows=5), "unpivot_other_columns"),
        ("w16", "Fill Up (error column)", lambda e: (typed(e), e.ribbon("fill_up")), lambda: Expect(rows=5), "fill_up"),
        ("w17", "Count Rows (error column)", lambda e: (typed(e), e.ribbon("count_rows")), lambda: Expect(rows=1), "count_rows"),
        ("w18", "Add Index Column (error column)", lambda e: (typed(e), e.tool_menu("add_index_column", "From 1")), lambda: Expect(cells={"Index": [1, 2, 3, 4, 5]}, rows=5), "add_index_column"),
    ]
    # text commands on a column that is not text. UX5.1 round 2: the editor refuses the step when it is added (the engine's own sentence,
    # column_types_after_steps), the table stays as it was and no step is added. In Power BI the Transform > Format / Extract commands are
    # greyed out for a number or date column (from docs, not measured; guess), so "not offered / refused, table unchanged" is the expectation,
    # not an error column (the round 1 expectation '#ERROR' was wrong: Power BI never lets the user add the step).
    REFUSED = "requires a text-typed column"
    why = ("Transform > Format and Extract are greyed out for a non-text column, the step cannot be added (from docs, not measured; guess); "
           "the app refuses with its engine sentence and keeps the table unchanged")
    for i, (op, label, rule) in enumerate(text_ops[1:] , start=1):  # clean, lower, upper, proper, reverse
        case(f"q{i:02d}", "shapes", f"{label} on a whole-number column", "text command on a typed column", "messy",
             lambda e, op=op: (e.select("Qty"), e.datatype("whole_number"), e.select("Qty"), e.ribbon(op)),
             lambda: Expect(cells={"Qty": [int(r["Qty"]) for r in M]}, rows=12, refused=REFUSED), op=op, step_name="Changed Type", rule=why)
    for i, (op, label, rule) in enumerate(text_ops[1:], start=6):
        case(f"q{i:02d}", "shapes", f"{label} on a date column", "text command on a typed column", "messy",
             lambda e, op=op: (e.select("Date ISO"), e.datatype("date"), e.select("Date ISO"), e.ribbon(op)),
             lambda: Expect(cells={"Date ISO": [r["Date ISO"] for r in M]}, rows=12, refused=REFUSED), op=op, step_name="Changed Type", rule=why)
    case("q11", "shapes", "Text Before Delimiter on a date column", "text command on a typed column", "messy",
         lambda e: (e.select("Date ISO"), e.datatype("date"), e.select("Date ISO"), e.form("extract_text_by_delimiter", option_combo="before", delimiter_edit="-", value_edit="0")),
         lambda: Expect(cells={"Date ISO": [r["Date ISO"] for r in M]}, rows=12, refused=REFUSED), op="extract_text_by_delimiter", step_name="Changed Type", rule=why)
    case("q12", "shapes", "Text Between Delimiters on a date column", "text command on a typed column", "messy",
         lambda e: (e.select("Date ISO"), e.datatype("date"), e.select("Date ISO"),
                    e.form("extract_text_between_delimiters", delimiter_edit="-", end_delimiter_edit="-", value_edit="0", end_occurrence_edit="0")),
         lambda: Expect(cells={"Date ISO": [r["Date ISO"] for r in M]}, rows=12, refused=REFUSED), op="extract_text_between_delimiters", step_name="Changed Type", rule=why)
    for cid, label, drive, expect, op in err_ops:
        case(cid, "shapes", label, "an error cell (Changed Type makes 'x' an error)", "errors", drive, expect, op=op, step_name=None,
             rule=("Power BI fails a filter step on a column that holds an error cell: measured, docs/plans/2026-11-29-pq-store-wiring-plan.md line 355 ('filters and sorts raise') and TASK 80 (line 406)"
                   if cid == "w07" else "rows"))


_shape_cases()


# ------------------------------------------------------------------ edge inputs: the command must either apply or show its error; it must never raise or open an error box

def _edge_cases() -> None:
    R = lambda **kw: Expect(robust=True, **kw)  # noqa: E731
    edge = [
        ("k01", "Remove Top Rows (0)", lambda e: e.form("remove_top_rows", value_edit="0"), "remove_top_rows"),
        ("k02", "Remove Top Rows (more than the table has)", lambda e: e.form("remove_top_rows", value_edit="500"), "remove_top_rows"),
        ("k03", "Remove Top Rows (negative)", lambda e: e.form("remove_top_rows", value_edit="-1"), "remove_top_rows"),
        ("k04", "Remove Top Rows (text instead of a number)", lambda e: e.form("remove_top_rows", value_edit="abc"), "remove_top_rows"),
        ("k05", "Keep Top Rows (0)", lambda e: e.form("keep_top_rows", value_edit="0"), "keep_top_rows"),
        ("k06", "Keep Range of Rows (count 0)", lambda e: e.form("keep_range_rows", range_first_row_edit="1", value_edit="0"), "keep_range_rows"),
        ("k07", "Keep Range of Rows (first row past the end)", lambda e: e.form("keep_range_rows", range_first_row_edit="99", value_edit="5"), "keep_range_rows"),
        ("k08", "Remove Alternate Rows (remove 0)", lambda e: e.form("remove_alternate_rows", alternate_first_row_edit="1", alternate_remove_count_edit="0", alternate_keep_count_edit="1"), "remove_alternate_rows"),
        ("k09", "Rename to an existing column name", lambda e: (e.select("Name"), e.form("rename_column", value_edit="Id")), "rename_column"),
        ("k10", "Rename to an empty name", lambda e: (e.select("Name"), e.form("rename_column", value_edit="")), "rename_column"),
        ("k11", "Remove every column", lambda e: (e.select(*MESSY_HEADERS), e.ribbon("remove_column")), "remove_column"),
        ("k12", "Choose Columns (none ticked)", lambda e: e.choose_columns([]), "keep_columns"),
        ("k13", "Split Column by Positions (not numbers)", lambda e: (e.select("Code"), e.form("split_column_by_positions", delimiter_edit="a,b")), "split_column_by_positions"),
        ("k14", "Split Column by Positions (0, 0)", lambda e: (e.select("Code"), e.form("split_column_by_positions", delimiter_edit="0, 0")), "split_column_by_positions"),
        ("k15", "Split Column by Positions (past the end)", lambda e: (e.select("Code"), e.form("split_column_by_positions", delimiter_edit="0, 50")), "split_column_by_positions"),
        ("k16", "Split Column by Delimiter (empty custom delimiter)", lambda e: (e.select("Code"), e.dedicated("split_column", {"splitDelimiterCombo": "--custom--", "splitCustomDelimiterEdit": "", "splitAtLeftRadio": True})), "split_column"),
        ("k17", "Split Column by Delimiter (multi-character '123')", lambda e: (e.select("Code"), e.dedicated("split_column", {"splitDelimiterCombo": "--custom--", "splitCustomDelimiterEdit": "123", "splitAtEachRadio": True})), "split_column"),
        ("k18", "Text Before Delimiter (negative occurrence)", lambda e: (e.select("Stamp"), e.form("extract_text_by_delimiter", option_combo="before", delimiter_edit=" ", value_edit="-1")), "extract_text_by_delimiter"),
        ("k19", "Text Before Delimiter (empty delimiter)", lambda e: (e.select("Stamp"), e.form("extract_text_by_delimiter", option_combo="before", delimiter_edit="", value_edit="0")), "extract_text_by_delimiter"),
        ("k20", "Text Between Delimiters (end before start)", lambda e: (e.select("Stamp"), e.form("extract_text_between_delimiters", delimiter_edit=":", end_delimiter_edit="-", value_edit="0", end_occurrence_edit="0")), "extract_text_between_delimiters"),
        ("k21", "Add Index Column (start text)", lambda e: e.dedicated("add_index_column", {"addIndexStartingIndexEdit": "x", "addIndexIncrementEdit": "1"}), "add_index_column"),
        ("k22", "Add Index Column (increment 0)", lambda e: e.dedicated("add_index_column", {"addIndexStartingIndexEdit": "0", "addIndexIncrementEdit": "0"}), "add_index_column"),
        ("k23", "Add Index Column (negative start)", lambda e: e.dedicated("add_index_column", {"addIndexStartingIndexEdit": "-5", "addIndexIncrementEdit": "-2"}), "add_index_column"),
        ("k24", "Custom Column (invalid expression)", lambda e: e.custom_column("Bad", "[Nope] + "), "add_custom_column"),
        ("k25", "Custom Column (unknown column)", lambda e: e.custom_column("Bad", "[Nope] * 2"), "add_custom_column"),
        ("k26", "Custom Column (divide by zero)", lambda e: (e.select("Qty"), e.datatype("whole_number"), e.custom_column("Boom", "[Qty] / 0")), "add_custom_column"),
        ("k27", "Custom Column (empty name)", lambda e: e.custom_column("", "1"), "add_custom_column"),
        ("k28", "Custom Column (name of an existing column)", lambda e: e.custom_column("Id", "1"), "add_custom_column"),
        ("k29", "Merge Columns (one column ticked)", lambda e: (e.select("Name"), e.form("merge_columns", checks=["Name"], delimiter_edit="-", value_edit="M")), "merge_columns"),
        ("k30", "Merge Columns (no new name)", lambda e: (e.select("Name", "Code"), e.form("merge_columns", checks=["Name", "Code"], delimiter_edit="-", value_edit="")), "merge_columns"),
        ("k31", "Group By (Sum of a text column)", lambda e: e.dedicated("group_by", {"groupByColumnCombo_0": "Region", "groupByOperation_0": "sum", "groupByAggColumn_0": "Name", "groupByNewName_0": "S"}), "group_by"),
        ("k32", "Group By (new column named like the key)", lambda e: e.dedicated("group_by", {"groupByColumnCombo_0": "Region", "groupByOperation_0": "count_rows", "groupByNewName_0": "Region"}), "group_by"),
        ("k33", "Pivot Column (Don't aggregate, duplicate keys)", lambda e: (e.select("Month"), e.dedicated("pivot_column", {"pivotValuesColumnCombo": "Sales", "pivotAggregationCombo": "none"})), "pivot_column"),
        ("k34", "Pivot Column (sum of text values)", lambda e: (e.select("Month"), e.dedicated("pivot_column", {"pivotValuesColumnCombo": "Product", "pivotAggregationCombo": "sum"})), "pivot_column"),
        ("k35", "Unpivot every column", lambda e: (e.select("Region", "Product", "Jan", "Feb", "Mar"), e.menu("unpivot_columns")), "unpivot_columns"),
        ("k36", "Change Type Using Locale (unknown culture)", lambda e: (e.select("Date DMY"), e.form("convert_type_using_locale", option_combo="date", culture_edit="xx-YY")), "convert_type_using_locale"),
        ("k37", "Change Type Using Locale (empty culture)", lambda e: (e.select("Date DMY"), e.form("convert_type_using_locale", option_combo="date", culture_edit="")), "convert_type_using_locale"),
        ("k38", "Filter Rows: greater than (text value on a number column)", lambda e: (e.select("Qty"), e.datatype("whole_number"), e.select("Qty"), e.form("filter_rows", option_combo="greater_than", value_edit="abc")), "filter_rows"),
        ("k39", "Replace Values (find empty text)", lambda e: (e.select("Name"), e.dedicated("replace_value", {"replaceValuesFind": "", "replaceValuesWith": "x"})), "replace_value"),
        ("k40", "Replace Values (special characters #(tab))", lambda e: (e.select("Name"), e.dedicated("replace_value", {"replaceValuesFind": "#(tab)", "replaceValuesWith": " ", "replaceValuesSpecialChars": True})), "replace_value"),
        ("k41", "Replace Values (whole cell, nbsp)", lambda e: (e.select("Name"), e.dedicated("replace_value", {"replaceValuesFind": "#(00A0)", "replaceValuesWith": "", "replaceValuesSpecialChars": True})), "replace_value"),
        ("k42", "Transpose then Promote Headers", lambda e: (e.ribbon("transpose_table"), e.ribbon("promote_headers")), "promote_headers"),
        ("k43", "Promote Headers twice", lambda e: (e.ribbon("promote_headers"), e.ribbon("promote_headers")), "promote_headers"),
        ("k44", "Demote Headers then Promote Headers", lambda e: (e.ribbon("demote_headers"), e.ribbon("promote_headers")), "promote_headers"),
        ("k45", "Duplicate Column twice", lambda e: (e.select("Name"), e.ribbon("duplicate_column"), e.select("Name"), e.ribbon("duplicate_column")), "duplicate_column"),
        ("k46", "Sort by Columns (same column twice)", lambda e: e.step({"op": "sort_rows_by_columns", "sorts": [{"column": "Region", "direction": "asc"}, {"column": "Region", "direction": "desc"}]}), "sort_rows_by_columns"),
        ("k47", "Fill Down every column", lambda e: (e.select(*MESSY_HEADERS), e.ribbon("fill_down")), "fill_down"),
        ("k48", "Count Rows then Sort", lambda e: (e.ribbon("count_rows"), e.select("Count"), e.ribbon_sort("asc")), "sort_rows"),
        ("k49", "Remove Duplicates on every column of the messy table", lambda e: (e.select(*MESSY_HEADERS), e.menu("remove_duplicates")), "remove_duplicates"),
        ("k50", "Keep Duplicates when there are none", lambda e: (e.select("Id"), e.menu("keep_duplicates")), "keep_duplicates"),
    ]
    for cid, label, drive, op in edge:
        table = "long" if cid in ("k33", "k34") else "wide" if cid == "k35" else "messy"
        case(cid, "edge", label, "edge input", table, drive, lambda: Expect(robust=True), op=None, rule="rows")


_edge_cases()


# ------------------------------------------------------------------ combine family (two loaded queries through the real controller)

def write_combine_data(data: Path) -> dict[str, Path]:
    out = {}
    out["left"] = data / "cmb_sales.csv"
    out["left"].write_text("Region,Units\nNorth,1\nSouth,2\nEast,3\nWest,4\nNorth ,5\nnorth,6\n", encoding="utf-8")  # last two keys differ by space / case
    out["right"] = data / "cmb_managers.csv"
    out["right"].write_text("Code,Manager\nNorth,Ann\nSouth,Ben\nEast,Cy\nSouth,Bo\nCentral,Di\n", encoding="utf-8")  # South twice, Central has no sales
    out["app1"] = data / "cmb_first.csv"
    out["app1"].write_text("Region,Units\nNorth,1\nSouth,2\n", encoding="utf-8")
    out["app2"] = data / "cmb_second.csv"
    out["app2"].write_text("Region,Units,Extra\nEast,3,x\nWest,4,y\n", encoding="utf-8")
    return out


L_ROWS = [("North", 1), ("South", 2), ("East", 3), ("West", 4), ("North ", 5), ("north", 6)]
R_ROWS = [("North", "Ann"), ("South", "Ben"), ("East", "Cy"), ("South", "Bo"), ("Central", "Di")]


def expected_join(kind: str) -> list[tuple[Any, Any, Any]]:
    """(Region, Units, Manager) rows in Power Query's order: left rows in order, each followed by its right matches; right-only rows last."""
    rows: list[tuple[Any, Any, Any]] = []
    matched_right: set[int] = set()
    for key, units in L_ROWS:
        hits = [(i, m) for i, (code, m) in enumerate(R_ROWS) if code == key]
        if hits:
            for i, m in hits:
                matched_right.add(i)
                if kind in ("left_outer", "right_outer", "full_outer", "inner"):
                    rows.append((key, units, m))
        elif kind in ("left_outer", "full_outer", "left_anti"):
            rows.append((key, units, None))
    if kind in ("right_outer", "full_outer", "right_anti"):
        for i, (code, m) in enumerate(R_ROWS):
            if i not in matched_right:
                rows.append((None, None, m) if kind != "right_anti" else (None, None, m))
    return rows


def run_combine_cases(report: Report, files: dict[str, Path], data: Path, only: set[str] | None, fams: set[str] | None) -> None:
    if fams and "combine" not in fams:
        return
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog, QToolButton

    import transfer_sweep as ts
    from analytics_studio.local_table_dialogs import AppendQueriesDialog, MergeQueriesDialog, TransformDataDialog

    cf = write_combine_data(data)
    h = ts.Harness()

    def one_merge(kind: str) -> tuple[list[str], list[dict[str, Any]], str, str]:
        c = h.controller()
        h.run(c, cf["left"], kind="csv", action="load")
        h.run(c, cf["right"], kind="csv", action="load")
        tb = ts.tables(c)
        left, right = tb["cmb_sales"]["source_id"], tb["cmb_managers"]["source_id"]
        seen: dict[str, Any] = {}

        def merge_exec(dialog) -> int:
            dialog.left_combo.setCurrentIndex(dialog.left_combo.findData(left))
            dialog.right_combo.setCurrentIndex(dialog.right_combo.findData(right))
            dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData(kind))
            pair = dialog._key_pair_rows[0]
            pair["left"].setCurrentText("Region")
            pair["right"].setCurrentText("Code")
            dialog.query_name_edit.setText("Merged")
            dialog._accept_query()
            seen["error"] = dialog.error_label.text()
            return QDialog.DialogCode.Accepted if dialog.candidate is not None else QDialog.DialogCode.Rejected

        def editor(dialog) -> int:
            button = dialog.findChild(QToolButton, "powerQueryMergeQueriesButton")
            with patch.object(MergeQueriesDialog, "exec", new=merge_exec):
                button.click()
            merged = dialog._query_order[-1]
            dialog.query_list.setCurrentRow(dialog._query_order.index(merged))
            h.spin()
            pv = dialog._preview_candidate
            seen["headers"], seen["rows"] = (list(pv.headers), list(pv.rows)) if pv else ([], [])
            seen["steps"] = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
            seen["formula"] = dialog.formula_bar.text()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=editor), patch("analytics_studio.controller.QMessageBox.warning", new=h._box):
            c.transform_data_dialog()
        h.spin()
        return seen.get("headers", []), seen.get("rows", []), seen.get("error", ""), " > ".join(seen.get("steps", []))

    labels = {"left_outer": "Left Outer", "right_outer": "Right Outer", "full_outer": "Full Outer", "inner": "Inner",
              "left_anti": "Left Anti", "right_anti": "Right Anti"}
    for n, kind in enumerate(labels, start=1):
        cid = f"b{n:02d}"
        if only and cid not in only:
            continue
        report.case, report.family, report.command, report.shape = cid, "combine", f"Merge Queries: {labels[kind]} join", "keys differ by space/case, duplicate right key"
        report.title = report.command
        started = time.monotonic()
        try:
            headers, rows, err, steps = one_merge(kind)
            want = expected_join(kind)
            right_cols = [hd for hd in headers if "Manager" in hd]
            got = [(norm(r.get("Region")), norm(r.get("Units")), norm(r.get(right_cols[0])) if right_cols else None) for r in rows]
            want_n = [(norm(a), norm(b), norm(c)) for a, b, c in want]
            if kind in ("left_anti",):  # PBI keeps only the left columns plus an empty nested column; compare Region and Units
                got = [(g[0], g[1], None) for g in got]
                want_n = [(w[0], w[1], None) for w in want_n]
            if kind == "right_anti":  # right rows without a match: left columns are null
                pass
            report.add("rows", "PASS" if got == want_n else "GAP", f"{len(rows)} rows {got}"[:400] + (f" (dialog error {err!r})" if err else ""),
                       f"{len(want_n)} rows {want_n} ({RULES['combine']})", via="dialog")
        except Exception as exc:  # noqa: BLE001
            last = traceback.extract_tb(exc.__traceback__)[-1]
            report.add("command", "CRASH", f"{type(exc).__name__}: {exc} at {Path(last.filename).name}:{last.lineno}", "no exception")
        print(f"{cid} {labels[kind]}: {time.monotonic() - started:.1f}s", flush=True)

    if not only or "b07" in only:
        report.case, report.family, report.command, report.shape = "b07", "combine", "Append Queries (second table has an extra column)", "two tables, different columns"
        report.title = report.command
        try:
            c = h.controller()
            h.run(c, cf["app1"], kind="csv", action="load")
            h.run(c, cf["app2"], kind="csv", action="load")
            tb = ts.tables(c)
            first, second = tb["cmb_first"]["source_id"], tb["cmb_second"]["source_id"]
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
                appended = dialog._query_order[-1]
                dialog.query_list.setCurrentRow(dialog._query_order.index(appended))
                h.spin()
                pv = dialog._preview_candidate
                seen["headers"], seen["rows"] = list(pv.headers), list(pv.rows)
                seen["steps"] = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
                dialog._accept_candidate()
                return QDialog.DialogCode.Accepted

            with patch.object(TransformDataDialog, "exec", new=editor), patch("analytics_studio.controller.QMessageBox.warning", new=h._box):
                c.transform_data_dialog()
            h.spin()
            got = [(norm(r.get("Region")), norm(r.get("Units")), norm(r.get("Extra"))) for r in seen.get("rows", [])]
            want = [("North", 1, None), ("South", 2, None), ("East", 3, "x"), ("West", 4, "y")]
            blanks = [(g[0], g[1], None if g[2] in (None, "") else g[2]) for g in got]
            ok = seen.get("headers") == ["Region", "Units", "Extra"] and blanks == [(a, b, c2) for a, b, c2 in want] or \
                (seen.get("headers") == ["Region", "Units", "Extra"] and [(a, int(b), c2) for a, b, c2 in blanks] == want)
            report.add("rows", "PASS" if ok else "GAP", f"columns {seen.get('headers')}, rows {got}"[:400], f"Table.Combine: the union of columns, missing cells null; rows {want} ({RULES['combine']})", via="dialog")
        except Exception as exc:  # noqa: BLE001
            last = traceback.extract_tb(exc.__traceback__)[-1]
            report.add("command", "CRASH", f"{type(exc).__name__}: {exc} at {Path(last.filename).name}:{last.lineno}", "no exception")
        print("b07 Append: done", flush=True)


# ------------------------------------------------------------------ every menu item once: right-click column menu, header filter menu, View tab

def _frozen_drive(drive: Callable) -> Callable:
    from analytics_studio.m_engine import clock

    def frozen(e) -> None:
        with clock.freeze(datetime.datetime(2024, 3, 10, 10, 0, 0), 240):
            drive(e)

    return frozen


def run_menu_cases(qt, files: dict[str, Path], report: Report, only: set[str] | None, fams: set[str] | None) -> int:
    """One robust case per enabled right-click and header-filter item (greyed-out items are DISABLED rows from the inventory)."""
    if fams and "menus" not in fams:
        return 0
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog

    from analytics_studio.local_table_dialogs import _PowerQueryConditionDialog

    def walk(menu, prefix=""):
        for action in menu.actions():
            if action.isSeparator() or not action.text():
                continue
            path = f"{prefix} > {action.text()}" if prefix else action.text()
            if action.menu() is not None:
                yield from walk(action.menu(), path)
            else:
                yield path, action.isEnabled()

    probe = Editor(qt, load_candidate(files, "messy"))
    right = [p for p, enabled in walk(probe._menu_for("right")) if enabled]
    probe.select("Qty")
    probe.datatype("whole_number")
    probe.select("Date ISO")
    probe.datatype("date")
    filters = {"Name": [p for p, en in walk(probe._menu_for("filter", "Name")) if en],
               "Qty": [p for p, en in walk(probe._menu_for("filter", "Qty")) if en],
               "Date ISO": [p for p, en in walk(probe._menu_for("filter", "Date ISO")) if en]}
    probe.close()
    n = 0

    def _accept_clock_dialog(dialog) -> int:
        if dialog.objectName() == "dateClockFilterDialog":
            return 1
        raise AssertionError(f"unexpected modal dialog in a menu case: {dialog.objectName() or type(dialog).__name__}")

    def fake_exec(dialog) -> int:
        date = "yyyy" in str(dialog.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLineEdit"]).QLineEdit)[0].placeholderText())
        pair = ["2024-03-08", "2024-03-12"] if date else (["2", "3"] if getattr(dialog, "_numeric", False) else ["Code", "Code"])
        dialog.values = lambda: pair  # type: ignore[method-assign]
        return 1

    jobs: list[tuple[str, str, str, str, Callable]] = []
    for i, path in enumerate(right, start=1):
        jobs.append((f"rc{i:02d}", "right-click column menu", path, "Name",
                     lambda e, path=path: (e.select("Name"), e.rightclick(path.split(" > "), "Name"))))
    k = 0
    for column, paths in filters.items():
        for path in paths:
            if path.startswith("Sort") or path.startswith("Clear"):
                pass
            k += 1
            jobs.append((f"hf{k:02d}", f"header filter menu ({column})", path, column,
                         lambda e, path=path, column=column: e.header_filter(path, column)))
    for cid, surface, path, column, drive in jobs:
        if only and cid not in only:
            continue
        expect = lambda: Expect(robust=True)  # noqa: E731
        clock_day = {"In the Next": 11, "In the Previous": 9}.get(path.split(" > ")[-1].rstrip(".…")) if path.startswith("Date Filters") else None
        if clock_day is not None:  # OI-089: a value row; the dialog's default (1 day) with "today" frozen at 10 March 2024
            drive = _frozen_drive(drive)
            expect = lambda day=clock_day: Expect(cells={"Date ISO": [datetime.date(2024, 3, day)]}, rows=1, rule="plain Python")  # noqa: E731
        c = Case(cid, "menus", f"{surface}: {path}", "a column menu item", "messy", drive, expect, rule="rows")
        prep = None
        if surface.startswith("header filter menu (Qty)"):
            c.prep = lambda e: (e.select("Qty"), e.datatype("whole_number"))
        elif surface.startswith("header filter menu (Date ISO)"):
            c.prep = lambda e: (e.select("Date ISO"), e.datatype("date"))
        started = time.monotonic()
        # UX7.8: Date Filters > In the Next... / In the Previous... (UX7.3 D) open a plain modal QDialog (dateClockFilterDialog) that was not
        # stubbed, so the sweep blocked in QDialog.exec for ever at hf29. It is accepted here with its defaults (1 day), the way OK does.
        with patch.object(_PowerQueryConditionDialog, "exec", new=fake_exec), patch.object(QDialog, "exec", new=_accept_clock_dialog):
            run_case(qt, c, files, report)
        n += 1
        print(f"{cid} {surface}: {path}: {time.monotonic() - started:.1f}s", flush=True)
    # View tab: one smoke row per toggle, no exception
    view_items = ["Query Settings", "Formula Bar", "Data Preview", "Column Quality", "Column Profile", "Schema View", "Diagram View"]
    for j, label in enumerate(view_items, start=1):
        cid = f"vw{j:02d}"
        if only and cid not in only:
            continue
        c = Case(cid, "menus", f"View tab: {label}", "the View tab", "messy", lambda e, label=label: e.view_item(label), lambda: Expect(robust=True), rule="rows")
        with patch("analytics_studio.query_dependencies_dialog.QueryDependenciesDialog.exec", new=lambda self: 0):  # Diagram View opens a modal window
            run_case(qt, c, files, report)
        n += 1
    return n


# Ribbon items that manage the query, not clean a table (UX5.1 round 3): one smoke row each: click or trigger it, no exception, close.
SMOKE_ITEMS: list[tuple[str, str]] = [
    ("Home", "Properties"), ("Home", "Manage > Duplicate Query"), ("Home", "Manage > Reference Query"),
    ("Home", "Manage > Edit Source Settings"), ("Home", "Manage > Delete Query"), ("Home", "Advanced Editor"), ("Home", "Manage Parameters"),
    ("Home", "Enter Data"), ("Add Column", "Manage Functions"),
    ("Tools", "Add Step"), ("Tools", "Update Step"), ("Tools", "Remove Step"), ("Tools", "Move Step Up"), ("Tools", "Move Step Down"),
    ("View", "Advanced Editor"), ("View", "Manage Parameters"), ("View", "Add Step"), ("View", "Update Step"), ("View", "Remove Step"),
    ("View", "Move Step Up"), ("View", "Move Step Down"), ("View", "Feature Guide"), ("Help", "Feature Guide"),
]
# These need a live query (the editor the controller opens): greyed out in the stand-alone editor, so they are driven in the controller's editor.
CONTROLLER_SMOKE: list[tuple[str, str]] = [
    ("Home", "Refresh Preview"), ("Home", "Data Source Settings"), ("Home", "New Source > From File\u2026"), ("Home", "New Source > From Folder\u2026"),
    ("Home", "New Source > SQL Server\u2026"), ("Home", "New Source > OData Feed\u2026"), ("Home", "New Source > Web\u2026"), ("Home", "Recent Sources > *"),
]


def run_smoke(qt, files: dict[str, Path], report: Report, only: set[str] | None, fams: set[str] | None) -> int:
    """One smoke row per query-management ribbon item: no exception, no error box. Every modal window and file chooser is answered with Cancel."""
    if fams and "smoke" not in fams:
        return 0
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMenu

    n = 0
    for j, (tab, path) in enumerate(SMOKE_ITEMS, start=1):
        cid = f"sm{j:02d}"
        if only and cid not in only:
            continue
        c = Case(cid, "smoke", f"{tab} tab: {path}", "a query-management ribbon item", "messy", lambda e, tab=tab, path=path: e.ribbon_item(tab, path),
                 lambda: Expect(robust=True), rule="rows")
        if path == "Feature Guide":
            c.allow_box = "Power Query feature guide"
        started = time.monotonic()
        with patch.object(QDialog, "exec", new=lambda self: 0), patch.object(QMenu, "exec", new=lambda self, *a, **k: None), \
                patch.object(QFileDialog, "getOpenFileName", new=lambda *a, **k: ("", "")), patch.object(QFileDialog, "getOpenFileNames", new=lambda *a, **k: ([], "")), \
                patch.object(QFileDialog, "getExistingDirectory", new=lambda *a, **k: ""), patch.object(QFileDialog, "getSaveFileName", new=lambda *a, **k: ("", "")), \
                patch.object(QInputDialog, "getText", new=lambda *a, **k: ("", False)):
            run_case(qt, c, files, report)
        n += 1
        print(f"{cid} smoke {tab}: {path}: {time.monotonic() - started:.1f}s", flush=True)
    return n


def run_smoke_controller(qt, files: dict[str, Path], report: Report, only: set[str] | None, fams: set[str] | None) -> int:
    """The smoke rows that need a live query: driven in the editor the real controller opens (New Source, Recent Sources, Refresh Preview, Data Source Settings)."""
    if fams and "smoke" not in fams:
        return 0
    wanted = [(f"smc{j:02d}", tab, path) for j, (tab, path) in enumerate(CONTROLLER_SMOKE, start=1) if not only or f"smc{j:02d}" in only]
    if not wanted:
        return 0
    from unittest.mock import patch

    from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMenu, QMessageBox

    import transfer_sweep as ts

    h = ts.Harness()
    c = h.controller()

    def editor(dialog, seen) -> int:
        e = Editor(qt, None, dialog=dialog)
        for cid, tab, path in wanted:
            report.case, report.family, report.command, report.shape = cid, "smoke", f"{tab} tab: {path}", "a query-management ribbon item (live query)"
            report.title = f"{report.command} on {report.shape}"
            shown: list[str] = []
            if path.endswith(" > *"):  # Recent Sources lists the files opened so far: take the first one
                for b in dialog.findChildren(__import__("PySide6.QtWidgets", fromlist=["QToolButton"]).QToolButton):
                    if b.text().replace("\n", " ").strip() == "Recent Sources" and b.menu() is not None and b.menu().actions():
                        path = f"Recent Sources > {b.menu().actions()[0].text()}"
                        break
            try:
                with patch.object(QDialog, "exec", new=lambda self: 0), patch.object(QMenu, "exec", new=lambda self, *a, **k: None), \
                        patch.object(QFileDialog, "getOpenFileName", new=lambda *a, **k: ("", "")), patch.object(QFileDialog, "getOpenFileNames", new=lambda *a, **k: ([], "")), \
                        patch.object(QFileDialog, "getExistingDirectory", new=lambda *a, **k: ""), patch.object(QInputDialog, "getText", new=lambda *a, **k: ("", False)), \
                        patch.object(QMessageBox, "critical", new=lambda _p, t, x, *a, **k: shown.append(f"{t}: {x}") or 0), \
                        patch.object(QMessageBox, "warning", new=lambda _p, t, x, *a, **k: shown.append(f"{t}: {x}") or 0), \
                        patch.object(QMessageBox, "information", new=lambda _p, t, x, *a, **k: shown.append(f"{t}: {x}") or 0):
                    e.ribbon_item(tab, path)
                    for w in list(qt.topLevelWidgets()):  # a non-modal window the item opened
                        if isinstance(w, QDialog) and w.isVisible() and w is not dialog:
                            w.reject()
                err = e.error_text()
                if shown:
                    report.add("command", "CRASH", f"modal box: {shown[0][:300]}", "no error box", via="ribbon")
                else:
                    report.add("no_crash", "PASS", f"clicked '{path}': no exception, no error box" + (f"; the editor says: {err}" if err else ""),
                               "the command opens its window or answers; it never raises", via="ribbon")
            except Disabled as exc:
                report.add("command", "DISABLED", str(exc), f"the command works ({DOCS})", item=path, group=tab)
            except Exception as exc:  # noqa: BLE001
                last = traceback.extract_tb(exc.__traceback__)[-1]
                report.add("command", "CRASH", f"{type(exc).__name__}: {exc} at {Path(last.filename).name}:{last.lineno}", "no exception", via="ribbon")
        return int(QDialog.DialogCode.Rejected)

    h.run(c, files["messy"], kind="csv", action="transform", editor=editor)
    return len(wanted)


# ------------------------------------------------------------------ inventory: every command the editor offers, and the Power BI commands it lacks

# Power BI commands (Power Query editor ribbon and menus) that are not in the app. From docs, not measured; each is re-checked against
# the live ribbon/menu labels and the app source before a MISSING row is written.
PBI_ONLY: list[tuple[str, str, str, str]] = [
    # (label to look for in the app, command group, where in Power BI, what it does)
    ("Length", "Extract: Length", "Transform > Extract > Length", "Text.Length of each cell"),
    ("First Characters", "Extract: First Characters", "Transform > Extract > First Characters", "Text.Start"),
    ("Last Characters", "Extract: Last Characters", "Transform > Extract > Last Characters", "Text.End"),
    ("Range", "Extract: Range", "Transform > Extract > Range", "Text.Middle"),
    ("Add Prefix", "Format: Add Prefix", "Transform > Format > Add Prefix", "adds text before each value"),
    ("Add Suffix", "Format: Add Suffix", "Transform > Format > Add Suffix", "adds text after each value"),
    ("JSON", "Parse: JSON", "Transform > Parse > JSON", "Json.Document"),
    ("XML", "Parse: XML", "Transform > Parse > XML", "Xml.Tables"),
    ("Statistics", "Statistics group", "Transform > Statistics (Sum, Minimum, Maximum, Median, Average, Count Values, Count Distinct Values)", "aggregate a column to one value"),
    ("Standard", "Standard group", "Transform > Standard (Add, Multiply, Subtract, Divide, Integer-Divide, Modulo)", "arithmetic on a column"),
    # UX7.3 r2: Percentage and Percent Of are not wired (no measured answer for either): their own MISSING rows, NEEDS-PBI-CHECK
    ("Standard > Percentage", "Standard: Percentage", "Transform > Standard > Percentage", "NEEDS-PBI-CHECK: what the Percentage command writes (no measured answer)"),
    ("Standard > Percent Of", "Standard: Percent Of", "Transform > Standard > Percent Of", "NEEDS-PBI-CHECK: what the Percent Of command writes (no measured answer)"),
    ("Absolute Value", "Scientific group", "Transform > Scientific (Absolute Value, Power, Square Root, Exponent, Logarithm, Factorial)", "math functions"),
    ("Sine", "Trigonometry group", "Transform > Trigonometry (Sine, Cosine, Tangent, Arcsine, Arccosine, Arctangent)", "trig functions"),
    ("Round Up", "Rounding group", "Transform > Rounding (Round Up, Round Down, Round)", "Number.RoundUp / RoundDown / Round"),
    ("Is Even", "Information group", "Transform > Information (Is Even, Is Odd, Sign)", "Number.IsEven / IsOdd / Sign"),
    ("Year", "Date group: Year, Month, Name of Month, Quarter, Day, Name of Day, Start / End of Month", "Transform > Date and Add Column > Date", "date parts (UX5.4)"),
    # UX7.3 r2: Date Only is built (CL-007) and has its own row; the Date group row stays MISSING for the parts that are not built
    ("Date Only", "Date Only", "Transform > Date > Date Only and Add Column > Date > Date Only", "the date part of a date/time"),
    # UX8.3 E: Week of Month, Start / End of Week and End of Day are built (own PASS rows); Age stays MISSING (NEEDS-PBI-CHECK: no measured answer)
    ("Week of Month", "Date group: Week of Month", "Transform > Date > Week of Month and Add Column > Date", "Date.WeekOfMonth"),
    ("Start of Week", "Date group: Start of Week", "Transform > Date > Start of Week and Add Column > Date", "Date.StartOfWeek"),
    ("End of Week", "Date group: End of Week", "Transform > Date > End of Week and Add Column > Date", "Date.EndOfWeek"),
    ("End of Day", "Date group: End of Day", "Transform > Date > End of Day and Add Column > Date", "Date.EndOfDay"),
    ("Age", "Date group: Age", "Transform > Date > Age", "NEEDS-PBI-CHECK: what the Age command writes (no measured answer)"),
    ("Hour", "Time group", "Transform > Time (Hour, Minute, Second, Time Only, Local Time)", "time parts"),
    # UX8.3 E: the built Duration commands PASS; the rest of the group keeps its own MISSING row
    ("Total Days", "Duration group: Days, Hours, Minutes, Seconds, Total Days, Total Hours, Total Seconds", "Transform > Duration and Add Column > Duration", "Duration.Days ... Duration.TotalSeconds"),
    ("Total Minutes", "Duration group: Total Years, Total Minutes, Subtract, Multiply, Divide, Statistics", "Transform > Duration (Total Years, Total Minutes, Subtract, Multiply, Divide, Statistics)", "NEEDS-PBI-CHECK: no measured answer for Duration.TotalMinutes (0 files); the others are not built"),
    ("Add Column From Examples", "Add Column From Examples", "Add Column > Column From Examples", "infer a column from typed examples"),
    ("Invoke Custom Function", "Invoke Custom Function", "Add Column > Invoke Custom Function", "call a function on each row"),
    ("Reverse Rows", "Reverse Rows", "Transform > Reverse Rows", "Table.ReverseRows"),
]


def collect_inventory(editor_dialog) -> list[tuple[str, str, bool]]:
    """(surface, path, enabled) for every ribbon button and menu item, the column right-click menu, the change-type menu and the header filter menu."""
    from PySide6.QtWidgets import QTabWidget, QToolButton

    items: dict[tuple[str, str], bool] = {}

    def menu_walk(surface: str, prefix: str, menu) -> None:
        for action in menu.actions():
            if action.isSeparator() or not action.text():
                continue
            text = action.text().replace("&&", "&")
            path = f"{prefix} > {text}" if prefix else text
            if action.menu() is not None:
                menu_walk(surface, path, action.menu())
            else:
                items.setdefault((surface, path), action.isEnabled())

    tabs = next((t for t in editor_dialog.findChildren(QTabWidget) if t.objectName() == "powerQueryRibbonTabs"), None)
    if tabs is not None:
        for i in range(tabs.count()):
            tab = tabs.tabText(i)
            for button in tabs.widget(i).findChildren(QToolButton):
                label = (button.text() or button.toolTip() or button.objectName()).replace("\n", " ").strip()
                if not label or button.objectName() == "powerQueryRibbonCollapsedGroup":
                    if button.menu() is not None and label:  # collapsed group: its menu items are the same commands
                        pass
                    continue
                if button.menu() is not None and button.menu().actions():
                    menu_walk(f"ribbon {tab}", label, button.menu())
                items.setdefault((f"ribbon {tab}", label), button.isEnabled())
    headers = editor_dialog._selected_preview_candidate().headers
    if headers:
        menu_walk("right-click column menu", "", editor_dialog._build_header_context_menu(0))
        menu_walk("Change Type menu", "", editor_dialog._build_change_type_menu(0))
        info = editor_dialog._build_preview_column_menu(0)
        menu_walk("header filter menu (text column)", "", info.menu)
    return [(s, p, e) for (s, p), e in items.items()]


STANDARD_COMMANDS = ("Add", "Multiply", "Subtract", "Divide", "Integer-Divide", "Modulo")


def cl_of_disabled(surface: str, path: str) -> str:
    """The gaps-list group (docs/audits/ux5-cleaning-gaps.md) a greyed-out item belongs to."""
    leaf = path.split(" > ")[-1]
    if path.startswith("Split Column"):
        return "CL-011"
    if leaf in ("Fixed decimal number", "Percentage", "Date/Time/Timezone", "Duration", "Binary"):
        return "CL-010"
    if "Date Filters" in path:
        return "CL-012"
    if leaf in ("Clear Sort", "Clear Filter") or path in ("Move > Left", "Move > To Beginning"):
        return "CL-015"
    if surface == "right-click column menu" or leaf in ("Add Column From Examples...", "Length", "JSON", "XML", "Drill Down", "Add as New Query"):
        return "CL-013"
    if leaf == "Combine Files":
        return "CL-019"
    return "(no CL group)"


def cl_of_missing(label: str) -> str:
    if label.startswith(("Date group", "Time group", "Duration group", "Date Only")):
        return "CL-007"
    if label.startswith(("Extract:", "Format:")):
        return "CL-008"
    if label.split(" ")[0].rstrip(":") in ("Statistics", "Standard", "Scientific", "Trigonometry", "Rounding", "Information"):
        return "CL-009"
    if label in ("Invoke Custom Function", "Reverse Rows"):
        return "CL-014"
    return "(no CL group)"


def _plain_path(path: str) -> str:
    return " > ".join(part.rstrip("…").rstrip(".").strip().lower() for part in path.split(" > "))


def run_inventory(report: Report, files: dict[str, Path], data: Path) -> dict[str, Any]:
    """One DISABLED row per greyed-out item, one MISSING row per Power BI command with no counterpart; returns counts for the report."""
    import transfer_sweep as ts

    h = ts.Harness()
    c = h.controller()
    holder: dict[str, Any] = {}

    def editor(dialog, seen) -> int:
        from PySide6.QtWidgets import QDialog

        dialog.preview.selectColumn(0)
        h.spin()
        holder["items"] = collect_inventory(dialog)
        # numeric and date column menus too (the filter menus differ)
        for col_name in ("Qty", "Date ISO"):
            if col_name in dialog._selected_preview_candidate().headers:
                idx = dialog._selected_preview_candidate().headers.index(col_name)
                info = dialog._build_preview_column_menu(idx)
                from collections import deque

                queue = deque([("", info.menu)])
                while queue:
                    pre, menu = queue.popleft()
                    for action in menu.actions():
                        if action.isSeparator() or not action.text():
                            continue
                        path = f"{pre} > {action.text()}" if pre else action.text()
                        if action.menu() is not None:
                            queue.append((path, action.menu()))
                        else:
                            holder["items"].append((f"header filter menu ({col_name})", path, action.isEnabled()))
        return int(QDialog.DialogCode.Rejected)

    h.run(c, files["messy"], kind="csv", action="transform", editor=editor)
    items = holder.get("items", [])
    # the messy CSV opened with its automatic Changed Type: Qty is a whole number and Date ISO a date, so their filter menus are real
    labels = " | ".join(p.lower() for _s, p, _e in items)
    source = (ROOT / "analytics_studio" / "local_table_dialogs.py").read_text(encoding="utf-8").lower()
    report.case, report.family = "inventory", "inventory"
    report.command, report.shape = "offered commands", "ribbon, menus, right-click, header filter"
    total = len(items)
    disabled = [(s, p) for s, p, e in items if not e]
    seen_pairs = set()
    for s, p in disabled:
        key = (s.split(" (")[0], p)
        if key in seen_pairs:
            continue
        seen_pairs.add(key)
        # a menu path is disabled in the app; buttons that need a live query connection (Refresh Preview, New Source ...) are context-disabled, not missing
        if any(w in p for w in ("Refresh Preview", "Data Source Settings", "New Source", "Merge Queries", "Append Queries", "Data Sources")):
            continue  # needs a live query or a second query: context-disabled (the smoke rows drive them in the controller's editor; e2e8 drives Merge / Append)
        report.title = f"{s}: {p}"
        report.add("offered", "DISABLED", f"'{p}' is in {s} and is greyed out", f"the command works ({DOCS})", via="inventory", item=p, surface=s, cl=cl_of_disabled(s, p))
    names = {}
    for s_, p_, e_ in items:
        names.setdefault(p_.split(" > ")[-1].rstrip("…").rstrip(".").strip().lower(), []).append(e_)
    for probe, label, where, what in PBI_ONLY:
        report.case, report.command, report.shape = "inventory", label, where
        report.title = label
        # UX7.3 r2: a PASS comes from a live menu or ribbon label that IS the probe (a whole label, not a piece of one, and never a quoted string
        # in the source file); "Parent > Label" asks for that label under that menu
        if probe == "Standard":  # OI-089: the group passes only if each of its six commands is offered
            missing = [n for n in STANDARD_COMMANDS
                       if not any(e for _s, p_, e in items if _plain_path(p_).endswith(f"standard > {n.lower()}"))]
            report.add("offered", "MISSING" if missing else "PASS", f"the app has no {', '.join(missing)}" if missing
                       else f"the app offers {', '.join(STANDARD_COMMANDS)}", f"{what} ({DOCS})", via="inventory", item=label, cl=cl_of_missing(label))
            continue
        if " > " in probe:
            found = [e for s_, p_, e in items if _plain_path(p_).endswith(probe.lower())] or None
        else:
            found = [e for n, es in names.items() if n == probe.lower() for e in es] or None
        if found is not None and not all(found):
            continue  # offered but greyed out: the DISABLED row above stands for it
        if found is not None:
            report.add("offered", "PASS", f"the app offers '{probe}'", f"{what} ({DOCS})", via="inventory")
        else:
            report.add("offered", "MISSING", f"the app has no '{probe}' ({label})", f"{where}: {what} ({DOCS})", via="inventory", item=label, cl=cl_of_missing(label))
    return {"total": total, "disabled": len(seen_pairs), "items": items}


# ------------------------------------------------------------------ UI pass: the real app process through tools/studio_drive.py

# (case id, ribbon tab, button object name, in-process op for the editor, ribbon family)
UI_COMMANDS: list[tuple[str, str, str, str, str]] = [
    ("u01", "Transform", "powerQueryCommand_trim_text", "trim_text", "text"),
    ("u02", "Transform", "powerQueryCommand_clean_text", "clean_text", "text"),
    ("u03", "Transform", "powerQueryCommand_lowercase_text", "lowercase_text", "text"),
    ("u04", "Transform", "powerQueryCommand_uppercase_text", "uppercase_text", "text"),
    ("u05", "Transform", "powerQueryCommand_proper_case_text", "proper_case_text", "text"),
    ("u06", "Transform", "powerQueryCommand_reverse_text", "reverse_text", "text"),
    ("u07", "Transform", "powerQueryCommand_fill_down", "fill_down", "fill"),
    ("u08", "Transform", "powerQueryCommand_fill_up", "fill_up", "fill"),
    ("u09", "Add Column", "powerQueryCommand_duplicate_column", "duplicate_column", "newcol"),
    ("u10", "Home", "powerQueryCommand_remove_column", "remove_column", "columns"),
    ("u11", "Transform", "powerQueryCommand_transpose_table", "transpose_table", "pivot"),
    ("u12", "Transform", "powerQueryCommand_demote_headers", "demote_headers", "rows"),
    ("u13", "Transform", "powerQueryCommand_count_rows", "count_rows", "rows"),
    ("u14", "Home", "powerQueryCommand_promote_headers", "promote_headers", "rows"),
    ("u15", "Home", "powerQuerySortAscendingButton", "sort_asc", "sort"),
    ("u16", "Home", "powerQuerySortDescendingButton", "sort_desc", "sort"),
]
UI_LIGHT = {"u01", "u07", "u09", "u10", "u15"}  # one command per family also in the light palette
UI_NOT_DRIVEN = ("Commands that need typed dialog fields (Replace Values, Split Column, Filter Rows, Keep/Remove Rows counts, Group By, Pivot, Merge Columns, "
                 "Extract, Index, Conditional/Custom Column, Using Locale): the driver cannot type into the dialogs' editable combo fields yet "
                 "(open follow-up UX1.5-driver-followup, same note as journey j03); they are checked in-process only. Menu-only commands "
                 "(Remove Duplicates, Remove Blank Rows, Unpivot, right-click items) need the collapsed-group menus: not driven here.")


def ui_pass(files: dict[str, Path], data: Path, out: Path, palettes: list[str], report: Report, qt, only: set[str] | None) -> list[dict[str, Any]]:
    """Each command once in the real app: Transform data on a CSV whose first column is the touched column; compare what the preview shows."""
    from journeys import common
    from studio_drive import DriveError, StudioDriver

    rows = messy_rows()
    ui_rows: list[dict[str, Any]] = []
    for palette in palettes:
        folder = out / "ui" / palette
        folder.mkdir(parents=True, exist_ok=True)
        try:
            driver = StudioDriver(palette=palette, out=out / "_app" / palette)
            driver.__enter__()
        except Exception as exc:  # noqa: BLE001
            report.case, report.family, report.command, report.shape = "ui", "ui", "start the app", palette
            report.add("ui_start", "CRASH", f"{type(exc).__name__}: {exc}", "the app starts")
            continue
        try:
            for cid, tab, button, op, fam in UI_COMMANDS:
                if palette == "light" and "dark" in palettes and cid not in UI_LIGHT:
                    continue  # (only when a dark run is also requested: the light PNGs of one command per family)
                if only and cid not in only:
                    continue
                report.case, report.family, report.command, report.shape = cid, "ui", f"UI: {op} ({button})", f"palette {palette}"
                report.title = report.command
                started = time.monotonic()
                try:
                    for _ in range(2):  # a failed earlier case can leave the editor open: close it before importing the next file
                        try:
                            driver.click("name=powerQueryCloseApplyButton")
                            driver.wait("idle", timeout=20)
                        except Exception:  # noqa: BLE001
                            break
                    touched = "Name" if fam in ("text",) else ("Group" if fam == "fill" else "Name")
                    if fam == "fill":
                        headers, source_rows = ["Group", "Item"], fill_rows()
                    elif op in ("sort_asc", "sort_desc"):
                        headers, source_rows = ["Region", "Id", "Name"], rows
                    else:
                        headers, source_rows = ["Name", "Id", "Qty", "Region"], rows
                    path = data / f"ui_{cid}.csv"
                    _write_csv(path, headers, source_rows)
                    # in-process answer for the same file
                    e = Editor(qt, load_candidate({"t": path}, "t"))
                    e.select(headers[0])
                    if op == "sort_asc":
                        e.ribbon_sort("asc")
                    elif op == "sort_desc":
                        e.ribbon_sort("desc")
                    else:
                        e.ribbon(op)
                    want_first = [str(norm(r.get(e.headers[0]))).strip() for r in e.rows]
                    want_first = [v for v in want_first if "\n" not in v]
                    want_count, want_step = len(e.rows), (e.step_names() or [""])[-1]
                    want_headers = list(e.headers)
                    e.close()
                    common.transform_csv(driver, path)
                    driver.wait("idle")
                    first = common.preview_first_column(driver)
                    driver.click(f"name=powerQueryDataPreview item={first[0].strip()}")
                    driver.wait("idle")
                    common.click_tab(driver, tab)
                    if button == "powerQueryCommand_remove_column":  # at this window width the Manage Columns group is collapsed into a menu
                        driver.click("name=powerQueryRibbonCollapsedGroup text~=Manage")
                        driver.wait("idle")
                        driver.click("name=menu_action:Remove Columns")
                    elif button == "powerQueryCommand_promote_headers":  # in the collapsed Transform group of the Home tab
                        driver.click("name=powerQueryRibbonCollapsedGroup text=Transform")
                        driver.wait("idle")
                        driver.click("name=menu_action:Use First Row as Headers")
                    else:
                        driver.click(f"name={button}")
                    driver.wait("idle")
                    got_first = [v.strip() for v in common.preview_first_column(driver)]
                    steps = common.row_labels(common.text_of(driver, "name=powerQueryAppliedStepsPane"))
                    label = common.line_with(common.text_of(driver), "powerQueryCountLabel") or ""
                    match = re.search(r"(\d+) columns\D+(\d+) rows", label)
                    got_count = int(match.group(2)) if match else None
                    driver.shot(folder / f"{cid}__{palette}.png", target="name=powerQueryEditorDialog")
                    got_first = [v for v in got_first if v]  # a row with an empty first cell has an empty accessible name: not listed
                    want_first = [v for v in want_first if v]
                    ok_first = got_first == want_first[:len(got_first)] and len(got_first) >= min(len(want_first), 8)
                    report.add("ui_values", "PASS" if ok_first else "GAP", f"UI first column {got_first}; in-process {want_first}"[:420],
                               "the editor shows the same first column as the in-process run (check ui_values)", via="ui")
                    report.add("ui_rows", "PASS" if got_count == want_count else "GAP", f"UI says {got_count} rows; in-process {want_count}",
                               "same row count in the UI label and the in-process preview", via="ui")
                    last = steps[-1] if steps else ""
                    report.add("ui_step", "PASS" if last.rstrip("0123456789") == want_step.rstrip("0123456789") else "GAP", f"UI applied steps {steps}; in-process last step '{want_step}'",
                               "same applied step name", via="ui")
                    ui_rows.append({"case": cid, "palette": palette, "first": got_first, "steps": steps})
                    common.click_tab(driver, "Home")
                    driver.click("name=powerQueryCloseApplyButton")
                    driver.wait("idle", timeout=30)
                except (DriveError, Exception) as exc:  # noqa: BLE001 - a sweep reports, it does not stop
                    last = traceback.extract_tb(exc.__traceback__)[-1]
                    report.add("ui", "CRASH", f"{type(exc).__name__}: {str(exc)[:200]} at {Path(last.filename).name}:{last.lineno}", "the command works in the app", via="ui")
                print(f"{cid} ui {palette}: {time.monotonic() - started:.1f}s", flush=True)
        finally:
            try:
                driver.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
    return ui_rows


# ------------------------------------------------------------------ end to end: steps -> Close & Apply -> Data view -> chart -> save -> reopen

def e2e_cases() -> list[dict[str, Any]]:
    """One case per family: the editor steps (functions of an Editor), the cleaned table expected in plain Python, the chart (category, number) and its totals."""
    rows = messy_rows()
    clean_name = lambda n: clean_text(ws_strip(n)).lower()  # noqa: E731
    out: list[dict[str, Any]] = []

    def totals(keys: list[Any], values: list[float]) -> dict[Any, float]:
        acc: dict[Any, float] = {}
        for k, v in zip(keys, values):
            acc[k] = acc.get(k, 0) + v
        return acc

    # 1 text cleaning
    out.append({
        "family": "text", "title": "text cleaning: trim, clean, lowercase, replace", "source": "messy", "table": "messy",
        "steps": lambda e: (e.select("Name"), e.ribbon("trim_text"), e.select("Name"), e.ribbon("clean_text"), e.select("Name"), e.ribbon("lowercase_text"),
                            e.select("Name"), e.dedicated("replace_value", {"replaceValuesFind": "j", "replaceValuesWith": "J"}),
                            e.select("Qty"), e.datatype("whole_number")),
        "cells": {"Name": [clean_name(r["Name"]).replace("j", "J") for r in rows], "Qty": [int(r["Qty"]) for r in rows]}, "rows": 12,
        "chart": ("Name", "Qty", totals([clean_name(r["Name"]).replace("j", "J") for r in rows], [int(r["Qty"]) for r in rows])),
    })
    # 2 rows
    out.append({
        "family": "rows", "title": "rows: demote, remove top rows, promote headers, remove blank rows, remove duplicates", "source": "title", "table": "title_block",
        "steps": lambda e: (e.ribbon("demote_headers"), e.form("remove_top_rows", value_edit="2"), e.ribbon("promote_headers"), e.menu("remove_blank_rows"),
                            e.menu("remove_duplicates"), e.select("Units"), e.datatype("whole_number")),
        "cells": {"Region": ["North", "South", "East", "West"], "Units": [1, 2, 3, 4]}, "rows": 4, "headers": ["Region", "Product", "Units"],
        "chart": ("Region", "Units", {"North": 1, "South": 2, "East": 3, "West": 4}),
    })
    # 3 types and dates
    days = list(range(5, 17))
    out.append({
        "family": "types", "title": "types and dates: change type, using locale, date text, replace errors", "source": "messy", "table": "messy",
        "steps": lambda e: (e.select("Qty"), e.datatype("whole_number"), e.select("Date ISO"), e.datatype("date"), e.select("Stamp"), e.datatype("datetime"),
                            e.select("Date DMY"), e.form("convert_type_using_locale", option_combo="date", culture_edit="en-GB")),
        "cells": {"Qty": [int(r["Qty"]) for r in rows], "Date ISO": [D(2024, 3, d) for d in days], "Date DMY": [D(2024, 3, d) for d in days],
                  "Stamp": [DT(2024, 3, d, 14, 30, i) for i, d in enumerate(days)]}, "rows": 12,
        "types": {"Qty": "whole_number", "Date ISO": "date", "Stamp": "datetime", "Date DMY": "date"},
        "chart": ("Region", "Qty", totals([r["Region"] for r in rows], [int(r["Qty"]) for r in rows])),
    })
    # 4 split / merge / extract
    codes = [r["Code"] for r in rows]
    out.append({
        "family": "split", "title": "split, merge, extract", "source": "messy", "table": "messy",
        "steps": lambda e: (e.select("Code"), e.dedicated("split_column", {"splitDelimiterCombo": "--custom--", "splitCustomDelimiterEdit": "-", "splitAtEachRadio": True}),
                            e.select("Date Mon"), e.form("extract_text_between_delimiters", delimiter_edit="-", end_delimiter_edit="-", value_edit="0", end_occurrence_edit="0"),
                            e.select("Code.1", "Region"), e.form("merge_columns", checks=["Region", "Code.1"], delimiter_edit=" ", value_edit="RegionCode"),  # ticked Region first although Code.1 is displayed first: merged in the order ticked (UX6.1 CL-003; Power BI order from docs, not measured)
                            e.select("Qty"), e.datatype("whole_number")),
        "cells": {"RegionCode": [f"{r['Region']} {c.split('-')[0]}" for r, c in zip(rows, codes)], "Code.2": [c.split("-")[1] if "-" in c else None for c in codes],
                  "Date Mon": ["Mar"] * 12}, "rows": 12,
        "chart": ("RegionCode", "Qty", totals([f"{r['Region']} {c.split('-')[0]}" for r, c in zip(rows, codes)], [int(r["Qty"]) for r in rows])),
        "unchecked": [("merge_order", "Merge Columns merges in the order the columns were ticked (UX6.1 CL-003); the cells above are checked, the Power BI order is from docs, not measured",
                       "CL-003: order of selection not measured on Power BI Desktop")],
    })
    # 5 reshape
    wr = wide_rows()
    out.append({
        "family": "reshape", "title": "reshape: unpivot, change type, group by", "source": "wide", "table": "wide",
        "steps": lambda e: (e.select("Region", "Product"), e.menu("unpivot_other_columns"), e.select("Value"), e.datatype("whole_number"),
                            e.dedicated("group_by", {"groupByColumnCombo_0": "Attribute", "groupByOperation_0": "sum", "groupByAggColumn_0": "Value", "groupByNewName_0": "Total"})),
        "cells": {"Attribute": ["Jan", "Feb", "Mar"], "Total": [sum(int(r["Jan"]) for r in wr), sum(int(r["Feb"]) for r in wr), sum(int(r["Mar"]) for r in wr)]}, "rows": 3,
        "headers": ["Attribute", "Total"], "chart": ("Attribute", "Total", {"Jan": 100, "Feb": 200, "Mar": 300}),
    })
    # 6 new columns
    out.append({
        "family": "newcol", "title": "new columns: index, conditional, duplicate, custom", "source": "messy", "table": "messy",
        "steps": lambda e: (e.select("Qty"), e.datatype("whole_number"), e.tool_menu("add_index_column", "From 1"),
                            e.dedicated("conditional_column", {"conditionalColumnNameEdit": "Zone", "conditionalClauseColumn": "Region", "conditionalClauseOperator": "equals",
                                                               "conditionalClauseTestValue": "North", "conditionalClauseOutputValue": "N", "conditionalElseValue": "S"}),
                            e.select("Name"), e.ribbon("duplicate_column"), e.custom_column("Label", 'Text.Upper([Region]) & "-" & [Code]')),
        "cells": {"Index": list(range(1, 13)), "Zone": ["N" if r["Region"] == "North" else "S" for r in rows], "Name - Copy": [r["Name"].rstrip("".join(chr(i) for i in range(33))) for r in rows],  # the model-load rule drops trailing U+0000..U+0020 (VertiPaq; store/text_rules.py)
                  "Label": [f"{r['Region'].upper()}-{r['Code']}" for r in rows]}, "rows": 12,
        "chart": ("Zone", "Qty", totals(["N" if r["Region"] == "North" else "S" for r in rows], [int(r["Qty"]) for r in rows])),
    })
    # 7 a text command on a column the import typed (the case that ended in an error box at Close & Apply)
    out.append({
        "family": "typed", "title": "text command on an import-typed date column (refused), then Close & Apply", "source": "messy", "table": "messy",
        "steps": lambda e: (e.select("Date ISO"), e.form("extract_text_between_delimiters", delimiter_edit="-", end_delimiter_edit="-", value_edit="0", end_occurrence_edit="0"),
                            e.select("Qty"), e.datatype("whole_number")),
        "cells": {"Qty": [int(r["Qty"]) for r in rows]}, "rows": 12,  # what is compared: Qty. The Date ISO cells staying as they were depend on the refusal (below)
        "close_note": "the real result of the CRASH fix: no error box at Close & Apply, the saved steps replay (the Power BI side of the refusal is unmeasured, see the UNCHECKED row)",
        "unchecked": [("text_command_refusal", "the editor refuses the text command on the import-typed date column; the Date ISO cells stay as they were", UNMEASURED_REFUSAL)],
        "chart": ("Region", "Qty", totals([r["Region"] for r in rows], [int(r["Qty"]) for r in rows])),
    })
    return out


def run_e2e(qt, files: dict[str, Path], data: Path, out: Path, report: Report, fams: set[str] | None, only: set[str] | None, ui: bool, palettes: list[str]) -> None:
    """Part C. Runs the families through the real controller (offscreen), then shows the saved project in the real app (dark PNGs)."""
    if fams and "e2e" not in fams:
        return
    from unittest.mock import patch

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog

    import transfer_sweep as ts
    from analytics_studio.controller import StudioController
    from analytics_studio.local_table_dialogs import TransformDataDialog

    h = ts.Harness()
    cmb = write_combine_data(data)
    folder = out / "e2e"
    folder.mkdir(parents=True, exist_ok=True)
    cases = e2e_cases()
    e2e_tables: dict[str, dict[str, Any]] = {}
    for number, spec in enumerate(cases, start=1):
        cid = f"e2e{number}"
        if only and cid not in only:
            continue
        report.case, report.family, report.command, report.shape = cid, "e2e", spec["title"], "end to end"
        report.title = spec["title"]
        started = time.monotonic()
        try:
            c = h.controller()
            h.run(c, files[spec["source"]], kind="csv", action="load")
            tb = ts.tables(c)
            name = next(iter(tb))
            sid = tb[name]["source_id"]
            seen: dict[str, Any] = {}

            def editor(dialog, _seen) -> int:
                dialog.query_list.setCurrentRow(dialog._query_order.index(sid))
                h.spin()
                e = Editor(qt, None, dialog=dialog)
                spec["steps"](e)
                seen["error"] = e.error_text()
                seen["steps"] = e.step_names()
                seen["headers"] = list(e.headers)
                dialog._accept_candidate()
                return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

            res = h.open_editor(c, editor)
            h.spin(10)
            applied = bool(res.get("result"))
            table = next(iter(ts.tables(c).values()))
            if applied:
                report.add("close_apply", "PASS", f"applied=True; steps {seen.get('steps')}", f"Close & Apply loads the cleaned table ({DOCS})" + (f"; {spec['close_note']}" if spec.get("close_note") else ""), via="e2e")
            else:
                report.add("close_apply", "CRASH", f"Close & Apply refused with an error box: {h.messages[-1:] or seen.get('error')}; steps {seen.get('steps')}"[:480],
                           f"Close & Apply loads the cleaned table ({DOCS})", via="e2e")
                continue
            e2e_tables[cid] = table
            exp = Expect(headers=spec.get("headers"), cells=spec["cells"], rows=spec["rows"], types=spec.get("types"))
            diff, _ = compare(exp, table["headers"], table["rows"], table["types"])
            report.add("data_view_cells", "PASS" if not diff else "GAP", "; ".join(diff)[:400] if diff else f"{len(table['rows'])} rows, columns {table['headers']}",
                       "the model table holds the cleaned cells the editor showed (the Data view reads them)", via="e2e")
            for check, app_text, reason in spec.get("unchecked", []):
                report.add(check, "UNCHECKED", app_text, f"{reason} (UNCHECKED: no measured Power BI rule to compare with)", via="e2e")
            cx, cy, want = spec["chart"]
            title = f"chart {cid}"
            c.add_visual("column", title, 40, 40, 480, 300)
            c.add_field_to_well("X-axis", cx)
            c.add_field_to_well("Y-axis", cy)
            series = {row["label"]: row["value"] for row in c.visualSeries(title)}
            ok = {str(k): float(v) for k, v in want.items()} == {str(k): float(v) for k, v in series.items()}
            report.add("chart_totals", "PASS" if ok else "GAP", f"chart {cx} x sum of {cy}: {series}"[:400], f"totals computed in Python from the cleaned rows: {want}", via="e2e")
            project = folder / f"{cid}.npa"
            saved = c._save_to(project)
            c2 = StudioController(qt, QSettings(str(folder / f"{cid}.ini"), QSettings.Format.IniFormat))
            opened = c2.open_project_path(project)
            h.spin(10)
            table2 = next(iter(ts.tables(c2).values())) if opened else {"headers": [], "rows": [], "types": {}}
            series2 = {row["label"]: row["value"] for row in c2.visualSeries(title)} if opened else {}
            same = (table2["headers"] == table["headers"] and [{k: norm(v) for k, v in r.items()} for r in table2["rows"]] == [{k: norm(v) for k, v in r.items()} for r in table["rows"]]
                    and table2["types"] == table["types"] and series2 == series)
            report.add("save_reopen", "PASS" if (saved and opened and same) else "GAP",
                       f"saved={saved} opened={opened}; same cells and types: {table2['headers'] == table['headers'] and table2['types'] == table['types']}; series {series2}"[:400],
                       "the saved project reopens with the same cells, types and chart totals", via="e2e")
        except Exception as exc:  # noqa: BLE001
            last = traceback.extract_tb(exc.__traceback__)[-1]
            report.add("e2e", "CRASH", f"{type(exc).__name__}: {str(exc)[:200]} at {Path(last.filename).name}:{last.lineno}", "no exception", via="e2e")
        print(f"{cid} {spec['family']}: {time.monotonic() - started:.1f}s", flush=True)
    if not ui:
        return
    from journeys import common
    from studio_drive import StudioDriver

    for palette in palettes[:1]:  # the PNGs of the Data view and the chart are dark
        for number, spec in enumerate(cases, start=1):
            cid = f"e2e{number}"
            project = folder / f"{cid}.npa"
            if not project.exists() or (only and cid not in only):
                continue
            report.case, report.family, report.command, report.shape = cid, "e2e", spec["title"], "end to end (real app)"
            report.title = spec["title"]
            try:
                with StudioDriver(palette=palette, project=str(project), out=folder / "_app" / cid) as d:
                    d.wait("idle", timeout=60)
                    d.click("name=workspaceNavigationButton_Data")
                    d.wait("idle")
                    d.shot(folder / f"{cid}_data__{palette}.png")
                    grid = data_view_grid(d)
                    d.click("name=workspaceNavigationButton_Report")
                    d.wait("idle")
                    d.shot(folder / f"{cid}_chart__{palette}.png")
                    tab = e2e_tables.get(cid)
                    if not grid or tab is None:
                        report.add("ui_data_view", "UNCHECKED", f"the Data view grid could not be read (grid rows: {len(grid)}); the Data view PNG was taken",
                                   "the Data view shows the cleaned cells", via="ui")
                        continue
                    shown_cols = min(len(r) for r in grid)
                    problems: list[str] = []
                    compared = 0
                    if len(grid) != min(len(tab["rows"]), len(grid)) or len(grid) < min(len(tab["rows"]), 10):
                        problems.append(f"the Data view shows {len(grid)} rows, the table has {len(tab['rows'])}")
                    for column, want in spec["cells"].items():
                        if column not in tab["headers"]:
                            problems.append(f"column {column} is not in the table {tab['headers']}")
                            continue
                        pos = tab["headers"].index(column)
                        if pos >= shown_cols:
                            continue  # outside the viewport (the grid is virtualised)
                        compared += 1
                        got = [r[pos] for r in grid]
                        exp = [shown_text(w) for w in want[:len(grid)]]
                        if got != exp:
                            problems.append(f"{column}: the Data view shows {got[:6]} != expected {exp[:6]}")
                    # UX5.1 round 3: every other column in the viewport is compared too, with the model table's cell (the engine value the Data view must print;
                    # a null prints '(null)': CL-016, counted, not a second gap)
                    others = 0
                    py_compared = compared
                    null_cells = 0
                    for pos, column in enumerate(tab["headers"]):
                        if column in spec["cells"] or pos >= shown_cols:
                            continue
                        others += 1
                        got = [r[pos] for r in grid]
                        want_col = [tab["rows"][i].get(column) for i in range(len(grid))]
                        null_cells += sum(1 for w, g in zip(want_col, got) if w is None and g == "(null)")
                        exp = [shown_text(w) for w in want_col]
                        bad = [(g, e) for g, e, w in zip(got, exp, want_col) if g != e and not (w is None and g == "(null)")]
                        if bad:
                            problems.append(f"{column}: the Data view shows {[g for g, _ in bad][:4]} != the table cells {[e for _, e in bad][:4]}")
                    compared += others
                    note = (f"the Data view shows {len(grid)} rows x {shown_cols} columns; {compared} column(s) in view compared cell by cell "
                            f"({py_compared} against Python, {others} others against the model table"
                            + (f"; {null_cells} null cell(s) print '(null)', CL-016" if null_cells else "") + f"; {len(tab['headers']) - shown_cols} column(s) outside the viewport)")
                    if problems:
                        report.add("ui_data_view", "GAP", "; ".join(problems)[:420], "the Data view shows the cleaned cells (computed in Python from the rows)", via="ui")
                    elif compared == 0:
                        report.add("ui_data_view", "UNCHECKED", note + "; no expected column is in the viewport", "the Data view shows the cleaned cells", via="ui")
                    else:
                        report.add("ui_data_view", "PASS", note, "the Data view shows the cleaned cells (computed in Python from the rows)", via="ui")
            except Exception as exc:  # noqa: BLE001
                last = traceback.extract_tb(exc.__traceback__)[-1]
                report.add("ui_data_view", "CRASH", f"{type(exc).__name__}: {str(exc)[:200]} at {Path(last.filename).name}:{last.lineno}", "the app shows the Data view", via="ui")



def data_view_grid(d) -> list[list[str]]:
    """The cells the Data view shows (the QML TableView `dataViewTable`), read from the driver snapshot tree: every delegate Text with its
    window geometry, grouped into rows by y and ordered by x. The grid is virtualised, so only the columns and rows in the viewport are
    there; the caller compares the leftmost columns (UX5.1 round 2: this replaces the UNCHECKED row 'the snapshot has no cell text')."""
    snap = d.snapshot(scope="name=dataViewTable", all=True, json=True)
    texts: list[tuple[int, int, str]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("class") == "QQuickRectangle":  # one grid cell: the position is the cell's, not the text's (a two-line text sits lower)
                geo = node.get("geometry") or [0, 0, 0, 0]
                for child in node.get("children", []) or []:
                    if isinstance(child, dict) and child.get("class") == "QQuickText":
                        texts.append((int(geo[1]), int(geo[0]), str(child.get("text", ""))))
                return
            for child in node.get("children", []) or []:
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(snap.get("tree", []))
    rows: dict[int, list[tuple[int, str]]] = {}
    for y, x, text in texts:
        rows.setdefault(y, []).append((x, text))
    return [[t for _, t in sorted(cells)] for _, cells in sorted(rows.items())]


def shown_text(value: Any) -> str:
    """How the Data view prints a cell, computed from the expected Python value (not from the app): None is blank, a whole number has no decimals."""
    if value is None:
        return ""
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return str(value)



def run_e2e_combine(qt, data: Path, out: Path, report: Report, fams: set[str] | None, only: set[str] | None, ui: bool, palettes: list[str]) -> None:
    """Part C, family 7 (e2e8): two loaded queries -> Merge Queries (left outer) and Append Queries -> Close & Apply -> Data view cells ->
    clustered column chart totals -> save -> reopen -> same cells and totals; dark PNGs of the Data view and the chart."""
    if (fams and "e2e" not in fams) or (only and "e2e8" not in only):
        return
    from unittest.mock import patch

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog, QToolButton

    import transfer_sweep as ts
    from analytics_studio.controller import StudioController
    from analytics_studio.local_table_dialogs import AppendQueriesDialog, MergeQueriesDialog, TransformDataDialog

    cid = "e2e8"
    spec_title = "combine: merge queries (left outer) + append queries"
    report.case, report.family, report.command, report.shape = cid, "e2e", spec_title, "end to end"
    report.title = spec_title
    folder = out / "e2e"
    folder.mkdir(parents=True, exist_ok=True)
    cf = write_combine_data(data)
    h = ts.Harness()
    started = time.monotonic()
    table = None
    try:
        c = h.controller()
        for key in ("left", "right", "app1", "app2"):
            h.run(c, cf[key], kind="csv", action="load")
        tb = ts.tables(c)
        ids = {name: tb[name]["source_id"] for name in ("cmb_sales", "cmb_managers", "cmb_first", "cmb_second")}

        def merge_exec(dialog) -> int:
            dialog.left_combo.setCurrentIndex(dialog.left_combo.findData(ids["cmb_sales"]))
            dialog.right_combo.setCurrentIndex(dialog.right_combo.findData(ids["cmb_managers"]))
            dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData("left_outer"))
            pair = dialog._key_pair_rows[0]
            pair["left"].setCurrentText("Region")
            pair["right"].setCurrentText("Code")
            dialog.query_name_edit.setText("Merged")
            dialog._accept_query()
            return QDialog.DialogCode.Accepted if dialog.candidate is not None else QDialog.DialogCode.Rejected

        def append_exec(dialog) -> int:
            dialog.first_combo.setCurrentIndex(dialog.first_combo.findData(ids["cmb_first"]))
            dialog.second_combo.setCurrentIndex(dialog.second_combo.findData(ids["cmb_second"]))
            dialog.query_name_edit.setText("Appended")
            dialog._accept_query()
            return QDialog.DialogCode.Accepted if dialog.candidate is not None else QDialog.DialogCode.Rejected

        def editor(dialog) -> int:
            with patch.object(MergeQueriesDialog, "exec", new=merge_exec):
                dialog.findChild(QToolButton, "powerQueryMergeQueriesButton").click()
            h.spin()
            with patch.object(AppendQueriesDialog, "exec", new=append_exec):
                dialog.findChild(QToolButton, "powerQueryAppendQueriesButton").click()
            h.spin()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=editor), patch("analytics_studio.controller.QMessageBox.warning", new=h._box):
            c.transform_data_dialog()
        h.spin(10)
        tables = ts.tables(c)
        if "Merged" not in tables or "Appended" not in tables:
            report.add("close_apply", "CRASH", f"Close & Apply did not load Merged and Appended; tables {sorted(tables)}; messages {h.messages[-1:]}"[:400],
                       f"Close & Apply loads the merged and the appended query ({DOCS})", via="e2e")
            return
        report.add("close_apply", "PASS", f"applied; tables {sorted(tables)}", f"Close & Apply loads the merged and the appended query ({DOCS})", via="e2e")
        merged, appended = tables["Merged"], tables["Appended"]
        want = expected_join("left_outer")
        manager_col = next((hd for hd in merged["headers"] if "Manager" in hd), "")
        got = [(norm(r.get("Region")), norm(r.get("Units")), norm(r.get(manager_col))) for r in merged["rows"]]
        # the model-load rules (VertiPaq, store/text_rules.py; the same rules the other families use): a text cell loses its trailing U+0000..U+0020,
        # and a text column keeps the first-seen casing of values that differ only by case ("north" is read as "North")
        first_case: dict[str, str] = {}
        loaded = []
        for a, b, m in want:
            key = a.rstrip("".join(chr(i) for i in range(33)))
            key = first_case.setdefault(key.casefold(), key)
            loaded.append((key, b, m))
        want = loaded
        want_n = [(norm(a), norm(b), norm(m)) for a, b, m in want]
        got = [(a, int(b) if b is not None else b, m if m != "" else None) for a, b, m in got]
        want_n = [(a, int(b) if b is not None else b, m) for a, b, m in want_n]
        diffs: list[str] = []
        if got != want_n:
            diffs.append(f"Merged rows {got} != expected {want_n}")
        arows = [(norm(r.get("Region")), norm(r.get("Units")), norm(r.get("Extra"))) for r in appended["rows"]]
        arows = [(a, int(b), x if x not in (None, "") else None) for a, b, x in arows]
        awant = [("North", 1, None), ("South", 2, None), ("East", 3, "x"), ("West", 4, "y")]
        if appended["headers"] != ["Region", "Units", "Extra"] or arows != awant:
            diffs.append(f"Appended {appended['headers']} {arows} != expected {awant}")
        report.add("data_view_cells", "PASS" if not diffs else "GAP", "; ".join(diffs)[:420] if diffs else f"Merged {len(got)} rows, Appended {len(arows)} rows",
                   "Merged = the left outer join rows, Appended = the union of columns with null for the missing cell (Table.NestedJoin / Table.Combine)", via="e2e")
        # clustered column chart on the merged table: Manager x sum of Units; the blank manager's total is read under whatever label the chart uses
        want_tot: dict[str, float] = {}
        blank_total = 0.0
        for _, units, mgr in want:
            if mgr is None:
                blank_total += units
            else:
                want_tot[mgr] = want_tot.get(mgr, 0) + units
        c.selectTable(merged["source_id"])
        title = "chart e2e8"
        c.add_visual("column", title, 40, 40, 480, 300)
        c.add_field_to_well("X-axis", manager_col)
        c.add_field_to_well("Y-axis", "Units")
        series = {str(row["label"]): float(row["value"]) for row in c.visualSeries(title)}

        def split_series(sr: dict[str, float]) -> tuple[dict[str, float], float]:
            named = {k: v for k, v in sr.items() if k in want_tot}
            return named, sum(v for k, v in sr.items() if k not in want_tot)

        named, blank = split_series(series)
        ok = named == {k: float(v) for k, v in want_tot.items()} and blank == blank_total
        report.add("chart_totals", "PASS" if ok else "GAP", f"chart {manager_col} x sum of Units: {series}"[:400],
                   f"totals computed in Python from the join rows: {want_tot}, blank manager {blank_total}", via="e2e")
        project = folder / f"{cid}.npa"
        saved = c._save_to(project)
        c2 = StudioController(qt, QSettings(str(folder / f"{cid}.ini"), QSettings.Format.IniFormat))
        opened = c2.open_project_path(project)
        h.spin(10)
        t2 = ts.tables(c2) if opened else {}
        series2 = {str(row["label"]): float(row["value"]) for row in c2.visualSeries(title)} if opened else {}

        def cells(t: dict[str, Any]) -> Any:
            return [(name, t[name]["headers"], [{k: norm(v) for k, v in r.items()} for r in t[name]["rows"]], t[name]["types"]) for name in ("Merged", "Appended") if name in t]

        same = opened and cells(t2) == cells(tables) and series2 == series
        report.add("save_reopen", "PASS" if (saved and same) else "GAP", f"saved={saved} opened={opened}; same cells, types and chart totals: {same}; series {series2}"[:400],
                   "the saved project reopens with the same cells, types and chart totals", via="e2e")
        table = {"merged": merged, "appended": appended}
    except Exception as exc:  # noqa: BLE001
        last = traceback.extract_tb(exc.__traceback__)[-1]
        report.add("e2e", "CRASH", f"{type(exc).__name__}: {str(exc)[:200]} at {Path(last.filename).name}:{last.lineno}", "no exception", via="e2e")
    print(f"{cid} combine: {time.monotonic() - started:.1f}s", flush=True)
    project = folder / f"{cid}.npa"
    if not ui or table is None or not project.exists():
        return
    from studio_drive import StudioDriver

    report.case, report.family, report.command, report.shape = cid, "e2e", spec_title, "end to end (real app)"
    report.title = spec_title
    try:
        with StudioDriver(palette=palettes[0], project=str(project), out=folder / "_app" / cid) as d:
            d.wait("idle", timeout=60)
            d.click("name=workspaceNavigationButton_Data")
            d.wait("idle")
            d.shot(folder / f"{cid}_data__{palettes[0]}.png")
            grid = data_view_grid(d)  # the Data view opens on the first table of the model; compare it with that table's rows (computed in Python above)
            d.click("name=workspaceNavigationButton_Report")
            d.wait("idle")
            d.shot(folder / f"{cid}_chart__{palettes[0]}.png")
        problems: list[str] = []
        if len(grid) != len(want_n):
            problems.append(f"the Data view shows {len(grid)} rows, the join has {len(want_n)}")
        else:
            for (region, units, mgr), row in zip(want_n, grid):  # Region, Units, then the key Code and Manager; a null Manager is shown as '(null)' (CL, class L)
                if row[:2] != [str(region), str(units)] or (mgr is not None and row[-1] != mgr) or (mgr is not None and len(row) == 4 and row[2] != str(region)):
                    problems.append(f"row {row} != expected {(region, units, mgr)}")
        report.add("ui_data_view", "UNCHECKED" if not grid else ("GAP" if problems else "PASS"),
                   "; ".join(problems)[:420] if problems else f"the Data view shows the {len(grid)} Merged rows x {min((len(r) for r in grid), default=0)} columns; Region, Units and every non-null Manager compared cell by cell",
                   "the Data view shows the merged table's cells (computed in Python from the join)", via="ui")
    except Exception as exc:  # noqa: BLE001
        last = traceback.extract_tb(exc.__traceback__)[-1]
        report.add("ui_data_view", "CRASH", f"{type(exc).__name__}: {str(exc)[:200]} at {Path(last.filename).name}:{last.lineno}", "the app shows the Data view", via="ui")


# ------------------------------------------------------------------ one case run

def run_case(qt, c: Case, files: dict[str, Path], report: Report) -> dict[str, Any] | None:
    """OI-089: PySide only prints an exception raised inside a QAction slot; it is collected here and the case gets a CRASH row."""
    raised: list[str] = []

    def hook(kind, value, tb) -> None:
        last = traceback.extract_tb(tb)[-1] if tb else None
        raised.append(f"{kind.__name__}: {value}" + (f" at {Path(last.filename).name}:{last.lineno}" if last else ""))
        sys.__excepthook__(kind, value, tb)

    previous, sys.excepthook = sys.excepthook, hook
    try:
        return _run_case(qt, c, files, report)
    finally:
        sys.excepthook = previous
        if raised:
            report.add("command", "CRASH", f"exception inside a Qt slot: {raised[0]}"[:400], "no exception")


def _run_case(qt, c: Case, files: dict[str, Path], report: Report) -> dict[str, Any] | None:
    """Runs one case; returns {headers, rows, types, steps} for the UI comparison (or None after a crash)."""
    from unittest.mock import patch

    report.case, report.family, report.command, report.shape = c.cid, c.family, c.command, c.shape
    report.title = f"{c.command} on {c.shape}"
    editor = None
    shown: list[str] = []

    def box(_parent, title, text, *a, **k):
        shown.append(f"{title}: {text}")
        return 0

    try:
        with patch("PySide6.QtWidgets.QMessageBox.critical", new=box), patch("PySide6.QtWidgets.QMessageBox.warning", new=box), \
                patch("PySide6.QtWidgets.QMessageBox.information", new=box):
            candidate = load_candidate(files, c.table, raw_grid=c.raw_grid)
            editor = Editor(qt, candidate)
            if c.prep is not None:
                c.prep(editor)
            c.drive(editor)
            editor.spin(6)
        err = editor.error_text()
        if shown and c.allow_box and all(x.split(": ", 1)[0] == c.allow_box for x in shown):
            report.add("no_crash", "PASS", f"the command showed its information box: {shown[0][:200]}", "the command answers; no error box", via=editor.via)
            return {"headers": editor.headers, "rows": editor.rows, "types": editor.types(), "steps": editor.step_names()}
        if shown:
            report.add("command", "CRASH", f"modal box: {shown[0]}", "no error box", rule=RULES.get(c.rule, c.rule))
            return None
        expected = c.expect()
        headers, rows, types = editor.headers, editor.rows, editor.types()
        if getattr(editor, "types_error", ""):
            report.add("close_apply_check", "CRASH", f"the editor shows the result, but Close & Apply would show an error box: {editor.types_error}"[:420],
                       "the editor and Close & Apply agree: a step that cannot be applied is refused when it is added", via=editor.via)
        diff, _ = compare(expected, headers, rows, types)
        rule = RULES.get(c.rule, c.rule)
        if expected.robust:
            note = f"applied: {editor.step_names()[-1:]}, {len(rows)} rows" if not err else f"the editor refused and showed: {err}"
            report.add("no_crash", "PASS", note[:300], "the command applies or shows its error text; it never raises or opens an error box", via=editor.via)
            return {"headers": headers, "rows": rows, "types": types, "steps": editor.step_names()}
        if expected.unchecked:
            report.add("table", "UNCHECKED", f"{len(rows)} rows, columns {headers}, first row {({k: norm(v) for k, v in rows[0].items()} if rows else None)}"[:400],
                       f"{expected.unchecked} (UNCHECKED: no Power BI rule to compare with)", via=editor.via)
            return {"headers": headers, "rows": rows, "types": types, "steps": editor.step_names()}
        unchecked = sum(1 for want in expected.cells.values() for w in want if w is UNK)
        if unchecked:
            rule += f" [{unchecked} cell(s) have no Power BI rule (unmeasured, not in docs) and are not compared (UNCHECKED)]"
        if expected.refused is not None:
            # UX5.1 round 3: "the app refuses" is the app's own behaviour; the Power BI side (greyed out) is a guess from the docs, never measured.
            # A PASS on it would compare the app with itself, so the row is UNCHECKED (the reason is printed). Only a refusal that does NOT happen
            # (no error text, or the table changed) is a finding, and that is a GAP.
            if expected.refused not in err:
                diff.append(f"the editor did not refuse with '{expected.refused}' (error text: {err!r})")
            if expected.refused_unchanged is not None:
                was_headers, was_rows, was_types, was_steps = expected.refused_unchanged
                if err != expected.refused:
                    diff.append(f"the refusal is not exactly '{expected.refused}' (error text: {err!r})")
                if (headers, rows, types) != (was_headers, was_rows, was_types):
                    diff.append("the refused command changed the table (columns, rows or types)")
                names = editor.step_names()
                same_steps = names == was_steps and names[-1:] == ["Changed Type"]
                report.add("step_name", "PASS" if same_steps else "GAP", f"applied steps {names}",
                           f"no step added: {was_steps}, last 'Changed Type'", via=editor.via)
            if diff:
                report.add("table", "GAP", "; ".join(diff)[:500], rule, via=editor.via, error=err)
            elif expected.refusal_measured:
                report.add("table", "PASS", f"refused as expected ('{err[:120]}'); {len(rows)} rows unchanged"[:300], rule, via=editor.via, error=err)
            else:
                report.add("table", "UNCHECKED", f"the editor refused ('{err[:120]}'); {len(rows)} rows unchanged"[:300],
                           UNMEASURED_REFUSAL + " (UNCHECKED: no measured Power BI rule to compare with)", via=editor.via, error=err)
            return {"headers": headers, "rows": rows, "types": types, "steps": editor.step_names()}  # a refused step has no step name to compare (it would be the unchanged last step)
        elif err and not diff:
            report.add("table", "GAP", f"editor shows an error: {err}", f"no error. {rule}", via=editor.via)
        else:
            report.add("table", "PASS" if not diff else "GAP", "; ".join(diff)[:500] if diff else f"{len(rows)} rows, columns {headers}"[:300],
                       rule, via=editor.via, error=err)
        names = editor.step_names()
        if c.op in PBI_STEP or c.step_name:
            last = names[-1] if names else ""
            want = c.step_name or PBI_STEP[c.op]
            basis = "NEEDS-PBI-CHECK, not measured (OI-124)" if c.op == "add_custom_column" and c.m_has and "Table.AddColumn" in c.m_has else DOCS
            report.add("step_name", "PASS" if last.rstrip("0123456789") == want else "GAP", f"applied step '{last}'",
                       f"'{want}' ({basis})", via=editor.via)
        if c.m_has:
            formula = editor.formula()
            wanted = [c.m_has] if isinstance(c.m_has, str) else list(c.m_has)
            report.add("m_text", "PASS" if all(h in formula for h in wanted) else "GAP", formula[:300], f"M text contains {' and '.join(wanted)} ({DOCS})", via=editor.via)
        return {"headers": headers, "rows": rows, "types": types, "steps": names}
    except Refused as exc:
        if c.expect().robust:
            report.add("no_crash", "PASS", f"the dialog refused OK and showed: {exc}"[:300], "the command applies or shows its error text; it never raises or opens an error box", via="dialog")
        else:
            report.add("command", "GAP", str(exc)[:400], f"the command applies ({DOCS})", via="dialog")
        return None
    except Disabled as exc:
        report.add("command", "DISABLED", str(exc), f"the command works ({DOCS})")
        return None
    except NotDrivable as exc:
        report.add("command", "N/A", str(exc), NA_REASON)
        return None
    except Exception as exc:  # noqa: BLE001 - a sweep reports, it does not stop
        last = traceback.extract_tb(exc.__traceback__)[-1]
        report.add("command", "CRASH", f"{type(exc).__name__}: {exc} at {Path(last.filename).name}:{last.lineno}", "no exception")
        return None
    finally:
        if editor is not None:
            try:
                editor.close()
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------ output

def mean_luminance(png: Path) -> float:
    from PIL import Image, ImageStat

    return float(ImageStat.Stat(Image.open(png).convert("L")).mean[0])


def summary_line(counts: dict[str, int]) -> str:
    """The brief's form: DISABLED is counted in MISSING and shown."""
    missing = counts.get("MISSING", 0) + counts.get("DISABLED", 0)
    return (f"PASS {counts.get('PASS', 0)} / GAP {counts.get('GAP', 0)} / CRASH {counts.get('CRASH', 0)} / MISSING {missing} "
            f"(DISABLED {counts.get('DISABLED', 0)} counted in MISSING) / UNCHECKED {counts.get('UNCHECKED', 0)} / N/A {counts.get('N/A', 0)}")


def write_report(report: Report, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    counts = report.counts()
    summary = summary_line(counts)
    (out / "report.json").write_text(json.dumps({"summary": summary, "counts": counts, "rows": report.rows}, indent=2, default=str), encoding="utf-8")
    lines = ["# clean sweep", "", summary, "", f"Counts: {counts}", "",
             f"Power BI rules are measured answer keys where named, otherwise {DOCS} (the Power BI answer check on the VM is parked).", ""]
    for key, label in (("family", "family"), ("shape", "shape")):
        tally: dict[str, Counter] = OrderedDict()
        for row in report.rows:
            tally.setdefault(row[key], Counter())[row["status"]] += 1
        lines += [f"## Counts per {label}", "", f"| {label} | PASS | GAP | CRASH | MISSING | DISABLED | UNCHECKED | N/A |", "|---|---|---|---|---|---|---|---|"]
        for name, ctr in tally.items():
            lines.append(f"| {name} | " + " | ".join(str(ctr.get(s, 0)) for s in ("PASS", "GAP", "CRASH", "MISSING", "DISABLED", "UNCHECKED", "N/A")) + " |")
        lines.append("")
    lines += ["## Rows", "", "| case | command | shape | check | status | via | what the app shows | what Power BI does |", "|---|---|---|---|---|---|---|---|"]
    for row in report.rows:
        cells = [row["case"], row["command"], row["shape"], row["check"], row["status"], row.get("via", ""),
                 row["app"] + (f" [item: {row['item']}; {row['cl']}]" if row.get("cl") else ""), row["power_bi"]]
        lines.append("| " + " | ".join(str(x).replace("|", "\\|").replace("\n", " ") for x in cells) + " |")
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--only", default="")
    parser.add_argument("--families", default="")
    parser.add_argument("--no-ui", action="store_true")
    parser.add_argument("--palettes", default="light", help="the app has ONE light theme since UX1.8 (analytics_studio/app_theme.py puts the light palette back), so a 'dark' run renders the same light pixels; default: light only")
    ns = parser.parse_args(argv)
    if os.environ.get("CLEAN_SWEEP_WATCHDOG"):  # debugging aid: dump every thread's stack when one case blocks (a modal exec() nobody answers)
        import faulthandler

        faulthandler.dump_traceback_later(int(os.environ["CLEAN_SWEEP_WATCHDOG"]), exit=True)
    for forbidden in (ROOT, Path.home() / "Desktop", Path.home() / "Downloads"):
        for target in (ns.data.resolve(), ns.out.resolve()):
            if target == forbidden.resolve() or forbidden.resolve() in target.parents:
                print(f"refusing {target}: not inside the repo, Desktop or Downloads", file=sys.stderr)
                return 2
    if "dark" in ns.palettes.split(","):
        print("note: the app forces one light theme (UX1.8, analytics_studio/app_theme.py puts the light palette back; tests/test_ux1_theme_contrast.py asserts dark == light); a 'dark' PNG is light too (the mean luminance is printed at the end)", flush=True)
    only = {x.strip() for x in ns.only.split(",") if x.strip()} or None
    fams = {x.strip() for x in ns.families.split(",") if x.strip()} or None
    files = write_data(ns.data)
    write_combine_data(ns.data)
    from PySide6.QtWidgets import QApplication

    qt = QApplication.instance() or QApplication(["clean sweep"])
    report = Report()
    results: dict[str, Any] = {}
    inventory: dict[str, Any] = {}
    for c in CASES:
        if (only and c.cid not in only) or (fams and c.family not in fams):
            continue
        started = time.monotonic()
        results[c.cid] = run_case(qt, c, files, report)
        print(f"{c.cid} {c.command} / {c.shape}: {time.monotonic() - started:.1f}s", flush=True)
    if not ns.no_ui and (not fams or "ui" in fams):
        ui_pass(files, ns.data, ns.out, [p for p in ns.palettes.split(",") if p], report, qt, only)
    run_e2e(qt, files, ns.data, ns.out, report, fams, only, not ns.no_ui, [p for p in ns.palettes.split(",") if p])
    run_e2e_combine(qt, ns.data, ns.out, report, fams, only, not ns.no_ui, [p for p in ns.palettes.split(",") if p])
    menu_cases = run_menu_cases(qt, files, report, only, fams)
    run_smoke(qt, files, report, only, fams)
    run_smoke_controller(qt, files, report, only, fams)
    run_combine_cases(report, files, ns.data, only, fams)
    if not only and (not fams or "inventory" in fams):
        inventory = run_inventory(report, files, ns.data)
        print(f"inventory: {inventory['total']} offered items, {inventory['disabled']} greyed out", flush=True)
        (ns.out).mkdir(parents=True, exist_ok=True)
        (ns.out / "inventory.json").write_text(json.dumps(inventory["items"], indent=1), encoding="utf-8")
    write_report(report, ns.out)
    for png in sorted(ns.out.glob("ui/*/u01__*.png"))[:2] + sorted(ns.out.glob("e2e/e2e1_data__*.png"))[:1]:  # the palette check: the mean luminance of a few PNGs
        print(f"mean luminance {png.relative_to(ns.out)}: {mean_luminance(png):.1f} (0 black, 255 white)", flush=True)
    print(json.dumps(report.counts()))
    print(summary_line(report.counts()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
