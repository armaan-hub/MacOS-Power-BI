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
            applied = reopened.transform_data_dialog()
        self.assertTrue(applied, reopened.statusMessage)  # UX2.4b r3: the apply itself must succeed
        self.assertEqual(self._tables(reopened), before)
        for source in reopened._project["data_sources"]:
            self.assertEqual(source["transform_steps"], [])  # the plain form again: the import steps were unchanged
            self.assertNotIn("raw_rows", source["parser_options"])
        self.assertEqual(len(reopened._project["data_sources"]), 4)


    # UX2.4b round 3: Close & Apply of an unchanged Excel query must succeed
    def _close_and_apply(self, controller: StudioController, renames: dict[str, tuple[str, str]] | None = None) -> bool:
        """Open Transform data, optionally rename ``{source_id: (old, new)}`` after the import steps, Close & Apply.
        Returns the apply result (transform_data_dialog's)."""
        renames = renames or {}

        def run(dialog: TransformDataDialog) -> int:
            for source_id in renames:  # switch to each query first, so no later switch re-saves it from the UI
                dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
            dialog._save_active_query_state = lambda: None
            for source_id, (old, new) in renames.items():
                state = dialog._query_states[source_id]
                imports = list(controller._presented_imports[source_id]["import_steps"])
                self.assertEqual(state["steps"], imports)
                state["steps"] = [*imports, {"op": "rename_column", "column": old, "new_name": new}]
                state["preview_candidate"] = apply_transformations(
                    state["source_candidate"], state["steps"], initial_types=state.get("source_column_types") or None,
                )
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=run):
            return controller.transform_data_dialog()

    def _load_everything(self, controller: StudioController) -> None:
        self._load_book(controller, lambda sheet: {"sheet_name": sheet, "header_row": 1})
        self.assertTrue(controller._commit_import(self.numbers_csv, parse_file(self.numbers_csv)))

    def _source_id(self, controller: StudioController, *, sheet: str | None = None, kind: str = "excel") -> str:
        return next(
            s["id"] for s in controller._project["data_sources"]
            if s["kind"] == kind and (sheet is None or s["parser_options"].get("sheet_name") == sheet)
        )

    def test_close_and_apply_with_no_edit_succeeds_for_three_sheets_and_a_csv(self) -> None:
        controller = StudioController()
        self._load_everything(controller)
        before = self._tables(controller)
        applied = self._close_and_apply(controller)
        self.assertTrue(applied, controller.statusMessage)
        self.assertNotIn("changed during the Power Query session", controller.statusMessage)
        self.assertEqual(self._tables(controller), before)
        for source in controller._project["data_sources"]:
            self.assertEqual(source["transform_steps"], [])
            self.assertNotIn("raw_rows", source["parser_options"])

    def test_renames_in_an_excel_query_and_a_csv_query_survive_apply_save_and_reopen(self) -> None:
        controller = StudioController()
        self._load_everything(controller)
        sales_id = self._source_id(controller, sheet="Sales")
        csv_id = self._source_id(controller, kind="csv")
        before = self._tables(controller)
        sales_first = before["Sales"][0][0] if "Sales" in before else controller._loaded_candidates[sales_id].headers[0]
        applied = self._close_and_apply(
            controller, {sales_id: (sales_first, "SalesKey"), csv_id: ("Amount", "Total")},
        )
        self.assertTrue(applied, controller.statusMessage)
        sales_headers = list(controller._loaded_candidates[sales_id].headers)
        csv_headers = list(controller._loaded_candidates[csv_id].headers)
        self.assertEqual(sales_headers[0], "SalesKey")
        self.assertEqual(csv_headers, ["Name", "Total", "Day"])
        project_path = self.root / "both_renamed.npa"
        self.assertTrue(controller._save_to(project_path))
        reopened = StudioController()
        with patch.object(StudioController, "_confirm_replace_project", return_value=True):
            self.assertTrue(reopened.open_project_path(project_path))
        reopened_sales = self._source_id(reopened, sheet="Sales")
        reopened_csv = self._source_id(reopened, kind="csv")
        self.assertEqual(list(reopened._loaded_candidates[reopened_sales].headers), sales_headers)
        self.assertEqual(list(reopened._loaded_candidates[reopened_csv].headers), csv_headers)
        # the other sheets are unchanged
        after = self._tables(reopened)
        for name in ("Costs", "Targets"):
            self.assertEqual(after[name], before[name])
        # numbers and dates are still numbers and dates
        csv_table = next(t for t in reopened._project["model"]["tables"] if t["source_id"] == reopened_csv)
        self.assertEqual(csv_table["column_types"], {"Name": "text", "Total": "whole_number", "Day": "date"})
        _headers, rows = _reference(self.numbers_csv, {})
        self.assertEqual(
            reopened._loaded_candidates[reopened_csv].rows,
            [{"Name": r["Name"], "Total": r["Amount"], "Day": r["Day"]} for r in rows],
        )

    def _apply_with_import_steps_removed(self, controller: StudioController, source_id: str, removed: set[str]):
        """Close & Apply after the user deleted the import steps whose op is in ``removed`` (UX2.4b round 4).
        Returns (applied, the steps the dialog then listed, the preview table the user built)."""
        built: dict = {}

        def run(dialog: TransformDataDialog) -> int:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
            # the real dialog's own Remove, last import step first (as the user deletes them)
            for index in reversed(range(len(dialog._steps))):
                if dialog._steps[index]["op"] in removed:
                    dialog._select_step_row(index)
                    dialog._remove_step()
            built["steps"] = list(dialog._steps)
            built["table"] = dialog._preview_candidate
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=run):
            applied = controller.transform_data_dialog()
        return applied, built["steps"], built["table"]

    def _assert_applied_as_raw_rows_plus_steps(self, controller: StudioController, sales_id: str, steps: list[str]) -> None:
        """UX3.1: deleting an import step is no longer refused. The query is stored as the raw rows plus the steps the user
        left (Power BI allows deleting Changed Type or Promoted Headers; from docs, not measured), and the table follows."""
        self.assertNotIn("would change the table's column names or data types", controller.statusMessage)
        stored = next(s for s in controller._project["data_sources"] if s["id"] == sales_id)
        self.assertEqual([step["op"] for step in stored["transform_steps"]], steps)
        self.assertTrue(stored["parser_options"].get("raw_rows"))

    def test_deleting_changed_type_from_an_excel_query_applies_and_the_table_follows(self) -> None:
        controller = StudioController()
        self._load_everything(controller)
        sales_id = self._source_id(controller, sheet="Sales")
        before = self._tables(controller)
        applied, steps, built = self._apply_with_import_steps_removed(controller, sales_id, {"transform_column_types"})
        self.assertEqual([s["op"] for s in steps], ["promote_headers"])
        self.assertEqual(list(built.headers), ["Region", "Product", "Units", "Sales"])  # promoted headers, no type conversion
        self.assertTrue(applied)
        self._assert_applied_as_raw_rows_plus_steps(controller, sales_id, ["promote_headers"])
        after = self._tables(controller)
        self.assertEqual(after["Sales"][0], before["Sales"][0])  # same column names
        model_table = controller._model_table_for_source(controller._project, sales_id)
        self.assertEqual(set(model_table["column_types"].values()), {"text"})  # no Changed Type: every column is text
        self.assertEqual(self._tables(controller)["Costs"], before["Costs"])  # the other queries are untouched

    def test_deleting_changed_type_and_promoted_headers_from_an_excel_query_applies_with_column_n_names(self) -> None:
        controller = StudioController()
        self._load_everything(controller)
        sales_id = self._source_id(controller, sheet="Sales")
        applied, steps, built = self._apply_with_import_steps_removed(
            controller, sales_id, {"transform_column_types", "promote_headers"},
        )
        self.assertEqual(steps, [])
        self.assertEqual(list(built.headers), ["Column1", "Column2", "Column3", "Column4"])  # the raw rows
        self.assertTrue(applied)
        self._assert_applied_as_raw_rows_plus_steps(controller, sales_id, [])
        self.assertEqual(self._tables(controller)["Sales"][0], ["Column1", "Column2", "Column3", "Column4"])

    def test_a_reopened_project_with_excel_load_sources_closes_and_applies_with_no_edit(self) -> None:
        controller = StudioController()
        self._load_everything(controller)
        before = self._tables(controller)
        target = self.root / "excel_load.npa"
        self.assertTrue(controller._save_to(target))
        reopened = StudioController()
        with patch.object(StudioController, "_confirm_replace_project", return_value=True):
            self.assertTrue(reopened.open_project_path(target))
        applied = self._close_and_apply(reopened)
        self.assertTrue(applied, reopened.statusMessage)
        self.assertEqual(self._tables(reopened), before)


if __name__ == "__main__":
    unittest.main()
