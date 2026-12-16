"""CALC2 fix round.

Part 1: a calculated column that a calculated table uses cannot be deleted, renamed or given another result type
(the calculated table would otherwise reopen as blank rows). Part 2: each place that feeds a calculated table its
model input is covered by a test that fails when that place is fed pre-calculation input. Part 3: the script-query
edit refusal keeps its own calculated-column call. Part 4: model versions are built only when a calculated table
reads them.

Invented data only; offscreen; every message box is patched and asserted.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio.calculated_column_dialog import CalculatedColumnDialog
from analytics_studio.controller import StudioController
from tests.ux2_4b_support import with_import_steps
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import CalculatedTableDialog, TransformDataDialog
from analytics_studio.file_import import ImportCandidate, without_calculated_columns
from analytics_studio.transformations import apply_transformations


SALES = "Region,Amount\nWest,10\nEast,20\nwest ,30\n,40\n"
SALES2 = "Region,Amount\nNorth,5\nSouth,7\n"
FILTER_STEPS = [{"op": "filter_rows", "column": "Amount", "operator": "greater_than", "value": "15"}]


class Calc2FixHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.sales_path = self.root / "Sales.csv"
        self.sales_path.write_text(SALES, encoding="utf-8")
        self.sales2_path = self.root / "Sales2.csv"
        self.sales2_path.write_text(SALES2, encoding="utf-8")
        # Every message box is patched. A test asserts which ones appeared (none unless it expects one).
        self.boxes: dict[str, MagicMock] = {}
        for name in ("warning", "critical", "information", "question"):
            patcher = patch.object(QMessageBox, name, return_value=QMessageBox.StandardButton.Yes)
            self.boxes[name] = patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    # helpers -----------------------------------------------------------------

    def controller(self, name: str) -> StudioController:
        return StudioController(
            self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat)
        )

    def box_calls(self) -> dict[str, int]:
        return {name: mock.call_count for name, mock in self.boxes.items() if mock.call_count}

    def assert_no_boxes(self) -> None:
        self.assertEqual(self.box_calls(), {})

    def import_sales(self, controller: StudioController) -> str:
        self.assertTrue(controller._commit_import(
            self.sales_path, parse_file(self.sales_path)
        ), controller.statusMessage)
        return str(controller.activeTableId)

    def import_sales2(self, controller: StudioController) -> str:
        self.assertTrue(controller._commit_import(
            self.sales2_path, parse_file(self.sales2_path)
        ), controller.statusMessage)
        return str(controller.activeTableId)

    def source_id(self, controller: StudioController, name: str) -> str:
        for source in controller._project["data_sources"]:
            if str(source.get("name", "")).split(".")[0] == name:
                return str(source["id"])
        raise AssertionError(f"no source named {name!r}")

    def source_record(self, controller: StudioController, source_id: str) -> dict:
        return next(item for item in controller._project["data_sources"] if str(item["id"]) == source_id)

    def add_calculated_column(self, controller: StudioController, table_id: str, name: str, expression: str) -> bool:
        controller.selectTable(table_id)
        table = controller._model_table_for_source(controller._project, table_id)
        dialog = CalculatedColumnDialog(table.get("calculated_columns", []))
        dialog.name_edit.setText(name)
        dialog.expression_edit.setPlainText(expression)

        def accept_dialog() -> QDialog.DialogCode:
            dialog._accept_column()
            return dialog.result()

        with (
            patch("analytics_studio.controller.CalculatedColumnDialog", return_value=dialog),
            patch.object(dialog, "exec", side_effect=accept_dialog),
        ):
            return controller.calculated_column_dialog()

    def delete_calculated_column(self, controller: StudioController, table_id: str, name: str) -> bool:
        controller.selectTable(table_id)
        table = controller._model_table_for_source(controller._project, table_id)
        dialog = CalculatedColumnDialog(table.get("calculated_columns", []))
        index = dialog.saved_combo.findData(name)
        self.assertGreaterEqual(index, 0)
        dialog.saved_combo.setCurrentIndex(index)
        dialog._load_selected()

        def accept_dialog() -> QDialog.DialogCode:
            dialog._delete_column()
            return dialog.result()

        with (
            patch("analytics_studio.controller.CalculatedColumnDialog", return_value=dialog),
            patch.object(dialog, "exec", side_effect=accept_dialog),
        ):
            return controller.calculated_column_dialog()

    def create_calculated_table(
        self, controller: StudioController, source_id: str, column: str, name: str
    ) -> bool:
        tables = [
            dict(table) for table in controller._table_catalog
            if table.get("loaded") and table.get("loadEnabled")
        ]
        candidates = {
            str(table["sourceId"]): controller._loaded_candidates[str(table["sourceId"])]
            for table in tables
        }
        dialog = CalculatedTableDialog(tables, candidates)
        dialog.table_name_edit.setText(name)
        dialog.source_combo.setCurrentIndex(dialog.source_combo.findData(source_id))
        dialog.column_combo.setCurrentText(column)

        def accept_dialog() -> QDialog.DialogCode:
            dialog._accept_table()
            return dialog.result()

        with (
            patch("analytics_studio.controller.CalculatedTableDialog", return_value=dialog),
            patch.object(dialog, "exec", side_effect=accept_dialog),
        ):
            result = controller.calculated_table_dialog()
        dialog.deleteLater()
        return result

    def rows(self, controller: StudioController, source_id: str, column: str) -> list[object]:
        candidate = controller._loaded_candidates[source_id]
        return [row.get(column) for row in candidate.rows]

    def reopen(self, controller: StudioController, name: str) -> StudioController:
        path = self.root / f"{name}.npa"
        self.assertTrue(controller._save_to(path), controller.statusMessage)
        reopened = self.controller(f"{name}-reopened.ini")
        self.assertTrue(reopened.open_project_path(path), reopened.statusMessage)
        return reopened

    def filter_sales(self, controller: StudioController, sales: str) -> None:
        raw = controller._raw_candidates[sales]
        self.assertTrue(controller._commit_transform_steps(
            sales, FILTER_STEPS, apply_transformations(raw, FILTER_STEPS), previewed_source=raw
        ), controller.statusMessage)

    def transform_preview(self, controller: StudioController, source_id: str) -> list[object]:
        """Open the Power Query editor, read the preview of one query, and close it without changes."""
        seen: list[list[object]] = []

        def preview_and_close(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
            model = dialog.preview.model()
            seen.append([model.data(model.index(row, 0)) for row in range(model.rowCount())])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=preview_and_close):
            self.assertTrue(controller.transform_data_dialog(), controller.statusMessage)
        self.assertEqual(len(seen), 1)
        return seen[0]

    def sales_with_calculated_table(self, controller: StudioController) -> tuple[str, str]:
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        return sales, self.source_id(controller, "Extras")


class CalculatedColumnGuardTests(Calc2FixHelpers):
    def test_delete_of_a_column_a_calculated_table_uses_is_refused_and_nothing_changes(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        controller.selectTable(sales)
        project_before = json.dumps(controller._project, sort_keys=True)
        rows_before = self.rows(controller, extras, "extra")
        self.assertEqual(rows_before, [20, 40, 60, 80])

        self.assertFalse(self.delete_calculated_column(controller, sales, "extra"))
        self.assertEqual(self.box_calls(), {"warning": 1})
        self.assertIn("'Extras'", self.boxes["warning"].call_args.args[2])
        self.assertEqual(json.dumps(controller._project, sort_keys=True), project_before)
        self.assertEqual(self.rows(controller, extras, "extra"), rows_before)
        self.assertEqual(self.rows(controller, sales, "extra"), [20, 40, 60, 80])

        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Extras"), "extra"), rows_before)
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Sales"), "extra"), [20, 40, 60, 80])
        self.assertEqual(self.box_calls(), {"warning": 1})

    def test_delete_is_refused_when_the_table_names_the_column_in_another_case(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        # The saved expression names the column in other letter case; DAX names are case-insensitive.
        self.source_record(controller, extras)["query_definition"]["expression"] = "DISTINCT('Sales'[EXTRA])"
        controller.selectTable(sales)
        project_before = json.dumps(controller._project, sort_keys=True)

        self.assertFalse(self.delete_calculated_column(controller, sales, "extra"))
        self.assertIn("'Extras'", self.boxes["warning"].call_args.args[2])
        self.assertEqual(json.dumps(controller._project, sort_keys=True), project_before)

    def test_rename_is_refused_with_the_table_named_and_nothing_changes(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        controller.selectTable(sales)
        project_before = json.dumps(controller._project, sort_keys=True)

        message = controller.save_calculated_column("extra2", "[Amount] * 2", "extra")
        self.assertIn("'Extras'", message)
        self.assertEqual(json.dumps(controller._project, sort_keys=True), project_before)
        self.assertEqual(self.rows(controller, sales, "extra"), [20, 40, 60, 80])
        self.assert_no_boxes()

    def test_number_to_boolean_change_is_refused_and_the_type_stays(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        controller.selectTable(sales)
        project_before = json.dumps(controller._project, sort_keys=True)

        message = controller.save_calculated_column("extra", "[Amount] > 15", "extra")
        self.assertIn("'Extras'", message)
        self.assertIn("result type", message)
        self.assertEqual(json.dumps(controller._project, sort_keys=True), project_before)
        table = controller._model_table_for_source(controller._project, sales)
        self.assertEqual(table["column_types"]["extra"], "decimal_number")
        self.assertEqual(self.rows(controller, extras, "extra"), [20, 40, 60, 80])
        self.assert_no_boxes()

    def test_boolean_to_number_change_is_refused(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "flag", "[Amount] > 15"))
        self.assertTrue(self.create_calculated_table(controller, sales, "flag", "Flags"))
        flags = self.source_id(controller, "Flags")
        self.assertEqual(self.rows(controller, flags, "flag"), [False, True])
        controller.selectTable(sales)
        project_before = json.dumps(controller._project, sort_keys=True)

        message = controller.save_calculated_column("flag", "[Amount] * 2", "flag")
        self.assertIn("'Flags'", message)
        self.assertEqual(json.dumps(controller._project, sort_keys=True), project_before)
        self.assertEqual(self.rows(controller, flags, "flag"), [False, True])
        self.assert_no_boxes()

    def test_expression_edit_that_keeps_the_type_is_allowed_and_the_table_follows_at_once(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        controller.selectTable(sales)

        self.assertEqual(controller.save_calculated_column("extra", "[Amount] * 3", "extra"), "")
        self.assertEqual(self.rows(controller, sales, "extra"), [30, 60, 90, 120])
        # CALC2b made the calculated table follow at once, without a refresh.
        self.assertEqual(self.rows(controller, extras, "extra"), [30, 60, 90, 120])

        controller.refresh_all_sources()
        self.assertEqual(self.rows(controller, extras, "extra"), [30, 60, 90, 120])
        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Extras"), "extra"), [30, 60, 90, 120])
        self.assert_no_boxes()

    def test_excluded_from_refresh_calculated_table_still_blocks_the_delete(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        self.assertTrue(controller.setQueryRefreshIncluded(extras, False))
        self.assertFalse(self.delete_calculated_column(controller, sales, "extra"))
        self.assertIn("'Extras'", self.boxes["warning"].call_args.args[2])
        self.assertEqual(self.rows(controller, sales, "extra"), [20, 40, 60, 80])

    def test_not_loaded_calculated_table_still_blocks_the_rename(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        self.assertTrue(controller.setQueryLoadEnabled(extras, False))
        controller.selectTable(sales)
        message = controller.save_calculated_column("extra2", "[Amount] * 2", "extra")
        self.assertIn("'Extras'", message)
        self.assertEqual(self.rows(controller, sales, "extra"), [20, 40, 60, 80])

    def test_a_column_no_calculated_table_uses_can_be_renamed_and_deleted(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertEqual(controller.save_calculated_column("extra2", "[Amount] * 2", "extra"), "")
        self.assertEqual(self.rows(controller, sales, "extra2"), [20, 40, 60, 80])
        self.assertTrue(self.delete_calculated_column(controller, sales, "extra2"))
        table = controller._model_table_for_source(controller._project, sales)
        self.assertEqual(table.get("calculated_columns", []), [])
        self.assert_no_boxes()

    def test_a_calculated_table_over_another_table_does_not_block(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        sales2 = self.import_sales2(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.add_calculated_column(controller, sales2, "extra", "[Amount] * 5"))
        self.assertTrue(self.create_calculated_table(controller, sales2, "extra", "Extras2"))
        self.assertTrue(self.delete_calculated_column(controller, sales, "extra"))
        self.assert_no_boxes()

    def test_set_column_type_on_a_calculated_column_a_calculated_table_uses_is_refused(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        before = self.rows(controller, extras, "extra")
        controller.selectTable(sales)
        project_before = json.dumps(controller._project, sort_keys=True)
        # A calculated column is not a step: the type change is refused (the step cannot name it), nothing changes.
        self.assertFalse(controller.setColumnType("extra", "text"))
        self.assertIn("does not exist", controller.statusMessage)
        self.assertEqual(json.dumps(controller._project, sort_keys=True), project_before)
        self.assertEqual(self.rows(controller, extras, "extra"), before)
        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Extras"), "extra"), before)


class CalculatedTableModelInputTests(Calc2FixHelpers):
    """Each test fails when its place is fed pre-calculation input (the input without its calculated columns)."""

    def test_parent_step_edit_updates_the_calculated_table_and_survives_reopen(self) -> None:
        # Sites: _rebuild_query_dependents (the dependents' model input) and the commit of a parent step.
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        self.filter_sales(controller, sales)
        self.assertEqual(self.rows(controller, extras, "extra"), [40, 60, 80])
        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Extras"), "extra"), [40, 60, 80])
        self.assert_no_boxes()

    def test_input_refresh_then_calculated_table_and_its_own_refresh_keep_rows(self) -> None:
        # Sites: the refresh loop (dependents read refreshed model inputs) and the refresh of the table itself.
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        self.sales_path.write_text("Region,Amount\nNorth,5\nSouth,7\n", encoding="utf-8")
        controller.selectTable(sales)
        controller.refresh_source()
        self.assertEqual(self.rows(controller, sales, "extra"), [10, 14])
        self.assertEqual(self.rows(controller, extras, "extra"), [10, 14])

        self.sales_path.write_text("Region,Amount\nNorth,6\nSouth,8\n", encoding="utf-8")
        controller.selectTable(extras)
        controller.refresh_source()
        self.assertEqual(self.rows(controller, extras, "extra"), [12, 16])
        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Extras"), "extra"), [12, 16])
        self.assert_no_boxes()

    def test_power_query_preview_of_the_calculated_table_after_an_input_edit(self) -> None:
        # Site: the preview of a target in the Power Query editor.
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        self.filter_sales(controller, sales)
        self.assertEqual(self.transform_preview(controller, extras), ["40", "60", "80"])
        self.assert_no_boxes()

    def test_staged_input_edit_refreshes_the_calculated_table_preview_in_the_editor(self) -> None:
        # Sites: the editor's refresh of the preview replays the staged steps of the input and its dependents.
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        seen: list[list[object]] = []

        def stage_and_refresh(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog._query_states[sales]["steps"] = with_import_steps(controller, sales, list(FILTER_STEPS))  # UX2.4b: import steps are listed first
            candidate, _types, _refreshed = controller._refresh_transform_query_preview(
                extras, dialog._query_states, dialog._parameter_values(),
            )
            seen.append([row.get("extra") for row in candidate.rows])
            return QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=stage_and_refresh):
            controller.transform_data_dialog()
        self.assertEqual(seen, [[40, 60, 80]])
        self.assertEqual(self.rows(controller, extras, "extra"), [20, 40, 60, 80])
        self.assert_no_boxes()

    def test_staged_input_edit_refreshes_a_calculated_table_over_a_calculated_table_in_the_editor(self) -> None:
        # Sites: the editor's refresh loop over the calculated table in between, then the target itself.
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        self.assertTrue(self.create_calculated_table(controller, extras, "extra", "Extras again"))
        again = self.source_id(controller, "Extras again")
        seen: list[list[object]] = []

        def stage_and_refresh(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog._query_states[sales]["steps"] = with_import_steps(controller, sales, list(FILTER_STEPS))  # UX2.4b: import steps are listed first
            candidate, _types, _refreshed = controller._refresh_transform_query_preview(
                again, dialog._query_states, dialog._parameter_values(),
            )
            seen.append([row.get("extra") for row in candidate.rows])
            return QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=stage_and_refresh):
            controller.transform_data_dialog()
        self.assertEqual(seen, [[40, 60, 80]])
        self.assertEqual(self.rows(controller, again, "extra"), [20, 40, 60, 80])
        self.assert_no_boxes()

    def test_excluded_calculated_table_after_reopen_keeps_its_session_rows(self) -> None:
        # Site: an excluded saved query that has no raw snapshot after reopen reads its model inputs.
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        self.assertTrue(controller.setQueryRefreshIncluded(extras, False))
        reopened = self.reopen(controller, "project")
        extras_after = self.source_id(reopened, "Extras")
        before = self.rows(reopened, extras_after, "extra")
        self.assertEqual(before, [20, 40, 60, 80])
        self.assertEqual(self.transform_preview(reopened, extras_after), ["20", "40", "60", "80"])
        self.assertEqual(self.rows(reopened, extras_after, "extra"), before)
        self.assert_no_boxes()


class CalculatedTableScriptRefusalAndCostTests(Calc2FixHelpers):
    def test_script_edit_refusal_calls_the_calculated_columns_on_the_pre_calculation_candidate(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        final = without_calculated_columns(controller._loaded_candidates[sales])
        types = dict(controller._model_table_for_source(controller._project, sales).get("column_types", {}))
        staged = {"m_script": "let Source = 1 in Source"}
        seen: list[object] = []
        original = StudioController._apply_calculated_columns

        def spy(self_: StudioController, source_id: str, candidate: object, **kwargs: object) -> object:
            seen.append(candidate)
            return original(self_, source_id, candidate, **kwargs)

        with patch.object(StudioController, "_apply_calculated_columns", new=spy):
            refusal = controller._script_query_edit_refusal(sales, staged, final, types, [])
        self.assertIsNone(refusal)
        self.assertTrue(seen)
        self.assertIs(seen[0], final)
        self.assert_no_boxes()

    def test_script_edit_whose_output_breaks_a_calculated_column_keeps_the_refusal_text(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        types = dict(controller._model_table_for_source(controller._project, sales).get("column_types", {}))
        broken = ImportCandidate("query", ["Region"], [{"Region": "West"}], {}, [])
        self.assertIsNotNone(broken)
        refusal = controller._script_query_edit_refusal(
            sales, {"m_script": "let Source = 1 in Source"}, broken, types, []
        )
        self.assertEqual(refusal, "Column 'Amount' does not exist in table 'Sales'.")
        self.assert_no_boxes()

    def test_model_versions_are_not_built_for_a_project_without_a_calculated_table(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        needed_flags: list[bool] = []
        original = StudioController._model_candidate_of_query

        def spy(self_: StudioController, *args: object, **kwargs: object) -> object:
            needed_flags.append(bool(kwargs.get("needed", True)))
            return original(self_, *args, **kwargs)

        with patch.object(StudioController, "_model_candidate_of_query", new=spy):
            self.assertEqual(self.transform_preview(controller, sales), ["West", "East", "west ", ""])
        self.assertFalse(any(needed_flags), needed_flags)
        self.assert_no_boxes()

    def test_model_versions_are_built_when_a_calculated_table_exists(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_calculated_table(controller)
        needed_flags: list[bool] = []
        original = StudioController._model_candidate_of_query

        def spy(self_: StudioController, *args: object, **kwargs: object) -> object:
            needed_flags.append(bool(kwargs.get("needed", True)))
            return original(self_, *args, **kwargs)

        with patch.object(StudioController, "_model_candidate_of_query", new=spy):
            self.assertEqual(self.transform_preview(controller, extras), ["20", "40", "60", "80"])
        self.assertTrue(any(needed_flags))
        self.assert_no_boxes()


if __name__ == "__main__":
    unittest.main()
