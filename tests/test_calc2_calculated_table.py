"""CALC2: a calculated table is DAX over the model version of its input. Its rows must be the same at creation,
after reopen, after Refresh All and single refreshes, in the Power Query editor, and after edits of the table itself.

Invented data only; offscreen; every message box is patched and asserted absent unless a test expects it.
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
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import CalculatedTableDialog
from analytics_studio.query_engine import append_candidates
from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.transformations import apply_transformations


SALES = "Region,Amount\nWest,10\nEast,20\nwest ,30\n,40\n"
SALES_BAD = "Region,Amount\nWest,10\nEast,bad\n"
SALES2 = "Region,Amount\nNorth,5\nSouth,7\n"


class CalculatedTableCalc2Tests(unittest.TestCase):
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

    # tests -------------------------------------------------------------------

    def test_calculated_table_over_calculated_column_reopens_with_the_same_rows(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        extras = self.source_id(controller, "Extras")
        created = self.rows(controller, extras, "extra")
        self.assertEqual(created, [20, 40, 60, 80])

        reopened = self.reopen(controller, "project")
        extras_after = self.source_id(reopened, "Extras")
        self.assertIn(extras_after, reopened._loaded_candidates)
        self.assertEqual(self.rows(reopened, extras_after, "extra"), created)
        self.assert_no_boxes()

    def test_refresh_all_and_single_refresh_of_table_and_input_keep_rows_in_step(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        reopened = self.reopen(controller, "project")
        sales = self.source_id(reopened, "Sales")
        extras = self.source_id(reopened, "Extras")

        self.sales_path.write_text("Region,Amount\nNorth,5\nNorth,7\n", encoding="utf-8")
        reopened.refresh_all_sources()
        self.assertEqual(self.rows(reopened, extras, "extra"), [10, 14])

        self.sales_path.write_text("Region,Amount\nSouth,1\nSouth,9\n", encoding="utf-8")
        reopened.selectTable(extras)
        reopened.refresh_source()
        self.assertEqual(self.rows(reopened, extras, "extra"), [2, 18])

        self.sales_path.write_text("Region,Amount\nNorth,3\nCentral,4\n", encoding="utf-8")
        reopened.selectTable(sales)
        reopened.refresh_source()
        self.assertEqual(self.rows(reopened, extras, "extra"), [6, 8])
        self.assert_no_boxes()

    def test_power_query_close_and_apply_and_preview_keep_the_same_rows(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        extras = self.source_id(controller, "Extras")
        before = self.rows(controller, extras, "extra")
        seen: list[list[object]] = []

        from analytics_studio.local_table_dialogs import TransformDataDialog

        def preview_and_apply(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(extras))
            model = dialog.preview.model()
            seen.append([model.data(model.index(row, 0)) for row in range(model.rowCount())])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=preview_and_apply):
            self.assertTrue(controller.transform_data_dialog(), controller.statusMessage)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(seen[0]), len(before))
        self.assertEqual(self.rows(controller, extras, "extra"), before)
        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Extras"), "extra"), before)
        self.assert_no_boxes()

    def test_edits_of_the_calculated_table_keep_its_rows_and_survive_reopen(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        extras = self.source_id(controller, "Extras")
        before = self.rows(controller, extras, "extra")

        self.assertTrue(self.add_calculated_column(controller, extras, "plus", "[extra] + 1"))
        self.assertEqual(self.rows(controller, extras, "plus"), [21, 41, 61, 81])
        self.assertTrue(controller.selectTable(extras))
        self.assertTrue(controller.setColumnType("extra", "decimal_number"), controller.statusMessage)
        self.assertEqual(self.rows(controller, extras, "extra"), before)
        table = controller._model_table_for_source(controller._project, extras)
        self.assertEqual(table["column_types"]["extra"], "decimal_number")

        from analytics_studio.local_table_dialogs import PowerQueryMEditorDialog

        with patch.object(PowerQueryMEditorDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            controller.selectTable(extras)
            controller.power_query_m_editor_dialog()
        self.assertEqual(self.rows(controller, extras, "extra"), before)

        reopened = self.reopen(controller, "project")
        after = self.source_id(reopened, "Extras")
        self.assertEqual(self.rows(reopened, after, "plus"), [21, 41, 61, 81])
        self.assertEqual([float(value) for value in self.rows(reopened, after, "extra")], [float(v) for v in before])
        self.assert_no_boxes()

    def test_calculated_table_over_calculated_table_reopens(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        extras = self.source_id(controller, "Extras")
        self.assertTrue(self.create_calculated_table(controller, extras, "extra", "Extras again"))
        again = self.source_id(controller, "Extras again")
        before = self.rows(controller, again, "extra")
        self.assertEqual(before, [20, 40, 60, 80])

        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Extras again"), "extra"), before)
        self.assert_no_boxes()

    def test_calculated_table_over_an_append_reopens_with_the_same_rows(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        sales2 = self.import_sales2(controller)
        combined = append_candidates([controller._loaded_candidates[sales], controller._loaded_candidates[sales2]])
        self.assertTrue(controller._create_saved_query(
            "Both",
            [sales, sales2],
            combined,
            {"operation": "append", "source_ids": [sales, sales2]},
            {"Region": "text", "Amount": "whole_number"},
        ), controller.statusMessage)
        both = self.source_id(controller, "Both")
        self.assertTrue(self.create_calculated_table(controller, both, "Region", "Regions"))
        regions = self.source_id(controller, "Regions")
        before = self.rows(controller, regions, "Region")
        self.assertEqual(before, ["West", "East", "", "North", "South"])

        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Regions"), "Region"), before)
        self.assert_no_boxes()

    def test_calculated_column_added_to_the_input_after_the_table_was_created(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.create_calculated_table(controller, sales, "Region", "Regions"))
        regions = self.source_id(controller, "Regions")
        before = self.rows(controller, regions, "Region")
        self.assertTrue(self.add_calculated_column(controller, sales, "Bucket", "[Amount] * 10"))

        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Regions"), "Region"), before)
        self.assertEqual(
            self.rows(reopened, self.source_id(reopened, "Sales"), "Bucket"), [100, 200, 300, 400]
        )
        self.assert_no_boxes()

    def test_excluded_from_refresh_calculated_table_keeps_its_rows_in_session(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        extras = self.source_id(controller, "Extras")
        before = self.rows(controller, extras, "extra")
        for source in controller._project["data_sources"]:
            if source.get("id") == extras:
                source["include_in_report_refresh"] = False

        self.sales_path.write_text("Region,Amount\nNorth,5\nNorth,7\n", encoding="utf-8")
        controller.refresh_all_sources()
        self.assertEqual(self.rows(controller, extras, "extra"), before)
        self.assert_no_boxes()

    def test_input_calculated_column_failing_on_open_stops_the_table_with_a_message(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "Region", "Regions"))
        path = self.root / "broken.npa"
        self.assertTrue(controller._save_to(path), controller.statusMessage)
        document = json.loads(path.read_text(encoding="utf-8"))
        broken = 0
        for table in document["model"]["tables"]:
            for column in table.get("calculated_columns", []):
                column["expression"] = "[Missing] * 2"
                broken += 1
        self.assertEqual(broken, 1)
        path.write_text(json.dumps(document), encoding="utf-8")

        reopened = self.controller("broken-reopened.ini")
        self.assertTrue(reopened.open_project_path(path))
        regions = self.source_id(reopened, "Regions")
        self.assertNotIn(regions, reopened._loaded_candidates)
        self.assertEqual(self.box_calls(), {"warning": 1})
        message = str(self.boxes["warning"].call_args.args[2])
        self.assertIn("Could not load", message)
        self.assertIn("Sales", message)
        self.assertIn("Regions", message)
        self.assertIn("Missing", message)

    def test_distinct_over_case_and_trailing_space_values_gives_the_same_rows_after_reopen(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.create_calculated_table(controller, sales, "Region", "Regions"))
        regions = self.source_id(controller, "Regions")
        before = self.rows(controller, regions, "Region")
        self.assertEqual(before, ["West", "East", ""])

        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Regions"), "Region"), before)
        self.assert_no_boxes()

    def test_format_error_cell_is_blank_in_the_calculated_table_at_creation_and_after_reopen(self) -> None:
        controller = self.controller("settings.ini")
        self.sales_path.write_text(SALES_BAD, encoding="utf-8")
        sales = self.import_sales(controller)
        steps = [{"op": "convert_type", "column": "Amount", "type": "whole_number"}]
        raw = controller._raw_candidates[sales]
        self.assertTrue(controller._commit_transform_steps(
            sales, steps, apply_transformations(raw, steps), previewed_source=raw
        ), controller.statusMessage)
        self.assertTrue(self.create_calculated_table(controller, sales, "Amount", "Amounts"))
        amounts = self.source_id(controller, "Amounts")
        before = self.rows(controller, amounts, "Amount")
        self.assertEqual(before, [10, None])
        self.assertFalse(any(isinstance(value, PowerQueryCellError) for value in before))

        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Amounts"), "Amount"), before)
        self.assert_no_boxes()


if __name__ == "__main__":
    unittest.main()
