"""UX17.4: the hunts' cause groups and old rows. Real editor / app offscreen, real clicks; values against plain Python on the rows below."""

from __future__ import annotations

import csv
import os
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_ux14_charts as charts
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabBar, QToolButton

from analytics_studio.power_query_values import is_cell_error
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import PowerQueryMEditorDialog, m_compatibility_issues
from analytics_studio.transformations import apply_transformations, validate_steps

VALUES = [" east - one", "west-two", "plain", "", None, "a-b-c"]


def app() -> QApplication:
    return QApplication.instance() or QApplication(["Analytics Studio tests"])


def open_editor(rows: list[dict], headers: list[str]) -> TransformDataDialog:
    app()
    dialog = TransformDataDialog(ImportCandidate("inline", list(headers), [dict(r) for r in rows], {}, []), query_name="Q1")
    dialog.resize(1500, 850)
    dialog.show()
    QTest.qWait(50)
    return dialog


def close_editor(dialog: TransformDataDialog) -> None:
    sub = dialog._operation_dialog
    if sub is not None:
        sub.reject()
    dialog.hide()
    dialog.deleteLater()


def ribbon_click(dialog: TransformDataDialog, tab: str, object_name: str) -> None:
    for bar in dialog.findChildren(QTabBar):
        for index in range(bar.count()):
            if bar.tabText(index).replace("&", "") == tab and bar.isVisible():
                QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(index).center())
    QTest.qWait(50)
    buttons = [b for b in dialog.findChildren(QToolButton, object_name) if b.isVisible()]
    assert buttons, f"{object_name} is not visible on the {tab} tab"
    QTest.mouseClick(buttons[0], Qt.MouseButton.LeftButton)
    QTest.qWait(50)


def result(dialog: TransformDataDialog) -> ImportCandidate:
    return apply_transformations(dialog._source_candidate, validate_steps(dialog._steps))


# Power BI's measured rules (tests/pq_text*_answers.json): a null cell gives "" (tx1_0); Text.BetweenDelimiters keeps the
# rest of the text when only the end delimiter is missing (gm1_159).
def before_of(value):
    return "" if value is None else value.split("-", 1)[0]


def after_of(value):
    return "" if value is None else (value.split("-", 1)[1] if "-" in value else "")


def between_of(value):
    if value is None or "-" not in value:
        return ""
    return value.split("-", 1)[1].split("-", 1)[0]


class AddColumnDelimiterTests(unittest.TestCase):
    """OI-329: Add Column > Text Before / After / Between Delimiters must add a column and leave the source alone."""

    def run_command(self, tab: str, command: str, *, side: str | None = None, end: str | None = None):
        dialog = open_editor([{"Region": v, "Other": "k"} for v in VALUES], ["Region", "Other"])
        try:
            ribbon_click(dialog, tab, f"powerQueryCommand_{command}")
            dialog.column_combo.setCurrentText("Region")
            if side:
                dialog.option_combo.setCurrentIndex(dialog.option_combo.findData(side))
            dialog.delimiter_edit.setText("-")
            if end:
                dialog.end_delimiter_edit.setText(end)
            QTest.mouseClick(dialog._operation_dialog.ok_button, Qt.MouseButton.LeftButton)
            QTest.qWait(50)
            self.assertEqual(len(dialog._steps), 1, dialog.error_label.text())
            return result(dialog)
        finally:
            close_editor(dialog)

    def check_added(self, out: ImportCandidate, name: str, want) -> None:
        self.assertEqual(out.headers, ["Region", "Other", name])
        self.assertEqual([r["Region"] for r in out.rows], VALUES)
        self.assertEqual([r[name] for r in out.rows], [want(v) for v in VALUES])

    def test_add_column_text_before_keeps_the_source(self):
        out = self.run_command("Add Column", "extract_text_by_delimiter", side="before")
        self.check_added(out, "Text Before Delimiter", before_of)

    def test_add_column_text_after_keeps_the_source(self):
        out = self.run_command("Add Column", "extract_text_by_delimiter", side="after")
        self.check_added(out, "Text After Delimiter", after_of)

    def test_add_column_text_between_keeps_the_source(self):
        out = self.run_command("Add Column", "extract_text_between_delimiters", end="-")
        self.check_added(out, "Text Between Delimiters", between_of)

    def test_transform_text_before_still_replaces_the_column(self):
        out = self.run_command("Transform", "extract_text_by_delimiter", side="before")
        self.assertEqual(out.headers, ["Region", "Other"])
        self.assertEqual([r["Region"] for r in out.rows], [v if v in (None, "") else v.split("-", 1)[0] for v in VALUES])


