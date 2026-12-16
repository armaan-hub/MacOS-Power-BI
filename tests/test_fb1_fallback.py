"""FB1: the Advanced Editor script fallback is gated by applied steps and widened for the dialog only.

Part A: a script fallback runs only when the query has no applied steps, or its only step is the single script step.
Otherwise the translator's error (with line and column) is shown and Done stays disabled.
Part B: in the Advanced Editor dialog (no append, no parameters), a binding that calls a mapped library function the
translator refuses also falls back, when the query has no applied steps.

Every expected row count below is computed from the typed input table, not read from the app.
"""

from __future__ import annotations

import copy
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio.controller import StudioController
from tests.ux2_4b_support import script_on_import_steps
from analytics_studio.file_import import parse_file

from analytics_studio import power_query_m
from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import (
    APPLIED_STEPS_REFUSAL,
    PowerQueryMEditorDialog,
    _error_text,
    PowerQueryMScriptError,
    parse_m_query_script,
    parse_m_script,
)
from analytics_studio.transformations import apply_transformations

HEADERS = ["Name", "N", "Active", "Day", "Units"]
ROWS = [
    {"Name": "r0", "N": "2.5", "Active": "true", "Day": "2024-01-15", "Units": "2"},
    {"Name": "r1", "N": "1", "Active": "false", "Day": "2024-02-01", "Units": "5"},
    {"Name": "r2", "N": "2.5", "Active": "true", "Day": "2024-01-15", "Units": "7"},
    {"Name": "r3", "N": "3", "Active": "false", "Day": "2024-03-09", "Units": "1"},
    {"Name": "r4", "N": "0.5", "Active": "true", "Day": "2024-01-15", "Units": "4"},
    {"Name": "r5", "N": "2.5", "Active": "false", "Day": "2024-02-01", "Units": "9"},
]
TYPES = {"Name": "text", "N": "decimal_number", "Active": "logical", "Day": "date", "Units": "whole_number"}
SOURCE_QUERY = "Sales"


NO_LOGICAL_HEADERS = ["Name", "N", "Day", "Units"]  # a script step refuses a logical column: keep it out of the N test


def source_candidate(headers: list[str] | None = None) -> ImportCandidate:
    names = list(headers or HEADERS)
    return ImportCandidate("inline", names, [{name: row[name] for name in names} for row in ROWS], {}, [])


FILTER_N = {"op": "filter_rows", "column": "N", "operator": "equals", "value": "2.5"}
FILTER_ACTIVE = {"op": "filter_rows", "column": "Active", "operator": "equals", "value": "true"}
FILTER_DAY = {"op": "filter_rows", "column": "Day", "operator": "equals", "value": "2024-01-15"}


def with_buffer_step(script: str) -> str:
    """The script with one unmapped step (Table.Buffer of the output) appended before ``in``."""
    head, _, tail = script.rpartition("\nin\n")
    last = tail.strip()
    return f'{head},\n    #"Buffered" = Table.Buffer({last})\nin\n    #"Buffered"'


class Fb1Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["FB1 fallback tests"])

    def setUp(self) -> None:
        # A modal dialog must never open in a test: any call fails the test instead of blocking on the screen.
        for name in ("question", "warning", "critical", "information", "exec"):
            patcher = patch.object(QMessageBox, name, side_effect=AssertionError(f"unexpected QMessageBox.{name}"))
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        for widget in list(QApplication.topLevelWidgets()):
            if isinstance(widget, QDialog) and widget.isVisible():
                widget.reject()
        self.app.processEvents()

    def editor(self, steps: list[dict], script: str | None = None, headers: list[str] | None = None) -> PowerQueryMEditorDialog:
        dialog = PowerQueryMEditorDialog(
            source_candidate(headers), steps, SOURCE_QUERY, initial_script=script,
            source_column_types={name: TYPES[name] for name in (headers or HEADERS)},
        )
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        return dialog


