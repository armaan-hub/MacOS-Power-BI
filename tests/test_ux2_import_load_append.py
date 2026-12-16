"""UX2.4b round 5: steps appended to the Advanced Editor text of a Load query (shown with its import steps) are kept.

The import lines stay as they were; the user's extra steps are stored as the plain form plus those steps, exactly like a step
added from the ribbon. Excel and CSV, single-line and multi-line text, Close & Apply, save, reopen.
"""

from __future__ import annotations

import csv
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import PowerQueryMEditorDialog


class AppendedStepsOnLoadQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.csv = self.root / "numbers.csv"
        with self.csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Name", "Amount", "Day"])
            writer.writerows([["a", "10", "2024-01-03"], ["b", "20", "2024-01-04"], ["c", "", "2024-01-05"]])
        self.book = self.root / "book.xlsx"
        from journeys.synthetic import write_multi_sheet_xlsx
        write_multi_sheet_xlsx(self.book)
        patcher = patch("analytics_studio.controller.QMessageBox.critical", new=self._no_box)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    @staticmethod
    def _no_box(_parent, title, text, *args, **kwargs):
        raise AssertionError(f"{title}: {text}")

    def _load(self, kind: str) -> tuple[StudioController, str]:
        controller = StudioController()
        if kind == "csv":
            self.assertTrue(controller._commit_import(self.csv, parse_file(self.csv)))
        else:
            candidate = parse_file(self.book, options={"sheet_name": "Sales", "header_row": 1})
            self.assertTrue(controller._commit_import(self.book, candidate))
        return controller, controller._project["data_sources"][0]["id"]

    @staticmethod
    def _append(text: str, step_line: str, *, single_line: bool) -> str:
        head, separator, tail = text.partition("\nin\n")
        assert separator, text
        last = tail.strip()
        step_line = step_line.replace("PREV", last)
        multi = f"{head},\n    Extra = {step_line}\nin\n    Extra"
        if not single_line:
            return multi
        return " ".join(line.strip() for line in multi.split("\n"))

    def _edit_and_apply(self, controller: StudioController, source_id: str, step_line: str, single_line: bool) -> bool:
        def run(dialog: TransformDataDialog) -> int:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))

            def edit(editor: PowerQueryMEditorDialog) -> QDialog.DialogCode:
                editor.editor.setPlainText(self._append(editor.editor.toPlainText(), step_line, single_line=single_line))
                self.assertTrue(editor.done_button.isEnabled(), editor.status_label.text())
                editor._accept_query()
                return QDialog.DialogCode.Accepted

            with patch.object(PowerQueryMEditorDialog, "exec", new=edit):
                dialog._open_advanced_editor()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=run):
            return controller.transform_data_dialog()

    def _check(self, kind: str, single_line: bool, step_line: str, headers_after, steps_after, rows_after) -> None:
        controller, source_id = self._load(kind)
        before_headers = list(controller._loaded_candidates[source_id].headers)
        before_rows = list(controller._loaded_candidates[source_id].rows)
        applied = self._edit_and_apply(controller, source_id, step_line, single_line)
        self.assertTrue(applied, controller.statusMessage)
        self.assertNotIn("Source settings must preserve", controller.statusMessage)
        stored = next(s for s in controller._project["data_sources"] if s["id"] == source_id)
        expected_steps = steps_after(before_headers)
        self.assertEqual(stored["transform_steps"], expected_steps)  # the plain form plus the user's step
        self.assertNotIn("raw_rows", stored["parser_options"])
        expected_headers = headers_after(before_headers)
        self.assertEqual(list(controller._loaded_candidates[source_id].headers), expected_headers)
        self.assertEqual(controller._loaded_candidates[source_id].rows, rows_after(before_headers, before_rows))
        project_path = self.root / f"{kind}.npa"
        self.assertTrue(controller._save_to(project_path))
        reopened = StudioController()
        with patch.object(StudioController, "_confirm_replace_project", return_value=True):
            self.assertTrue(reopened.open_project_path(project_path))
        reopened_id = reopened._project["data_sources"][0]["id"]
        self.assertEqual(list(reopened._loaded_candidates[reopened_id].headers), expected_headers)
        self.assertEqual(reopened._loaded_candidates[reopened_id].rows, rows_after(before_headers, before_rows))
        self.assertEqual(reopened._project["data_sources"][0]["transform_steps"], expected_steps)

    def _rename_case(self, kind: str, single_line: bool) -> None:
        def step_line_for(first: str) -> str:
            return f'Table.RenameColumns(PREV, {{{{"{first}", "Renamed1"}}}})'
        controller, _ = self._load(kind)
        first = list(controller._loaded_candidates[controller._project["data_sources"][0]["id"]].headers)[0]
        self._check(
            kind, single_line, step_line_for(first),
            lambda h: ["Renamed1", *h[1:]],
            lambda h: [{"op": "rename_column", "column": first, "new_name": "Renamed1"}],
            lambda h, rows: [{("Renamed1" if k == first else k): v for k, v in row.items()} for row in rows],
        )

    def _remove_case(self, kind: str, single_line: bool) -> None:
        controller, _ = self._load(kind)
        first = list(controller._loaded_candidates[controller._project["data_sources"][0]["id"]].headers)[0]
        self._check(
            kind, single_line, f'Table.RemoveColumns(PREV, {{"{first}"}})',
            lambda h: h[1:],
            lambda h: [{"op": "remove_column", "column": first}],
            lambda h, rows: [{k: v for k, v in row.items() if k != first} for row in rows],
        )

    def _select_case(self, kind: str, single_line: bool) -> None:
        controller, _ = self._load(kind)
        loaded = controller._loaded_candidates[controller._project["data_sources"][0]["id"]]
        first = list(loaded.headers)[0]
        keep = loaded.rows[0][first]
        self._check(
            kind, single_line, f'Table.SelectRows(PREV, each [{first}] = "{keep}")',
            lambda h: h,
            lambda h: [{"op": "filter_rows", "column": first, "operator": "equals", "value": str(keep)}],
            lambda h, rows: [row for row in rows if str(row[first]) == str(keep)],
        )

    def test_csv_rename_multi(self) -> None: self._rename_case("csv", False)
    def test_csv_rename_single(self) -> None: self._rename_case("csv", True)
    def test_csv_remove_multi(self) -> None: self._remove_case("csv", False)
    def test_csv_remove_single(self) -> None: self._remove_case("csv", True)
    def test_csv_select_multi(self) -> None: self._select_case("csv", False)
    def test_csv_select_single(self) -> None: self._select_case("csv", True)
    def test_excel_rename_multi(self) -> None: self._rename_case("excel", False)
    def test_excel_rename_single(self) -> None: self._rename_case("excel", True)
    def test_excel_remove_multi(self) -> None: self._remove_case("excel", False)
    def test_excel_remove_single(self) -> None: self._remove_case("excel", True)
    def test_excel_select_multi(self) -> None: self._select_case("excel", False)
    def test_excel_select_single(self) -> None: self._select_case("excel", True)

    def _one_line_script_case(self, kind: str) -> None:
        controller, source_id = self._load(kind)
        loaded = controller._loaded_candidates[source_id]
        first = list(loaded.headers)[0]
        keep = loaded.rows[0][first]
        name = controller._project["model"]["tables"][0]["name"]
        script = f'let Source = #"{name}", Kept = Table.SelectRows(Source, each [{first}] = "{keep}") in Kept'

        def run(dialog: TransformDataDialog) -> int:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))

            def edit(editor: PowerQueryMEditorDialog) -> QDialog.DialogCode:
                editor.editor.setPlainText(script)
                self.assertTrue(editor.done_button.isEnabled(), editor.status_label.text())
                editor._accept_query()
                return QDialog.DialogCode.Accepted

            with patch.object(PowerQueryMEditorDialog, "exec", new=edit):
                dialog._open_advanced_editor()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=run):
            self.assertTrue(controller.transform_data_dialog(), controller.statusMessage)
        stored = next(s for s in controller._project["data_sources"] if s["id"] == source_id)
        self.assertEqual(
            stored["transform_steps"],
            [{"op": "filter_rows", "column": first, "operator": "equals", "value": str(keep)}],
        )
        self.assertEqual(
            controller._loaded_candidates[source_id].rows,
            [row for row in loaded.rows if str(row[first]) == str(keep)],
        )

    def test_csv_one_line_script_on_the_query(self) -> None: self._one_line_script_case("csv")
    def test_excel_one_line_script_on_the_query(self) -> None: self._one_line_script_case("excel")


if __name__ == "__main__":
    unittest.main()
