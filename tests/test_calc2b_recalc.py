"""CALC2b: editing a calculated column re-evaluates the calculated tables that read the changed values, and the tables
over them. Live rows must equal the rows after reopen. Invented data only; offscreen; every message box is patched and
asserted absent unless a test expects one.
"""

from __future__ import annotations

import copy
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
from analytics_studio.transformations import apply_transformations


SALES = "Region,Amount\nWest,10\nEast,20\nwest ,30\n,40\n"
SALES2 = "Region,Amount\nNorth,5\nSouth,7\n"


class CalculatedColumnRecalcTests(unittest.TestCase):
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

    def clear_boxes(self) -> None:
        for mock in self.boxes.values():
            mock.reset_mock()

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

    def save_column(self, controller: StudioController, table_id: str, name: str, expression: str,
                    original: str = "") -> str:
        controller.selectTable(table_id)
        return controller.save_calculated_column(name, expression, original)

    def rows(self, controller: StudioController, source_id: str, column: str) -> list[object]:
        candidate = controller._loaded_candidates[source_id]
        return [row.get(column) for row in candidate.rows]

    def reopen(self, controller: StudioController, name: str) -> StudioController:
        path = self.root / f"{name}.npa"
        self.assertTrue(controller._save_to(path), controller.statusMessage)
        reopened = self.controller(f"{name}-reopened.ini")
        self.assertTrue(reopened.open_project_path(path), reopened.statusMessage)
        return reopened

    def sales_with_extra_and_extras(self, controller: StudioController) -> tuple[str, str]:
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        return sales, self.source_id(controller, "Extras")

    # tests -------------------------------------------------------------------

    def test_expression_edit_refreshes_the_distinct_table_and_reopen_matches(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        self.assertEqual(self.rows(controller, extras, "extra"), [20, 40, 60, 80])

        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")
        self.assertEqual(self.rows(controller, sales, "extra"), [30, 60, 90, 120])
        self.assertEqual(self.rows(controller, extras, "extra"), [30, 60, 90, 120])

        reopened = self.reopen(controller, "project")
        self.assertEqual(
            self.rows(reopened, self.source_id(reopened, "Extras"), "extra"),
            self.rows(controller, extras, "extra"),
        )
        self.assert_no_boxes()

    def test_dependency_chain_edit_refreshes_table_over_the_dependent_column(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "a", "[Amount] * 2"))
        self.assertTrue(self.add_calculated_column(controller, sales, "b", "[a] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "b", "Bs"))
        bs = self.source_id(controller, "Bs")
        self.assertEqual(self.rows(controller, bs, "b"), [40, 80, 120, 160])

        self.assertEqual(self.save_column(controller, sales, "a", "[Amount] * 3", "a"), "")
        self.assertEqual(self.rows(controller, bs, "b"), [60, 120, 180, 240])

        reopened = self.reopen(controller, "project")
        self.assertEqual(
            self.rows(reopened, self.source_id(reopened, "Bs"), "b"), [60, 120, 180, 240]
        )
        self.assert_no_boxes()

    def test_table_over_calculated_column_of_calculated_table_follows_an_edit_with_an_append(self) -> None:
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
        both_before = self.rows(controller, both, "Amount")
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        extras = self.source_id(controller, "Extras")

        self.assertTrue(self.add_calculated_column(controller, extras, "twice", "[extra] * 2"))
        self.assertTrue(self.create_calculated_table(controller, extras, "twice", "Twice"))
        twice = self.source_id(controller, "Twice")
        self.assertEqual(self.rows(controller, twice, "twice"), [40, 80, 120, 160])

        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")
        self.assertEqual(self.rows(controller, extras, "twice"), [60, 120, 180, 240])
        self.assertEqual(self.rows(controller, twice, "twice"), [60, 120, 180, 240])
        self.assertEqual(self.rows(controller, both, "Amount"), both_before)

        reopened = self.reopen(controller, "project")
        self.assertEqual(
            self.rows(reopened, self.source_id(reopened, "Twice"), "twice"), [60, 120, 180, 240]
        )
        self.assert_no_boxes()

    def test_adding_an_unrelated_column_evaluates_no_query(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        original = StudioController._query_candidate
        with patch.object(StudioController, "_query_candidate", side_effect=original) as spy:
            self.assertEqual(self.save_column(controller, sales, "other", "[Amount] + 1"), "")
        self.assertEqual(spy.call_count, 0)
        self.assertEqual(self.rows(controller, extras, "extra"), [20, 40, 60, 80])
        self.assert_no_boxes()

    def test_an_already_broken_table_does_not_block_an_edit(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        controller._loaded_candidates.pop(extras, None)
        controller._source_load_errors[extras] = "Could not refresh Extras: broken before this edit."
        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")
        self.assertEqual(self.rows(controller, sales, "extra"), [30, 60, 90, 120])
        self.assert_no_boxes()

    def test_an_excluded_table_with_cache_keeps_its_rows_and_does_not_block(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        source = next(item for item in controller._project["data_sources"] if item["id"] == extras)
        source["include_in_report_refresh"] = False
        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")
        self.assertEqual(self.rows(controller, sales, "extra"), [30, 60, 90, 120])
        self.assertEqual(self.rows(controller, extras, "extra"), [20, 40, 60, 80])
        self.assert_no_boxes()

    def test_an_excluded_table_without_cache_does_not_block(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        source = next(item for item in controller._project["data_sources"] if item["id"] == extras)
        source["include_in_report_refresh"] = False
        controller._loaded_candidates.pop(extras, None)
        controller._query_candidates.pop(extras, None)
        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")
        self.assertEqual(self.rows(controller, sales, "extra"), [30, 60, 90, 120])
        self.assert_no_boxes()

    def test_healthy_to_broken_refusal_changes_nothing(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        self.assertTrue(self.add_calculated_column(controller, extras, "inv", "1 / ([extra] - 25)"))
        controller.selectTable(sales)
        project_before = copy.deepcopy(controller._project)
        loaded_before = dict(controller._loaded_candidates)
        queries_before = dict(controller._query_candidates)
        warning_before = controller._source_warning
        controller._dirty = False

        message = self.save_column(controller, sales, "extra", "[Amount] * 2 + 5", "extra")

        self.assertIn("Extras", message)
        self.assertEqual(controller._project, project_before)
        self.assertEqual(controller._loaded_candidates, loaded_before)
        self.assertEqual(controller._query_candidates, queries_before)
        self.assertEqual(controller._source_warning, warning_before)
        self.assertFalse(controller._dirty)
        self.assertEqual(self.rows(controller, sales, "extra"), [20, 40, 60, 80])
        self.assert_no_boxes()

    def test_a_relationship_on_a_recomputed_table_that_still_validates_does_not_block(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        keys_path = self.root / "Keys.csv"
        keys_path.write_text("Key\n20\n40\n60\n80\n120\n", encoding="utf-8")
        self.assertTrue(controller._commit_import(keys_path, parse_file(keys_path)), controller.statusMessage)
        keys = str(controller.activeTableId)
        controller.selectTable(sales)
        controller._project["model"]["relationships"].append({
            "relationship_version": 1,
            "id": "rel-extras-keys",
            "from": "Extras[extra]",
            "to": "Keys[Key]",
            "from_table_id": extras,
            "from_column": "extra",
            "to_table_id": keys,
            "to_column": "Key",
            "cardinality": "many_to_one",
            "cross_filter_direction": "single",
            "is_active": True,
        })
        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")
        self.assertEqual(self.rows(controller, extras, "extra"), [30, 60, 90, 120])
        self.assertEqual(len(controller._project["model"]["relationships"]), 1)
        self.assert_no_boxes()

    def test_validate_agrees_with_save(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        self.assertTrue(self.add_calculated_column(controller, extras, "inv", "1 / ([extra] - 25)"))
        controller.selectTable(sales)

        project_before = copy.deepcopy(controller._project)
        refusal = controller.validate_calculated_column("extra", "[Amount] * 2 + 5", "extra")
        self.assertEqual(controller._project, project_before)
        self.assertEqual(refusal, self.save_column(controller, sales, "extra", "[Amount] * 2 + 5", "extra"))
        self.assertNotEqual(refusal, "")

        self.assertEqual(controller.validate_calculated_column("extra", "[Amount] * 3", "extra"), "")
        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")
        self.assertEqual(self.rows(controller, extras, "extra"), [30, 60, 90, 120])
        self.assert_no_boxes()


    def import_csv(self, controller: StudioController, path: Path) -> str:
        self.assertTrue(controller._commit_import(path, parse_file(path)), controller.statusMessage)
        return str(controller.activeTableId)

    def typed_rows(self, controller: StudioController, source_id: str, column: str) -> list[tuple[str, str]]:
        """Values with their type and text, so 1, 1.00 and True are told apart."""
        return [(type(row.get(column)).__name__, repr(row.get(column)))
                for row in controller._loaded_candidates[source_id].rows]

    def test_duplicate_values_and_an_unrelated_column_evaluate_no_query(self) -> None:
        dups = self.root / "Dups.csv"
        dups.write_text("Region,Amount\nWest,10\nEast,10\nNorth,20\n", encoding="utf-8")
        controller = self.controller("settings.ini")
        sales = self.import_csv(controller, dups)
        self.assertTrue(self.add_calculated_column(controller, sales, "extra", "[Amount] * 2"))
        self.assertTrue(self.create_calculated_table(controller, sales, "extra", "Extras"))
        extras = self.source_id(controller, "Extras")
        self.assertEqual(self.rows(controller, extras, "extra"), [20, 40])
        original = StudioController._query_candidate
        with patch.object(StudioController, "_query_candidate", side_effect=original) as spy:
            self.assertEqual(self.save_column(controller, sales, "other", "[Amount] + 1"), "")
        self.assertEqual(spy.call_count, 0)
        self.assert_no_boxes()

    def test_equal_values_that_print_differently_are_a_change_and_reopen_matches(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 1", "extra"), "")
        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 1.00", "extra"), "")
        reopened = self.reopen(controller, "project")
        reopened_extras = self.source_id(reopened, "Extras")
        self.assertEqual(self.typed_rows(controller, extras, "extra"), self.typed_rows(reopened, reopened_extras, "extra"))
        self.assert_no_boxes()

    def test_broken_descendant_does_not_block_an_edit(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        other_path = self.root / "Other.csv"
        other_path.write_text("extra\n1\n2\n", encoding="utf-8")
        other = self.import_csv(controller, other_path)
        combined = append_candidates([controller._loaded_candidates[extras], controller._loaded_candidates[other]])
        self.assertTrue(controller._create_saved_query(
            "Both",
            [extras, other],
            combined,
            {"operation": "append", "source_ids": [extras, other]},
            {"extra": "whole_number"},
        ), controller.statusMessage)
        both = self.source_id(controller, "Both")
        # Append now unions columns by name (Table.Combine, from docs, not measured), so a renamed column no
        # longer breaks it; a file that is gone still does.
        other_path.unlink()
        reopened = self.reopen(controller, "project")
        both = self.source_id(reopened, "Both")
        self.assertIn(both, reopened._source_load_errors)
        self.clear_boxes()
        reopened.selectTable(self.source_id(reopened, "Sales"))
        self.assertEqual(
            reopened.save_calculated_column("extra", "[Amount] * 3", "extra"), ""
        )
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Sales"), "extra"), [30, 60, 90, 120])
        self.assertIn(both, reopened._source_load_errors)
        self.assert_no_boxes()

    def test_loaded_calculated_table_with_an_error_recomputes_and_clears_it(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        self.assertTrue(self.add_calculated_column(controller, extras, "inv", "1 / ([extra] - 50)"))
        self.sales_path.write_text("Region,Amount\nWest,25\nEast,20\n", encoding="utf-8")
        controller.refresh_all_sources()
        self.assertIn(extras, controller._source_load_errors)
        self.clear_boxes()
        self.sales_path.write_text(SALES, encoding="utf-8")
        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")
        self.assertNotIn(extras, controller._source_load_errors)
        self.assertEqual(self.rows(controller, extras, "extra"), [30, 60, 90, 120])

        reopened = self.reopen(controller, "project")
        reopened_extras = self.source_id(reopened, "Extras")
        self.assertEqual(self.typed_rows(controller, extras, "extra"), self.typed_rows(reopened, reopened_extras, "extra"))
        self.assert_no_boxes()

    def test_relationship_on_a_recomputed_column_refuses_the_edit(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        self.assertTrue(self.add_calculated_column(controller, extras, "k", "IF([extra] > 100, 1, [extra])"))
        keys_path = self.root / "Keys.csv"
        keys_path.write_text("fk\n20\n40\n", encoding="utf-8")
        keys = self.import_csv(controller, keys_path)
        controller.selectTable(sales)
        controller._project["model"]["relationships"].append({
            "relationship_version": 1,
            "id": "rel-keys-extras",
            "from": "Keys[fk]",
            "to": "Extras[k]",
            "from_table_id": keys,
            "from_column": "fk",
            "to_table_id": extras,
            "to_column": "k",
            "cardinality": "many_to_one",
            "cross_filter_direction": "single",
            "is_active": True,
        })
        project_before = copy.deepcopy(controller._project)
        message = self.save_column(controller, sales, "extra", "[Amount] * 10", "extra")
        self.assertIn("relationship", message)
        self.assertEqual(controller._project, project_before)
        self.assertEqual(self.rows(controller, sales, "extra"), [20, 40, 60, 80])
        self.assertEqual(self.rows(controller, extras, "extra"), [20, 40, 60, 80])
        self.assert_no_boxes()


    def all_typed_rows(self, controller: StudioController, source_id: str) -> list[list[tuple[str, str, str]]]:
        """Every cell with its column, type and text."""
        return [sorted((str(key), type(value).__name__, repr(value)) for key, value in row.items())
                for row in controller._loaded_candidates[source_id].rows]

    def assert_live_equals_reopen(self, controller: StudioController, name: str) -> None:
        live = self.all_typed_rows(controller, self.source_id(controller, name))
        reopened = self.reopen(controller, "project")
        self.assertEqual(live, self.all_typed_rows(reopened, self.source_id(reopened, name)))

    def test_descendant_with_a_load_error_is_recomputed_and_its_error_cleared(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        self.assertTrue(self.add_calculated_column(controller, extras, "tw", "[extra]"))
        self.assertTrue(self.create_calculated_table(controller, extras, "tw", "N"))
        n = self.source_id(controller, "N")
        self.assertTrue(self.add_calculated_column(controller, n, "inv", "1 / ([tw] - 50)"))
        self.sales_path.write_text("Region,Amount\nWest,25\nEast,20\n", encoding="utf-8")
        controller.refresh_all_sources()
        self.assertIn(n, controller._source_load_errors)
        self.assertNotIn(extras, controller._source_load_errors)
        self.clear_boxes()
        self.sales_path.write_text(SALES, encoding="utf-8")

        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")

        self.assertEqual(self.rows(controller, n, "tw"), [30, 60, 90, 120])
        self.assertNotIn(n, controller._source_load_errors)
        self.assert_live_equals_reopen(controller, "N")
        self.assert_no_boxes()

    def append_over_extras_and_a_reference(
        self, controller: StudioController, ref_column_expression: str
    ) -> tuple[str, str, str, str]:
        """Both = append(Extras, Ref), where Ref references another file and has the calculated column inv."""
        sales, extras = self.sales_with_extra_and_extras(controller)
        other_path = self.root / "Other.csv"
        other_path.write_text("extra\n1\n2\n", encoding="utf-8")
        other = self.import_csv(controller, other_path)
        self.assertTrue(controller._create_saved_query(
            "Ref",
            [other],
            controller._loaded_candidates[other],
            {"operation": "reference", "source_ids": [other]},
            {"extra": "whole_number"},
        ), controller.statusMessage)
        ref = self.source_id(controller, "Ref")
        self.assertTrue(self.add_calculated_column(controller, ref, "inv", ref_column_expression))
        combined = append_candidates([controller._loaded_candidates[extras], controller._query_candidates[ref]])
        self.assertTrue(controller._create_saved_query(
            "Both",
            [extras, ref],
            combined,
            {"operation": "append", "source_ids": [extras, ref]},
            {"extra": "whole_number"},
        ), controller.statusMessage)
        return sales, extras, ref, self.source_id(controller, "Both")

    def test_an_input_with_a_load_error_and_loaded_rows_does_not_leave_the_append_stale(self) -> None:
        controller = self.controller("settings.ini")
        sales, _extras, ref, both = self.append_over_extras_and_a_reference(controller, "1 / ([extra] - 9)")
        (self.root / "Other.csv").write_text("extra\n9\n2\n", encoding="utf-8")
        controller.refresh_all_sources()
        self.assertIn(ref, controller._source_load_errors)
        self.assertIn(ref, controller._loaded_candidates)
        self.clear_boxes()
        (self.root / "Other.csv").write_text("extra\n1\n2\n", encoding="utf-8")

        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 3", "extra"), "")

        self.assertIn(ref, controller._source_load_errors)
        self.assertEqual(self.rows(controller, both, "extra"), [30, 60, 90, 120, 1, 2])
        self.assert_live_equals_reopen(controller, "Both")
        self.assert_no_boxes()

    def test_a_still_failing_descendant_with_an_error_is_skipped_with_the_tables_over_it(self) -> None:
        controller = self.controller("settings.ini")
        sales, extras = self.sales_with_extra_and_extras(controller)
        self.assertTrue(self.add_calculated_column(controller, extras, "tw", "[extra]"))
        self.assertTrue(self.create_calculated_table(controller, extras, "tw", "N"))
        n = self.source_id(controller, "N")
        self.assertTrue(self.add_calculated_column(controller, n, "inv", "1 / ([tw] - 50)"))
        self.assertTrue(self.create_calculated_table(controller, n, "tw", "Below"))
        below = self.source_id(controller, "Below")
        self.sales_path.write_text("Region,Amount\nWest,25\nEast,20\n", encoding="utf-8")
        controller.refresh_all_sources()
        self.assertIn(n, controller._source_load_errors)
        self.clear_boxes()
        self.sales_path.write_text(SALES, encoding="utf-8")
        error_before = controller._source_load_errors[n]

        # extra becomes 50 in the second row, so N fails again.
        self.assertEqual(self.save_column(controller, sales, "extra", "[Amount] * 2 + 10", "extra"), "")

        self.assertEqual(self.rows(controller, extras, "extra"), [30, 50, 70, 90])
        self.assertEqual(controller._source_load_errors[n], error_before)
        self.assertEqual(self.rows(controller, n, "tw"), [20, 40, 60, 80])
        self.assertEqual(self.rows(controller, below, "tw"), [20, 40, 60, 80])
        self.assert_no_boxes()

    def test_a_column_renamed_only_in_case_is_still_compared(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.create_calculated_table(controller, sales, "Region", "Regions"))
        regions = self.source_id(controller, "Regions")
        steps = [{"op": "rename_column", "column": "Region", "new_name": "region"}]
        controller.selectTable(sales)
        raw = controller._raw_candidates[sales]
        self.assertTrue(controller._commit_transform_steps(
            sales, steps, apply_transformations(raw, steps), previewed_source=raw
        ), controller.statusMessage)
        self.sales_path.write_text("Region,Amount\nNorth,10\nSouth,20\nNorth,30\nSouth,40\n", encoding="utf-8")

        self.assertEqual(self.save_column(controller, sales, "other", "[Amount] + 1"), "")

        header = controller._loaded_candidates[regions].headers[0]
        self.assertEqual(self.rows(controller, regions, header), ["North", "South"])
        self.assert_live_equals_reopen(controller, "Regions")
        self.assert_no_boxes()


if __name__ == "__main__":
    unittest.main()