class ScriptFallbackGateTests(Fb1Base):
    """Part A: a query with applied steps never runs a script fallback."""

    def assert_refused(self, dialog: PowerQueryMEditorDialog, text: str) -> None:
        dialog.editor.setPlainText(text)
        self.app.processEvents()
        self.assertFalse(dialog.done_button.isEnabled(), dialog.status_label.text())
        status = dialog.status_label.text()
        self.assertNotIn("No syntax errors", status)
        self.assertIn("Delete the applied steps to run this text as one script.", status)
        dialog._accept_query()
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_buffer_after_applied_number_filter_is_refused_not_run(self) -> None:
        """The reported bug: the generated M shows 0 rows for N = 2.5 on this table; the fallback must not run it."""
        steps = [copy.deepcopy(FILTER_N)]
        dialog = self.editor(steps, headers=NO_LOGICAL_HEADERS)
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertEqual(len(dialog._candidate.rows), 3)  # the applied step keeps the three 2.5 rows
        dialog.editor.setPlainText(with_buffer_step(dialog.editor.toPlainText()))
        self.app.processEvents()
        self.assert_refused(dialog, dialog.editor.toPlainText())

    def test_buffer_after_applied_boolean_filter_is_refused(self) -> None:
        steps = [copy.deepcopy(FILTER_ACTIVE)]
        dialog = self.editor(steps)
        self.assertTrue(dialog.done_button.isEnabled())
        self.assert_refused(dialog, with_buffer_step(dialog.editor.toPlainText()))

    def test_buffer_after_applied_date_filter_is_refused(self) -> None:
        steps = [copy.deepcopy(FILTER_DAY)]
        dialog = self.editor(steps)
        self.assertTrue(dialog.done_button.isEnabled())
        self.assert_refused(dialog, with_buffer_step(dialog.editor.toPlainText()))

    def test_refused_edit_keeps_the_applied_steps_unchanged(self) -> None:
        steps = [copy.deepcopy(FILTER_N)]
        before = copy.deepcopy(steps)
        dialog = self.editor(steps, headers=NO_LOGICAL_HEADERS)
        self.assert_refused(dialog, with_buffer_step(dialog.editor.toPlainText()))
        self.assertEqual(steps, before)
        self.assertIsNone(dialog.steps)  # the refused text never became a step list

    def test_translator_refusal_keeps_the_translator_message_and_steps(self) -> None:
        steps = [copy.deepcopy(FILTER_N)]
        dialog = self.editor(steps, headers=NO_LOGICAL_HEADERS)
        text = dialog.editor.toPlainText()
        head, _, tail = text.rpartition("\nin\n")
        self.assert_refused(dialog, f'{head},\n    X = Table.Buffer(Sql.Database("s", "d"))\nin\n    X')


    def test_other_callers_keep_the_translator_refusal(self) -> None:
        """Without an editor gate the translator's refusal is unchanged: no script step for any caller."""
        text = 'let\n    Source = #"Sales",\n    Out = Table.AddColumn(Source, "Biggest", each List.Max({[Units], [Amount]}), type number)\nin\n    Out'
        with self.assertRaises(PowerQueryMScriptError):
            parse_m_query_script(text, SOURCE_QUERY)
        with self.assertRaises(PowerQueryMScriptError):
            parse_m_script(text, SOURCE_QUERY)

    def test_formula_bar_gate_refuses_a_script_fallback_over_applied_steps(self) -> None:
        text = 'let\n    Source = #"Sales",\n    Buf = Table.Buffer(Source)\nin\n    Buf'
        with self.assertRaises(PowerQueryMScriptError) as caught:
            parse_m_script(text, SOURCE_QUERY, script_fallback="gated", applied_steps=[copy.deepcopy(FILTER_N)])
        self.assertIn(APPLIED_STEPS_REFUSAL, str(caught.exception))
        self.assertEqual(parse_m_script(text, SOURCE_QUERY, script_fallback="gated", applied_steps=[])[0]["op"], "m_script")

    def test_single_script_step_is_still_editable(self) -> None:
        script = 'let\n    Source = #"Sales",\n    Out = Table.Buffer(Source)\nin\n    Out'
        steps = [{"op": "m_script", "script": script, "source_binding": "Source"}]
        dialog = PowerQueryMEditorDialog(
            source_candidate(NO_LOGICAL_HEADERS), steps, SOURCE_QUERY, initial_script=script, script_only=True,
            source_column_types={name: TYPES[name] for name in NO_LOGICAL_HEADERS},
        )
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        edited = 'let\n    Source = #"Sales",\n    Out = Table.Buffer(Source)\n    \nin\n    Out'
        dialog.editor.setPlainText(edited)
        self.app.processEvents()
        self.assertTrue(dialog.done_button.isEnabled(), dialog.status_label.text())
        dialog._accept_query()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual([step["op"] for step in dialog.steps], ["m_script"])

    def test_append_query_never_gets_a_script_step(self) -> None:
        dialog = PowerQueryMEditorDialog(
            source_candidate(NO_LOGICAL_HEADERS), [], SOURCE_QUERY, source_query_names=["A", "B"],
        )
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        text = 'let\n    Source = #"Sales",\n    Out = Table.Buffer(Source)\nin\n    Out'
        with self.assertRaises(PowerQueryMScriptError) as caught:
            parse_m_query_script(text, SOURCE_QUERY, script_fallback="never")
        dialog.editor.setPlainText(text)
        self.app.processEvents()
        self.assertIsNone(dialog._parse_current())  # no script step is made for an Append query
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertEqual(dialog.status_label.text(), _error_text(caught.exception))

    def test_parameter_query_never_gets_a_script_step(self) -> None:
        dialog = PowerQueryMEditorDialog(
            source_candidate(NO_LOGICAL_HEADERS), [], SOURCE_QUERY, parameters={"Limit": "2"},
            source_column_types={name: TYPES[name] for name in NO_LOGICAL_HEADERS},
        )
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        dialog.editor.setPlainText('let\n    Source = #"Sales",\n    Out = Table.Buffer(Source)\nin\n    Out')
        self.app.processEvents()
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertIsNone(dialog._candidate)


