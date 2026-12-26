"""UX2.3: Transform Data on an Excel sheet or a CSV file starts with Source, Navigation, Promoted Headers, Changed Type.

Real StudioController and real Navigator/Transform Data dialogs, offscreen; synthetic files in a temp folder only.
"""

from __future__ import annotations

import copy
import csv
import datetime
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import openpyxl
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.import_preview_dialog import FileImportPreviewDialog
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import (
    PowerQueryMEditorDialog,
    PowerQueryMScriptError,
    m_script_matches_steps,
    parse_m_script,
    steps_to_m_script,
)
from analytics_studio.project import validate_project
from analytics_studio.transformations import (
    TransformationError,
    apply_transformations,
    column_types_after_steps,
    validate_steps,
)
from tests.hide_windows import hide_new_windows  # noqa: F401  (autouse)

SALES_HEADER = ["Name", "Amount", "Price", "Day", "Code", "Flag"]


def _write_sales(path: Path) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet.append(SALES_HEADER)
    for i in range(5):
        sheet.append([f"n{i}", i, i + 0.5, datetime.date(2024, 1, i + 1), f"00{i}", i % 2 == 0])
    costs = book.create_sheet("Costs")
    for row in ([["Costs by region"], [], ["Region", "Cost"]] + [[f"Region {c}", 10 + i] for i, c in enumerate("ABCD")]):
        costs.append(row)
    book.save(path)


class ImportStepsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.book = self.root / "book.xlsx"
        _write_sales(self.book)
        self.csv = self.root / "orders.csv"
        with self.csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Name", "Amount", "Day"])
            writer.writerows([["a", "10", "2024-01-03"], ["b", "20", "2024-01-04"], ["c", "", "2024-01-05"]])

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _wait_for_preview(self, dialog: FileImportPreviewDialog) -> None:
        deadline = time.monotonic() + 15
        while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        for _ in range(5):
            self.app.processEvents()
        self.assertTrue(dialog.import_button.isEnabled())

    def _transform(self, path: Path, *, kind: str, sheet: str | None = None, accept: bool = False):
        """Drive Navigator -> Transform Data; return the controller and what the editor showed."""
        controller = StudioController()
        seen: dict[str, object] = {}

        def navigator(dialog: FileImportPreviewDialog) -> int:
            dialog.show()
            self._wait_for_preview(dialog)
            if sheet is not None:
                dialog.sheet_combo.setCurrentText(sheet)
                self._wait_for_preview(dialog)
            dialog.transform_button.click()
            deadline = time.monotonic() + 15
            while dialog.result() != QDialog.DialogCode.Accepted and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.assertEqual(dialog.selected_action, "transform")
            return QDialog.DialogCode.Accepted

        def editor(dialog: TransformDataDialog) -> int:
            state = next(iter(dialog._query_states.values()))
            seen["labels"] = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
            seen["steps"] = copy.deepcopy(dialog._steps)
            seen["preview"] = dialog._preview_candidate
            seen["source_options"] = dict(state["source_candidate"].options)
            seen["empty_visible"] = dialog.steps_empty_label.isVisible()
            seen["editor"] = dialog
            if accept:
                dialog._accept_candidate()
                return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected
            return QDialog.DialogCode.Rejected

        def no_message_box(_parent, title, text, *args, **kwargs):
            raise AssertionError(f"{title}: {text}")  # a modal box would block this offscreen run

        with (
            patch.object(FileImportPreviewDialog, "exec", new=navigator),
            patch.object(TransformDataDialog, "exec", new=editor),
            patch("PySide6.QtWidgets.QMessageBox.critical", new=no_message_box),
            patch("analytics_studio.controller.QMessageBox.critical", new=no_message_box),
            patch("analytics_studio.controller.QMessageBox.warning", new=no_message_box),
        ):
            result = controller._import_file_path(path, expected_kind=kind)
        return controller, seen, result

    # 1
    def test_excel_sheet_lists_source_navigation_promoted_headers_changed_type(self) -> None:
        controller, seen, result = self._transform(self.book, kind="excel", sheet="Sales", accept=True)
        self.assertTrue(result)
        self.assertEqual(seen["labels"], ["Source", "Navigation", "Promoted Headers", "Changed Type"])
        self.assertEqual([step["op"] for step in seen["steps"]], ["promote_headers", "transform_column_types"])
        self.assertEqual(len(seen["steps"][1]["columns"]), len(SALES_HEADER))

        load = StudioController()
        self.assertTrue(load._commit_import(self.book, parse_file(self.book, options={"sheet_name": "Sales", "header_row": 1})))
        load_table = load._project["model"]["tables"][0]
        table = controller._project["model"]["tables"][0]
        self.assertEqual(list(table["column_types"]), list(load_table["column_types"]))
        self.assertEqual(table["column_types"], load_table["column_types"])
        source = controller._project["data_sources"][0]
        self.assertEqual([step["op"] for step in source["transform_steps"]], ["promote_headers", "transform_column_types"])
        self.assertEqual(list(controller._headers), SALES_HEADER)
        self.assertEqual(controller._rows, load._rows)

    # 2
    def test_costs_sheet_with_title_row_promotes_the_title_row(self) -> None:
        _controller, seen, _result = self._transform(self.book, kind="excel", sheet="Costs")
        self.assertEqual(seen["labels"], ["Source", "Navigation", "Promoted Headers", "Changed Type"])
        preview = seen["preview"]
        # UX3.1: Power BI names the blank (null) header "Column2" (user's Power BI screens, briefs/UX1_7_import_steps_survey.md;
        # from docs, not measured).
        self.assertEqual(preview.headers, ["Costs by region", "Column2"])
        self.assertEqual(preview.row_count, 6)
        pairs = dict(map(tuple, seen["steps"][1]["columns"]))
        self.assertEqual(pairs, {"Costs by region": "text", "Column2": "text"})

    def test_all_null_column_gets_type_any(self) -> None:
        path = self.root / "nulls.xlsx"
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Gaps"
        sheet.append(["A", "Empty", "B"])
        sheet.append(["x", None, 1])
        sheet.append(["y", None, 2])
        book.save(path)
        _controller, seen, _result = self._transform(path, kind="excel")
        pairs = dict(map(tuple, seen["steps"][1]["columns"]))
        self.assertEqual(pairs["Empty"], "any")
        self.assertEqual(pairs["B"], "whole_number")

    # 3
    def test_csv_lists_source_promoted_headers_changed_type(self) -> None:
        controller, seen, result = self._transform(self.csv, kind="csv", accept=True)
        self.assertTrue(result)
        self.assertEqual(seen["labels"], ["Source", "Promoted Headers", "Changed Type"])
        self.assertEqual(seen["source_options"]["has_header"], False)
        pairs = dict(map(tuple, seen["steps"][1]["columns"]))
        self.assertEqual(pairs, {"Name": "text", "Amount": "whole_number", "Day": "date"})
        self.assertEqual(list(controller._headers), ["Name", "Amount", "Day"])
        self.assertEqual(len(controller._rows), 3)

    def test_generated_rows_are_read_only_and_show_the_m(self) -> None:
        _controller, seen, _result = self._transform(self.book, kind="excel", sheet="Sales")
        editor = seen["editor"]
        for row in (0, 1):
            editor.step_list.setCurrentRow(row)
            self.app.processEvents()
            self.assertFalse(editor.remove_button.isEnabled())
            self.assertFalse(editor.up_button.isEnabled())
            self.assertFalse(editor.down_button.isEnabled())
            self.assertTrue(editor.step_list.item(row).toolTip())
        editor.step_list.setCurrentRow(0)
        self.assertIn("Excel.Workbook(File.Contents(", editor.formula_bar.text())
        self.assertIn(str(self.book), editor.formula_bar.text())
        self.assertEqual(editor.preview.model().rowCount(), 6)  # the raw rows: the header row and 5 data rows
        editor.step_list.setCurrentRow(1)
        self.assertIn('Source{[Item="Sales",Kind="Sheet"]}[Data]', editor.formula_bar.text())
        editor.step_list.setCurrentRow(3)
        self.assertIn("Table.TransformColumnTypes(", editor.formula_bar.text())

    def test_right_click_on_a_generated_row_shows_a_disabled_reason_not_an_empty_menu(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QMenu

        _controller, seen, _result = self._transform(self.book, kind="excel", sheet="Sales")
        editor = seen["editor"]
        editor.show()
        for row in (0, 1):
            shown: list[tuple[str, bool]] = []

            def read_and_close() -> None:
                menu = QApplication.activePopupWidget()
                if isinstance(menu, QMenu):
                    shown.extend((action.text(), action.isEnabled()) for action in menu.actions())
                    menu.close()

            rect = editor.step_list.visualItemRect(editor.step_list.item(row))
            QTimer.singleShot(200, read_and_close)
            editor._show_step_context_menu(rect.center())
            self.assertEqual(len(shown), 1, shown)
            self.assertTrue(shown[0][0].startswith("Cannot delete:"))
            self.assertFalse(shown[0][1])

    def test_advanced_editor_text_has_the_import_source_and_round_trips(self) -> None:
        from analytics_studio.import_steps import import_display_rows

        _controller, seen, _result = self._transform(self.book, kind="excel", sheet="Sales")
        editor = seen["editor"]
        record = next(iter(editor._query_states.values()))["source_record"]
        rows = import_display_rows(record)
        self.assertEqual([name for name, _m in rows], ["Source", "Navigation"])
        script = steps_to_m_script(
            seen["steps"], "Sales", source_preamble=rows,
        )
        self.assertIn("Source = Excel.Workbook(File.Contents(", script)
        self.assertIn('Navigation = Source{[Item="Sales",Kind="Sheet"]}[Data]', script)
        self.assertIn("Table.PromoteHeaders(Navigation, [PromoteAllScalars=true])", script)
        self.assertEqual(script.count("Table.TransformColumnTypes("), 1)
        self.assertTrue(m_script_matches_steps(script, "Sales", seen["steps"], source_preamble=rows))
        parsed = parse_m_script(script, "Sales", source_preamble=rows)
        # UX2.3 round 2: the one Changed Type reads back as ONE transform_column_types step
        self.assertEqual([step["op"] for step in parsed], ["promote_headers", "transform_column_types"])
        self.assertEqual(parsed[1:], seen["steps"][1:])
        with self.assertRaises(PowerQueryMScriptError):  # without the preamble the import source is not a query reference
            parse_m_script(script, "Sales")
        edited = script.replace('Navigation = Source{[Item="Sales"', 'Navigation = Source{[Item="Other"')
        with self.assertRaises(PowerQueryMScriptError):
            parse_m_script(edited, "Sales", source_preamble=rows)

        # the real Advanced Editor shows the same text, and an unchanged text is not an edit
        shown: dict[str, object] = {}

        def advanced(dialog) -> int:
            shown["text"] = dialog.editor.toPlainText()
            shown["edited"] = dialog.is_edited()
            return QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=advanced):
            editor._open_advanced_editor()
        self.assertEqual(shown["text"], script)
        self.assertFalse(shown["edited"])

    def test_an_advanced_editor_edit_keeps_one_changed_type_step(self) -> None:
        _controller, seen, _result = self._transform(self.book, kind="excel", sheet="Sales")
        editor = seen["editor"]
        shown: dict[str, str] = {}

        def edit_and_done(dialog) -> int:
            shown["before"] = dialog.editor.toPlainText()
            lines = shown["before"].splitlines()
            last_step = next(
                line.split("=")[0].strip() for line in reversed(lines[:-2]) if "=" in line
            )
            body = [line for line in lines[:-2]]
            body[-1] = body[-1].rstrip(",") + ","
            body.append(f'    #"Removed Columns" = Table.RemoveColumns({last_step}, {{"Flag"}})')
            body.extend(["in", '    #"Removed Columns"'])
            dialog.editor.setPlainText("\n".join(body))
            self.assertTrue(dialog.done_button.isEnabled())
            dialog.done_button.click()
            return dialog.result()

        with patch.object(PowerQueryMEditorDialog, "exec", new=edit_and_done):
            editor._open_advanced_editor()
        self.assertIn("Table.TransformColumnTypes(", shown["before"])
        self.assertEqual(
            [step["op"] for step in editor._steps], ["promote_headers", "transform_column_types", "remove_column"]
        )
        self.assertEqual(editor._steps[1]["columns"][0][0], "Name")
        self.assertEqual(len(editor._steps[1]["columns"]), len(SALES_HEADER))
        labels = [editor.step_list.item(i).text() for i in range(editor.step_list.count())]
        self.assertEqual(sum(1 for label in labels if label.startswith("Changed Type")), 1)

    # 4
    def test_transform_column_types_op(self) -> None:
        steps = [{"op": "transform_column_types", "columns": [["Name", "text"], ["Amount", "whole_number"], ["Price", "any"]]}]
        validated = validate_steps(steps)
        self.assertEqual(validated, steps)
        script = steps_to_m_script(validated, "Q")
        self.assertEqual(script.count("Table.TransformColumnTypes("), 1)
        self.assertIn('{{"Name", type text}, {"Amount", Int64.Type}, {"Price", type any}}', script)
        raw = parse_file(self.csv, options={"has_header": True})
        table = apply_transformations(raw, [{"op": "transform_column_types", "columns": [["Amount", "whole_number"], ["Day", "date"]]}])
        self.assertEqual(table.rows[0]["Amount"], 10)
        self.assertEqual(table.rows[0]["Day"], datetime.date(2024, 1, 3))
        self.assertEqual(
            column_types_after_steps(raw.headers, validate_steps([{"op": "transform_column_types", "columns": [["Amount", "whole_number"]]}]),
                                     initial_types={h: "text" for h in raw.headers})["Amount"],
            "whole_number",
        )
        for bad in (
            {"op": "transform_column_types", "columns": []},
            {"op": "transform_column_types", "columns": [["A", "nope"]]},
            {"op": "transform_column_types", "columns": [["A", "text"], ["A", "text"]]},
            {"op": "transform_column_types", "columns": [["", "text"]]},
            {"op": "transform_column_types", "columns": ["A"]},
            {"op": "transform_column_types"},
        ):
            with self.assertRaises(TransformationError):
                validate_steps([bad])
        # UX2.3 round 2: a Changed Type with two or more columns reads back as one step; a single pair stays convert_type
        self.assertEqual(
            parse_m_script(script, "Q"),
            [{"op": "transform_column_types", "columns": [["Name", "text"], ["Amount", "whole_number"], ["Price", "any"]]}],
        )
        self.assertEqual(
            parse_m_script('let Source = #"Q", T = Table.TransformColumnTypes(Source, {{"Name", type text}}) in T', "Q"),
            [{"op": "convert_type", "column": "Name", "type": "text"}],
        )
        self.assertTrue(m_script_matches_steps(script, "Q", validated))

    def test_save_and_reopen_keeps_the_steps_and_deleting_promote_shows_the_step_error(self) -> None:
        controller, seen, _result = self._transform(self.book, kind="excel", sheet="Sales", accept=True)
        target = self.root / "p.npa"
        self.assertTrue(controller._save_to(target))
        reopened = StudioController()
        with patch.object(StudioController, "_confirm_replace_project", return_value=True):
            self.assertTrue(reopened.open_project_path(target))
        source = reopened._project["data_sources"][0]
        self.assertEqual(source["transform_steps"], seen["steps"])
        self.assertEqual(reopened._headers, SALES_HEADER)
        raw = parse_file(self.book, options={"sheet_name": "Sales", "header_row": None, "raw_rows": True})
        without_promote = [seen["steps"][1]]
        with self.assertRaises(TransformationError):
            apply_transformations(raw, without_promote)

    def test_deleting_promoted_headers_first_shows_the_step_error_like_any_step(self) -> None:
        _controller, seen, _result = self._transform(self.book, kind="excel", sheet="Sales")
        editor = seen["editor"]
        editor._select_step_row(0)
        self.assertTrue(editor.remove_button.isEnabled())
        editor.remove_button.click()
        # UX3.2 (DT-002): the delete is not refused (from docs, not measured); the later step is the one in error
        self.assertEqual([step["op"] for step in editor._steps], ["transform_column_types"])
        self.assertIsNotNone(editor._step_error)
        self.assertIn("Changed Type", editor.error_label.text())
        # UX16.3 OI-308 (expectation change, listed apart): Power BI's text for a Changed Type naming a missing column
        self.assertIn("wasn't found", editor.error_label.text())
        # deleting the errored step makes every step work again
        editor._select_step_row(0)
        editor.remove_button.click()
        self.assertIsNone(editor._step_error)
        self.assertEqual(editor._steps, [])
        self.assertEqual(
            [editor.step_list.item(i).text() for i in range(editor.step_list.count())], ["Source", "Navigation"]
        )

    # 5
    def test_old_project_with_no_steps_opens_with_no_added_steps(self) -> None:
        load = StudioController()
        self.assertTrue(load._commit_import(self.book, parse_file(self.book, options={"sheet_name": "Sales", "header_row": 1})))
        target = self.root / "old.npa"
        self.assertTrue(load._save_to(target))
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(data["data_sources"][0]["transform_steps"], [])
        reopened = StudioController()
        with patch.object(StudioController, "_confirm_replace_project", return_value=True):
            self.assertTrue(reopened.open_project_path(target))
        self.assertEqual(reopened._project["data_sources"][0]["transform_steps"], [])
        seen: dict[str, object] = {}

        def editor(dialog: TransformDataDialog) -> int:
            seen["labels"] = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
            seen["steps"] = copy.deepcopy(dialog._steps)
            return QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=editor):
            reopened.transform_data_dialog()
        # UX2.4b: import steps are listed first (the stored steps stay [], asserted above and after the dialog)
        self.assertEqual([step["op"] for step in seen["steps"]], ["promote_headers", "transform_column_types"])
        self.assertEqual(seen["labels"], ["Source", "Navigation", "Promoted Headers", "Changed Type"])
        self.assertEqual(reopened._project["data_sources"][0]["transform_steps"], [])
        validate_project(json.loads(target.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
