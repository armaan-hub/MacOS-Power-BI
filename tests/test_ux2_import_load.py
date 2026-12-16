"""UX2.4b: Load of an Excel sheet or a CSV file shows the same steps Transform Data shows for an import (UX2.3).

Load stores the plain parse (header row 1 / a CSV header, no stored steps); the query shows Source, Navigation (Excel only),
Promoted Headers and Changed Type on top of it, and Close & Apply stores the plain form again while they are unchanged.

Real StudioController, offscreen, synthetic files in a temp folder only. The model tables must equal the
plain parse: header row 1 (CSV: with a header).
"""

from __future__ import annotations

import csv
import os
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
from analytics_studio.import_steps import import_display_rows
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.transformations import apply_transformations
from journeys.synthetic import write_multi_sheet_xlsx


def _shown_cells(rows):
    """The cell values as the model shows them: blank text and null are one thing, the rest compare as text."""
    return [{k: (None if v in (None, "") else str(v)) for k, v in row.items()} for row in rows]


def _reference(path: Path, options: dict):
    plain = parse_file(path, options=options)
    return plain.headers, plain.rows


class ImportLoadStepsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.book = self.root / "book.xlsx"
        write_multi_sheet_xlsx(self.book)
        self.csv = self.root / "orders.csv"
        with self.csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Name", "Region", "Note"])
            writer.writerows([["a", "North", "first"], ["b", "South", "second"], ["c", "", "third"]])
        self.numbers_csv = self.root / "numbers.csv"
        with self.numbers_csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Name", "Amount", "Day"])
            writer.writerows([["a", "10", "2024-01-03"], ["b", "20", "2024-01-04"], ["c", "", "2024-01-05"]])
        patcher = patch("analytics_studio.controller.QMessageBox.critical", new=self._no_box)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    @staticmethod
    def _no_box(_parent, title, text, *args, **kwargs):
        raise AssertionError(f"{title}: {text}")

    def _load_book(self, controller: StudioController, options_for) -> None:
        for sheet in ("Sales", "Costs", "Targets"):
            candidate = parse_file(self.book, options=options_for(sheet))
            self.assertTrue(controller._commit_import(self.book, candidate))

    def _shown(self, controller: StudioController):
        """The import steps and the Applied Steps rows Transform data lists for every query, by source id."""
        seen: dict[str, list[str]] = {}
        imports: dict[str, list[str]] = {}

        def look(dialog: TransformDataDialog) -> int:
            for query_id in dialog._query_order:
                dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
                seen[query_id] = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
                imports[query_id] = [step["op"] for step in controller._presented_imports.get(query_id, {}).get("import_steps", [])]
            return QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=look):
            controller.transform_data_dialog()
        return seen, imports

    def _tables(self, controller: StudioController):
        return {
            t["name"]: (list(controller._loaded_candidates[t["source_id"]].headers), controller._loaded_candidates[t["source_id"]].rows)
            for t in controller._project["model"]["tables"]
        }

    # 1
    def test_excel_load_shows_the_import_steps_and_the_model_table_is_unchanged(self) -> None:
        controller = StudioController()
        self._load_book(controller, lambda sheet: {"sheet_name": sheet, "header_row": 1})
        sources = controller._project["data_sources"]
        self.assertEqual(len(sources), 3)
        labels, imports = self._shown(controller)
        for source in sources:
            sheet = source["parser_options"]["sheet_name"]
            headers, rows = _reference(self.book, {"sheet_name": sheet, "header_row": 1})
            # stored: the plain parse, no steps
            self.assertEqual(source["parser_options"].get("header_row"), 1)
            self.assertNotIn("raw_rows", source["parser_options"])
            self.assertEqual(source["transform_steps"], [])
            # shown: Source, Navigation, Promoted Headers, Changed Type
            self.assertEqual(labels[source["id"]], ["Source", "Navigation", "Promoted Headers", "Changed Type"])
            self.assertEqual(imports[source["id"]], ["promote_headers", "transform_column_types"])
            table = next(t for t in controller._project["model"]["tables"] if t["source_id"] == source["id"])
            self.assertEqual(list(table["column_types"]), headers)
            loaded = controller._loaded_candidates[source["id"]]
            self.assertEqual(list(loaded.headers), headers)
            self.assertEqual(_shown_cells(loaded.rows), _shown_cells(rows))

    def test_csv_load_shows_the_import_steps_and_the_model_table_is_unchanged(self) -> None:
        controller = StudioController()
        self.assertTrue(controller._commit_import(self.csv, parse_file(self.csv)))
        source = controller._project["data_sources"][0]
        self.assertIs(source["parser_options"]["has_header"], True)
        self.assertEqual(source["transform_steps"], [])
        labels, imports = self._shown(controller)
        self.assertEqual(labels[source["id"]], ["Source", "Promoted Headers", "Changed Type"])
        self.assertEqual(imports[source["id"]], ["promote_headers", "transform_column_types"])
        headers, rows = _reference(self.csv, {})
        self.assertEqual(list(controller._headers), headers)
        self.assertEqual(_shown_cells(controller._rows), _shown_cells(rows))
        self.assertEqual(
            controller._project["model"]["tables"][0]["column_types"],
            {"Name": "text", "Region": "text", "Note": "text"},
        )

    def test_csv_with_number_and_date_columns_shows_the_steps_and_keeps_the_table(self) -> None:
        # the common CSV (a number and a date column): the model table is what Load always built (cells as read, types
        # inferred from them) and the query lists Source, Promoted Headers, Changed Type
        controller = StudioController()
        self.assertTrue(controller._commit_import(self.numbers_csv, parse_file(self.numbers_csv)))
        source = controller._project["data_sources"][0]
        self.assertEqual(source["transform_steps"], [])
        labels, imports = self._shown(controller)
        self.assertEqual(labels[source["id"]], ["Source", "Promoted Headers", "Changed Type"])
        types = {"Name": "text", "Amount": "whole_number", "Day": "date"}
        self.assertEqual(controller._project["model"]["tables"][0]["column_types"], types)
        headers, rows = _reference(self.numbers_csv, {})
        self.assertEqual(controller._headers, headers)
        self.assertEqual(controller._rows, rows)
        project_path = self.root / "numbers.npa"
        self.assertTrue(controller._save_to(project_path))
        reopened = StudioController()
        with patch.object(StudioController, "_confirm_replace_project", return_value=True):
            self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual(reopened._rows, rows)
        self.assertEqual(reopened._project["data_sources"][0]["transform_steps"], [])
        labels, _imports = self._shown(reopened)
        self.assertEqual(labels[reopened._project["data_sources"][0]["id"]], ["Source", "Promoted Headers", "Changed Type"])

    def test_a_step_added_after_load_keeps_numbers_and_dates_through_close_apply_save_and_reopen(self) -> None:
        controller = StudioController()
        self.assertTrue(controller._commit_import(self.numbers_csv, parse_file(self.numbers_csv)))
        source_id = controller._project["data_sources"][0]["id"]
        headers, rows = _reference(self.numbers_csv, {})
        rename = {"op": "rename_column", "column": "Amount", "new_name": "Total"}

        def add_rename(dialog: TransformDataDialog) -> int:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
            state = dialog._query_states[source_id]
            imports = list(controller._presented_imports[source_id]["import_steps"])
            self.assertEqual(state["steps"], imports)
            state["steps"] = [*imports, rename]
            state["preview_candidate"] = apply_transformations(
                state["source_candidate"], state["steps"], initial_types=state.get("source_column_types") or None,
            )
            dialog._save_active_query_state = lambda: None
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=add_rename):
            self.assertTrue(controller.transform_data_dialog(), controller.statusMessage)
        stored = controller._project["data_sources"][0]
        self.assertEqual(stored["transform_steps"], [rename])  # the plain form plus the user's step
        self.assertIs(stored["parser_options"]["has_header"], True)
        expected_headers = ["Name", "Total", "Day"]
        self.assertEqual(controller._headers, expected_headers)
        self.assertEqual(controller._project["model"]["tables"][0]["column_types"], {"Name": "text", "Total": "whole_number", "Day": "date"})
        project_path = self.root / "renamed.npa"
        self.assertTrue(controller._save_to(project_path))
        reopened = StudioController()
        with patch.object(StudioController, "_confirm_replace_project", return_value=True):
            self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual(reopened._headers, expected_headers)
        self.assertEqual(reopened._rows, [{"Name": r["Name"], "Total": r["Amount"], "Day": r["Day"]} for r in rows])
        self.assertEqual(reopened._project["model"]["tables"][0]["column_types"], {"Name": "text", "Total": "whole_number", "Day": "date"})
        labels, imports = self._shown(reopened)
        reopened_id = reopened._project["data_sources"][0]["id"]
        self.assertEqual(labels[reopened_id], ["Source", "Promoted Headers", "Changed Type", "Renamed Columns"])
        self.assertEqual(imports[reopened_id], ["promote_headers", "transform_column_types"])

    def test_costs_sheet_with_a_title_row_shows_the_steps(self) -> None:
        controller = StudioController()
        self._load_book(controller, lambda sheet: {"sheet_name": sheet, "header_row": 1})
        source = next(s for s in controller._project["data_sources"] if s["parser_options"]["sheet_name"] == "Costs")
        labels, imports = self._shown(controller)
        self.assertEqual(labels[source["id"]], ["Source", "Navigation", "Promoted Headers", "Changed Type"])
        self.assertEqual(imports[source["id"]], ["promote_headers", "transform_column_types"])
        headers, rows = _reference(self.book, {"sheet_name": "Costs", "header_row": 1})
        loaded = controller._loaded_candidates[source["id"]]
        self.assertEqual(list(loaded.headers), headers)
        self.assertEqual(len(loaded.rows), len(rows))

    def test_reimport_of_the_same_file_finds_the_same_source(self) -> None:
        controller = StudioController()
        self._load_book(controller, lambda sheet: {"sheet_name": sheet, "header_row": 1})
        ids = [s["id"] for s in controller._project["data_sources"]]
        self._load_book(controller, lambda sheet: {"sheet_name": sheet, "header_row": 1})
        self.assertEqual([s["id"] for s in controller._project["data_sources"]], ids)
        self.assertEqual(len(controller._project["model"]["tables"]), 3)
        self.assertEqual([s["transform_steps"] for s in controller._project["data_sources"]], [[], [], []])
        self.assertTrue(controller._commit_import(self.csv, parse_file(self.csv)))
        self.assertTrue(controller._commit_import(self.csv, parse_file(self.csv)))
        self.assertEqual(len([s for s in controller._project["data_sources"] if s["kind"] == "csv"]), 1)
        self.assertEqual(len(controller._project["model"]["tables"]), 4)
        self.assertEqual(
            controller._source_id_for_path(
                self.book, kind="excel", parser_options={"sheet_name": "Costs", "header_row": 1},
            ),
            next(s["id"] for s in controller._project["data_sources"] if s["parser_options"].get("sheet_name") == "Costs"),
        )

    # 3
    def test_auto_header_and_other_header_rows_keep_the_plain_path(self) -> None:
        controller = StudioController()
        self.assertTrue(controller._commit_import(self.book, parse_file(self.book, options={"sheet_name": "Costs", "header_row": None})))
        self.assertTrue(controller._commit_import(self.book, parse_file(self.book, options={"sheet_name": "Sales", "header_row": 2})))
        for source in controller._project["data_sources"]:
            self.assertEqual(source["transform_steps"], [])
            self.assertNotIn("raw_rows", source["parser_options"])
            self.assertEqual(import_display_rows(source), [])
        labels, imports = self._shown(controller)
        for source in controller._project["data_sources"]:
            self.assertEqual(labels[source["id"]], [])  # shown plain: no import steps
            self.assertEqual(imports[source["id"]], [])
        no_header = StudioController()
        self.assertTrue(no_header._commit_import(self.csv, parse_file(self.csv, options={"has_header": False})))
        self.assertEqual(no_header._project["data_sources"][0]["transform_steps"], [])

    # 4
    def test_save_reopen_and_close_and_apply_give_the_same_tables(self) -> None:
        controller = StudioController()
        self._load_book(controller, lambda sheet: {"sheet_name": sheet, "header_row": 1})
        self.assertTrue(controller._commit_import(self.csv, parse_file(self.csv)))
        before = self._tables(controller)
        target = self.root / "p.npa"
        self.assertTrue(controller._save_to(target))
        reopened = StudioController()
        with patch.object(StudioController, "_confirm_replace_project", return_value=True):
            self.assertTrue(reopened.open_project_path(target))
        self.assertEqual(self._tables(reopened), before)
        for source in reopened._project["data_sources"]:
            self.assertEqual(source["transform_steps"], [])

        def close_and_apply(dialog) -> int:
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=close_and_apply):
            reopened.transform_data_dialog()
        self.assertEqual(self._tables(reopened), before)
        for source in reopened._project["data_sources"]:
            self.assertEqual(source["transform_steps"], [])  # the plain form again: the import steps were unchanged
            self.assertNotIn("raw_rows", source["parser_options"])
        self.assertEqual(len(reopened._project["data_sources"]), 4)


if __name__ == "__main__":
    unittest.main()