class WidenedEditorTests(Fb1Base):
    """Part B: the Advanced Editor (no append, no parameters) also runs a mapped function the translator refuses."""

    def test_type_checked_list_function_runs_on_a_query_with_no_steps(self) -> None:
        dialog = self.editor([], headers=NO_LOGICAL_HEADERS)
        dialog.editor.setPlainText(
            'let\n    Source = #"Sales",\n'
            '    Out = Table.AddColumn(Source, "Biggest", each List.Max({[Units], [Units]}), type number)\nin\n    Out'
        )
        self.app.processEvents()
        self.assertTrue(dialog.done_button.isEnabled(), dialog.status_label.text())
        self.assertEqual(dialog._steps[0]["op"], "m_script")
        self.assertEqual(dialog._parsed_bindings, [])
        self.assertEqual(len(dialog._candidate.rows), len(ROWS))

    def test_engine_refusal_shows_the_translator_error_with_line_and_column(self) -> None:
        dialog = self.editor([], headers=NO_LOGICAL_HEADERS)
        dialog.editor.setPlainText(
            'let\n    Source = #"Sales",\n    Out = Table.Pivot(Source, {"East"}, "Region", "Units")\nin\n    Out'
        )
        self.app.processEvents()
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertIn("Table.Pivot", dialog.status_label.text())
        self.assertIn("(line 3, column 5)", dialog.status_label.text())
        self.assertNotIn("pivot row order", dialog.status_label.text().lower())

    def test_preview_above_the_live_row_limit_enables_done_after_parse(self) -> None:
        with patch.object(power_query_m, "_LIVE_EVALUATION_ROWS", 3):
            dialog = self.editor([], headers=NO_LOGICAL_HEADERS)
        self.assertTrue(dialog._rows_deferred)
        dialog.editor.setPlainText(with_buffer_step(
            'let\n    Source = #"Sales"\nin\n    Source'
        ))
        self.app.processEvents()
        self.assertTrue(dialog._evaluation_timer.isActive())
        dialog._preview_query()
        self.assertTrue(dialog.done_button.isEnabled(), dialog.status_label.text())

    def test_error_cells_are_counted_in_the_status_line(self) -> None:
        dialog = self.editor([], headers=NO_LOGICAL_HEADERS)
        dialog.editor.setPlainText(
            'let\n    Source = #"Sales",\n'
            '    Bad = Table.AddColumn(Source, "Bad", each Number.From([Name]), type number),\n'
            '    Buf = Table.Buffer(Bad)\nin\n    Buf'
        )
        self.app.processEvents()
        self.assertTrue(dialog.done_button.isEnabled(), dialog.status_label.text())
        self.assertIn(f"{len(ROWS)} cells have errors.", dialog.status_label.text())


CSV_BEFORE = (
    "Name,Region,Day,Units,Label,Amount\n"
    "Ada,East,2024-01-15,2,ab-cd,10.5\n"
    "Lin,West,2024-02-01,5,ef-gh,3\n"
    ",East,2024-01-15,7,ij-kl,4\n"
    "Mo,West,2024-03-09,1,mn-op,8\n"
)
CSV_AFTER = CSV_BEFORE + "Zed,East,2024-04-02,3,qr-st,2\n"  # the file changes: one row added


def query_script(body: str) -> str:
    return f'let\n    Source = #"sales",\n    Out = {body}\nin\n    Out'


def column(rows: list[dict], name: str) -> list[str]:
    return [str(row[name]) for row in rows]