class ChangeTypeDateTimeTests(unittest.TestCase):
    """OI-330: Date/Time reads month/day/year slash text, as Power BI en-US does (tests/pq_change_type_answers.json)."""

    def convert(self, values):
        dialog = open_editor([{"When": v} for v in values], ["When"])
        try:
            menu = dialog._build_change_type_menu(0)
            next(a for a in menu.actions() if a.text() == "Date/Time").trigger()
            QTest.qWait(50)
            self.assertEqual(len(dialog._steps), 1, dialog.error_label.text())
            return [r["When"] for r in result(dialog).rows]
        finally:
            close_editor(dialog)

    def test_slash_dates_and_times_convert(self):
        got = self.convert([
            "09/05/2026", "01/02/2024 13:45", "1/2/2024 1:45:30 PM", "2026-03-07 10:00:00", "2026-03-07",
        ])
        self.assertEqual(got, [
            datetime(2026, 9, 5), datetime(2024, 1, 2, 13, 45), datetime(2024, 1, 2, 13, 45, 30),
            datetime(2026, 3, 7, 10), datetime(2026, 3, 7),
        ])

    def test_day_first_and_hour_24_stay_errors(self):
        for got in self.convert(["31/12/2024 10:20:30", "1/2/2024 24:00", "13/13/2024", "abc"]):
            self.assertTrue(is_cell_error(got), got)


class PromoteHeadersSpacesTests(unittest.TestCase):
    """OI-331: the command keeps the header's spaces (tests/pq_promote_headers_answers.json h0004)."""

    ROWS = [{"Column1": " east", "Column2": "n "}, {"Column1": "1", "Column2": "2"}]

    def test_command_keeps_spaces(self):
        dialog = open_editor(self.ROWS, ["Column1", "Column2"])
        try:
            ribbon_click(dialog, "Home", "powerQueryCommand_promote_headers")
            self.assertEqual(result(dialog).headers, [" east", "n "], dialog.error_label.text())
        finally:
            close_editor(dialog)

    def test_formula_bar_and_advanced_editor_keep_spaces(self):
        """The step translates to M both ways: shown in the formula bar, editable in the Advanced Editor."""
        dialog = open_editor(self.ROWS, ["Column1", "Column2"])
        try:
            ribbon_click(dialog, "Home", "powerQueryCommand_promote_headers")
            self.assertIn("Table.PromoteHeaders(", dialog.formula_bar.text(), dialog.error_label.text())
            self.assertEqual(m_compatibility_issues(dialog._steps), [])
            seen = {}

            def apply_unchanged():
                editor = next(
                    (w for w in QApplication.allWidgets() if isinstance(w, PowerQueryMEditorDialog) and w.isVisible()), None
                )
                if editor is None:
                    QTimer.singleShot(20, apply_unchanged)
                    return
                seen["read_only"] = editor.editor.isReadOnly()
                text = editor.editor.toPlainText()
                editor.editor.setPlainText(text + "\n// unchanged steps")
                QTest.mouseClick(editor.done_button, Qt.MouseButton.LeftButton)
                if editor.isVisible():
                    seen["refused"] = True
                    editor.reject()

            QTimer.singleShot(20, apply_unchanged)
            dialog._open_advanced_editor()
            self.assertEqual(seen, {"read_only": False})
            self.assertEqual([step.get("keep_spaces") for step in dialog._steps], [True])
            self.assertEqual(result(dialog).headers, [" east", "n "])
        finally:
            close_editor(dialog)

    def test_a_saved_step_without_the_key_still_trims(self):
        source = ImportCandidate("inline", ["Column1", "Column2"], [dict(r) for r in self.ROWS], {}, [])
        out = apply_transformations(source, validate_steps([{"op": "promote_headers"}]))
        self.assertEqual(out.headers, ["east", "n"])


CRASH_SCRIPT = """
import sys
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog
sys.path.insert(0, "tests")
from test_ux17_causes import close_editor, open_editor

dialog = open_editor([{"Region": "East", "Qty": str(i)} for i in range(50)], ["Region", "Qty"])
assert dialog._add_step({"op": "keep_top_rows", "count": 20}), dialog.error_label.text()
assert dialog._add_step({"op": "sort_rows", "column": "Region", "direction": "asc"}), dialog.error_label.text()

def save():
    for w in QApplication.topLevelWidgets():
        for child in [w, *w.findChildren(QDialog)]:
            if child.objectName() == "powerQueryStepSettingsDialog" and child.isVisible():
                from PySide6.QtWidgets import QDialogButtonBox
                child.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
                if child.isVisible():
                    child.reject()  # Save refused: the round still ends
                return
    QTimer.singleShot(20, save)

for size in ((1500, 850), (1100, 700)):
    dialog._select_step(0)
    QTimer.singleShot(50, save)
    dialog._edit_selected_step_settings()
    QTest.qWait(50)
    assert dialog._insert_step_after(0), dialog.error_label.text()
    dialog.resize(*size)
    QTest.qWait(100)
close_editor(dialog)
print("ALIVE")
"""


class EditSettingsThenInsertStepTests(unittest.TestCase):
    """OI-332: Edit Settings then Insert Step After must not abort the app (run in a subprocess: the failure is a crash)."""

    def test_no_crash(self):
        root = Path(__file__).resolve().parents[1]
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(root), "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run(
            [sys.executable, "-c", CRASH_SCRIPT], cwd=root, env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        self.assertIn("ALIVE", done.stdout)