class FreshCsvEditorTests(Fb1Base):
    """The Advanced Editor on a freshly loaded CSV with no steps: Close & Apply, save, reopen, refresh."""

    def setUp(self) -> None:
        super().setUp()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.csv = self.root / "sales.csv"
        self.csv.write_text(CSV_BEFORE, encoding="utf-8")

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def run_editor(self, controller: StudioController, script: str) -> tuple[bool, PowerQueryMEditorDialog | None]:
        captured: dict[str, PowerQueryMEditorDialog] = {}

        def accept(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            captured["dialog"] = dialog
            # UX2.4b: import steps are listed first
            dialog.editor.setPlainText(script_on_import_steps(dialog.editor.toPlainText(), script))
            dialog._accept_query()
            return QDialog.DialogCode.Accepted

        with patch.object(PowerQueryMEditorDialog, "exec", new=accept):
            ok = controller.power_query_m_editor_dialog()
        return ok, captured.get("dialog")

    def check_case(self, body: str, key: str, before: list[str], after: list[str], column_name: str) -> None:
        controller = self.controller()
        self.assertTrue(controller._commit_import(self.csv, parse_file(self.csv)))
        ok, dialog = self.run_editor(controller, query_script(body))
        self.assertTrue(ok, dialog.status_label.text() if dialog else "no dialog")
        self.assertEqual(column(controller._rows, column_name), before)
        project = self.root / f"{key}.npa"
        self.assertTrue(controller._save_to(project))
        reopened = self.controller(f"{key}-reopened.ini")
        self.assertTrue(reopened.open_project_path(project))
        self.assertEqual(column(reopened._rows, column_name), before)
        self.csv.write_text(CSV_AFTER, encoding="utf-8")
        reopened.refresh_source()
        self.assertEqual(column(reopened._rows, column_name), after)
        self.csv.write_text(CSV_BEFORE, encoding="utf-8")

    def test_filter_rows_by_date(self) -> None:
        self.check_case(
            "Table.SelectRows(Source, each [Day] > #date(2024, 1, 31))", "date",
            ["Lin", "Mo"], ["Lin", "Mo", "Zed"], "Name",
        )

    def test_custom_column_arithmetic(self) -> None:
        self.check_case(
            'Table.AddColumn(Source, "Total", each [Units] * [Amount], type number)', "arith",
            ["21", "15", "28", "8"], ["21", "15", "28", "8", "6"], "Total",
        )

    def test_custom_column_list_function(self) -> None:
        self.check_case(
            'Table.AddColumn(Source, "Biggest", each List.Max({[Units], [Amount]}), type number)', "list",
            ["10.5", "5", "7", "8"], ["10.5", "5", "7", "8", "3"], "Biggest",
        )

    def test_month_name(self) -> None:
        self.check_case(
            'Table.AddColumn(Source, "Month", each Date.MonthName([Day]), type text)', "month",
            ["January", "February", "January", "March"], ["January", "February", "January", "March", "April"], "Month",
        )

    def test_start_of_month(self) -> None:
        self.check_case(
            'Table.AddColumn(Source, "Start", each Date.StartOfMonth([Day]), type date)', "start",
            ["2024-01-01", "2024-02-01", "2024-01-01", "2024-03-01"],
            ["2024-01-01", "2024-02-01", "2024-01-01", "2024-03-01", "2024-04-01"], "Start",
        )

    def test_group_with_max(self) -> None:
        self.check_case(
            'Table.Group(Source, {"Region"}, {{"Max Units", each List.Max([Units]), type number}})', "group",
            ["7", "5"], ["7", "5"], "Max Units",
        )

    def test_text_before_delimiter(self) -> None:
        self.check_case(
            'Table.AddColumn(Source, "Code", each Text.BeforeDelimiter([Label], "-"), type text)', "before",
            ["ab", "ef", "ij", "mn"], ["ab", "ef", "ij", "mn", "qr"], "Code",
        )

    def test_remove_blank_rows(self) -> None:
        self.check_case(
            'Table.SelectRows(Source, each [Name] <> null and [Name] <> "")', "blank",
            ["Ada", "Lin", "Mo"], ["Ada", "Lin", "Mo", "Zed"], "Name",
        )

    def test_pivot_runs_with_the_measured_row_order(self) -> None:
        # SORT2 pass 1: a pivot with no aggregation sorts the rows by the key columns (Name, Day, Label, Amount), the
        # null name first; the keys are distinct, so no cell repeats and no cell is an error (Power BI answer model)
        controller = self.controller()
        self.assertTrue(controller._commit_import(self.csv, parse_file(self.csv)))
        ok, dialog = self.run_editor(
            controller, query_script('Table.Pivot(Source, {"East"}, "Region", "Units")'),
        )
        self.assertTrue(ok, dialog.status_label.text() if dialog else "no dialog")
        self.assertEqual(column(controller._rows, "Name"), ["", "Ada", "Lin", "Mo"])
        self.assertEqual([row["East"] for row in controller._rows], [7, 2, None, None])
        self.assertEqual(column(controller._rows, "Label"), ["ij-kl", "ab-cd", "ef-gh", "mn-op"])
        steps = controller._project["data_sources"][0]["transform_steps"]
        self.assertIn("Table.Pivot", steps[-1]["script"])


if __name__ == "__main__":
    unittest.main()