REGIONS = [("North", "x", "p", 10, 1), ("North", "y", "q", 20, 2), ("South", "x", "p", 5, ""), ("West", "y", "q", 7, 4)]


def total(region: str, column: int, team: str | None = None):
    found = [r[column] for r in REGIONS if r[0] == region and r[column] != "" and (team is None or r[1] == team)]
    return str(sum(found)) if found else ""


@pytest.mark.parametrize("vtype,second", [
    ("ribbon", "Legend"), ("funnel", "Legend"), ("treemap", "Legend"), ("waterfall", "Breakdown"),
    ("ribbon", "X-axis"), ("funnel", "X-axis"), ("treemap", "X-axis"), ("waterfall", "X-axis"),
])
def test_export_keeps_every_value_column(tmp_path, vtype, second):
    """OI-293: the second value column is exported (per category) with a Legend / Breakdown or two X-axis fields."""
    controller = charts._from_csv(tmp_path, "Region,Team,Sub,A,B", REGIONS, "gaps")
    wells = [("X-axis", "Region"), (second, "Sub" if second == "X-axis" else "Team"), ("Y-axis", "A"), ("Y-axis", "B")]
    charts._add(controller, vtype, "v", 40, 40, 600, 420, *wells)
    target = tmp_path / "out.csv"
    assert controller.export_visual_data_path("v", target), controller.statusMessage
    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    got = {r[0]: dict(zip(rows[0][1:], r[1:])) for r in rows[1:]}
    for region in ("North", "South", "West"):
        want = {"A": total(region, 3), "B": total(region, 4)} if second == "X-axis" else {
            "x": total(region, 3, "x"), "y": total(region, 3, "y"), "B": total(region, 4)}
        assert got[region] == want, rows


BLANKS = [("North", 10), ("", 5), ("", 1), ("West", 7)]


@pytest.mark.parametrize("vtype,wells", [
    ("table", [("Fields", "Region"), ("Fields", "A")]), ("matrix", [("Rows", "Region"), ("Values", "A")]),
])
def test_a_click_on_the_blank_row_cross_filters(tmp_path, vtype, wells):
    """OI-342: the blank-category row filters the other visuals, as every other row does."""
    controller = charts._from_csv(tmp_path, "Region,A", BLANKS, "gaps")
    charts._add(controller, vtype, "v", 40, 40, 500, 400, *wells)
    charts._add(controller, "card", "k", 640, 40, 250, 150, ("Fields", "A"))
    win = charts._Win(controller)
    try:
        win.settle(1.2)
        rows = controller.visualTableData("v")["rows"] if vtype == "table" else controller.visualMatrixData("v")["rows"]
        index = next(i for i, row in enumerate(rows) if row["values"][0] == "")
        row = win.find(f"tableRow_v_{index}")
        assert row is not None, "the blank row is not on screen"
        win.tap(row, 30, row.height() / 2)
        assert controller.selectedCrossFiltersForVisual("v") == [""], (index, controller.selectedCrossFiltersForVisual("v"))
        win.settle(0.4)
        assert charts._value(controller, "k") == str(sum(a for region, a in BLANKS if region == ""))
    finally:
        win.close()


@pytest.mark.parametrize("vtype,wells,offered", [
    ("slicer", [("Fields", "Region")], False), ("table", [("Fields", "Region")], False),
    ("matrix", [("Rows", "Region"), ("Values", "A")], False), ("column", [("X-axis", "Region"), ("Y-axis", "A")], True),
])
def test_data_label_and_legend_switches_only_where_they_draw(tmp_path, vtype, wells, offered):
    """OI-343: no switch that changes nothing."""
    controller = charts._from_csv(tmp_path, "Region,A", BLANKS, "gaps")
    charts._add(controller, vtype, "v", 40, 40, 500, 400, *wells)
    controller.selectVisual("v")
    groups = controller.activeVisualPropertyGroups
    names = {g["name"] for g in groups} | {p["key"] for g in groups for p in g["properties"]}
    switches = {g.get("toggleKey") for g in groups}
    for key, card in (("show_data_labels", "Data labels"), ("show_legend", "Legend")):
        assert (key in names or card in names or key in switches) is offered, (key, sorted(map(str, names)))


@pytest.mark.parametrize("vtype", ["pie", "donut"])
def test_the_blank_slice_is_named_in_the_legend(tmp_path, vtype):
    """OI-346."""
    controller = charts._from_csv(tmp_path, "Region,A", BLANKS, "gaps")
    charts._add(controller, vtype, "v", 40, 40, 500, 400, ("Legend", "Region"), ("Y-axis", "A"))
    win = charts._Win(controller)
    try:
        win.settle(1.2)
        entries = win.card("v").property("legendEntries")
        entries = entries.toVariant() if hasattr(entries, "toVariant") else entries
        assert sorted(e["text"] for e in entries) == ["(Blank)", "North", "West"], entries
    finally:
        win.close()


if __name__ == "__main__":
    unittest.main()
