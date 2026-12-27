"""CALC2: a calculated table is never silently blank because its saved Changed Type step is out of date.

The guard compares every calculated column a calculated table reads. The safety net covers the other routes: when the
saved conversion would turn every non-blank input value into an error and the input now has another type, the input's
type is used and a warning names the calculated table and the column.

Invented data only; offscreen; every message box is patched and asserted.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from PySide6.QtWidgets import QDialog

from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from test_calc2_fix_round import Calc2FixHelpers


class SafetyNetHelpers(Calc2FixHelpers):
    def import_csv(self, controller, name: str, text: str) -> str:
        path = self.root / f"{name}.csv"
        path.write_text(text, encoding="utf-8")
        self.assertTrue(controller._commit_import(path, parse_file(path)), controller.statusMessage)
        return str(controller.activeTableId)

    def column_type(self, controller, source_id: str, column: str) -> str:
        return controller._model_table_for_source(controller._project, source_id)["column_types"][column]

    def saved_steps(self, controller, source_id: str) -> list[dict]:
        return self.source_record(controller, source_id).get("transform_steps", [])

    def assert_warns(self, controller, table: str, column: str) -> None:
        self.assertIn(f"Calculated table {table!r}", controller.sourceWarning)
        self.assertIn(f"column {column!r}", controller.sourceWarning)

    def assert_saved_and_reopened(self, controller, table: str, column: str, rows: list, type_name: str):
        reopened = self.reopen(controller, "project")
        table_id = self.source_id(reopened, table)
        self.assertEqual(self.rows(reopened, table_id, column), rows)
        self.assertEqual(self.column_type(reopened, table_id, column), type_name)
        self.assert_warns(reopened, table, column)
        return reopened


class GuardEveryUsedColumnTests(SafetyNetHelpers):
    def test_an_edit_that_changes_the_type_of_another_used_column_is_refused(self) -> None:
        controller = self.controller("settings.ini")
        sales = self.import_sales(controller)
        self.assertTrue(self.add_calculated_column(controller, sales, "base", "[Amount] * 2"))
        self.assertTrue(self.add_calculated_column(controller, sales, "copy", "[base]"))
        self.assertTrue(self.create_calculated_table(controller, sales, "copy", "Copies"))
        copies = self.source_id(controller, "Copies")
        controller.selectTable(sales)
        project_before = json.dumps(controller._project, sort_keys=True)

        message = controller.save_calculated_column("base", "[Amount] > 15", "base")

        self.assertIn("'copy'", message)
        self.assertIn("'Copies'", message)
        self.assertIn("result type", message)
        self.assertEqual(json.dumps(controller._project, sort_keys=True), project_before)
        self.assertEqual(self.rows(controller, sales, "copy"), [20, 40, 60, 80])
        self.assertEqual(self.rows(controller, copies, "copy"), [20, 40, 60, 80])
        reopened = self.reopen(controller, "project")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Copies"), "copy"), [20, 40, 60, 80])
        self.assert_no_boxes()


class SafetyNetRouteTests(SafetyNetHelpers):
    def set_type_route(self, controller) -> tuple[str, str]:
        source = self.import_csv(controller, "Flags", "flag,k\ntrue,a\nfalse,b\n")
        self.assertTrue(controller.setColumnType("flag", "whole_number"), controller.statusMessage)
        self.assertTrue(self.add_calculated_column(controller, source, "copy", "[flag]"))
        self.assertTrue(self.create_calculated_table(controller, source, "copy", "D"))
        table_d = self.source_id(controller, "D")
        self.assertEqual(self.rows(controller, table_d, "copy"), [1, 0])  # UX25.B2: true is 1 (c0603)
        controller.selectTable(source)
        self.assertTrue(controller.setColumnType("flag", "boolean"), controller.statusMessage)
        return source, table_d

    def test_set_column_type_on_the_source_column(self) -> None:
        controller = self.controller("settings.ini")
        # A user's own conversion that fails on some values only is left alone, with no warning.
        mixed = self.import_csv(controller, "Mixed", "code,k\n1,a\nx,b\n")
        self.assertTrue(self.create_calculated_table(controller, mixed, "code", "Codes"))
        codes = self.source_id(controller, "Codes")
        controller.selectTable(codes)
        self.assertTrue(controller.setColumnType("code", "whole_number"), controller.statusMessage)
        self.assertEqual(self.rows(controller, codes, "code"), [1, None])
        self.assertEqual(controller.sourceWarning, "")
        source, table_d = self.set_type_route(controller)
        self.assertEqual(self.rows(controller, codes, "code"), [1, None])
        self.assertNotIn("'Codes'", controller.sourceWarning)
        steps = [dict(step) for step in self.saved_steps(controller, table_d)]

        self.assertEqual(self.rows(controller, source, "copy"), [True, False])
        self.assertEqual(self.rows(controller, table_d, "copy"), [True, False])
        self.assertEqual(self.column_type(controller, table_d, "copy"), "boolean")
        self.assert_warns(controller, "D", "copy")
        self.assertEqual(self.saved_steps(controller, table_d), steps)
        reopened = self.assert_saved_and_reopened(controller, "D", "copy", [True, False], "boolean")
        self.assertEqual(self.transform_preview(reopened, self.source_id(reopened, "D")), ["TRUE", "FALSE"])
        reopened.refresh_all_sources()
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "D"), "copy"), [True, False])
        self.assert_warns(reopened, "D", "copy")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "Codes"), "code"), [1, None])
        self.assertNotIn("'Codes'", reopened.sourceWarning)
        self.assert_no_boxes()

    def test_a_calculated_table_over_the_calculated_table_follows(self) -> None:
        controller = self.controller("settings.ini")
        source = self.import_csv(controller, "Flags", "flag,k\ntrue,a\nfalse,b\n")
        self.assertTrue(controller.setColumnType("flag", "whole_number"), controller.statusMessage)
        self.assertTrue(self.add_calculated_column(controller, source, "copy", "[flag]"))
        self.assertTrue(self.create_calculated_table(controller, source, "copy", "D"))
        table_d = self.source_id(controller, "D")
        self.assertTrue(self.create_calculated_table(controller, table_d, "copy", "E"))
        table_e = self.source_id(controller, "E")
        controller.selectTable(source)
        self.assertTrue(controller.setColumnType("flag", "boolean"), controller.statusMessage)

        self.assertEqual(self.rows(controller, table_e, "copy"), [True, False])
        reopened = self.assert_saved_and_reopened(controller, "E", "copy", [True, False], "boolean")
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "D"), "copy"), [True, False])
        self.assert_no_boxes()

    def test_power_query_close_and_apply_replacing_numbers_with_logicals(self) -> None:
        controller = self.controller("settings.ini")
        source = self.import_csv(controller, "Bits", "flag,k\n1,a\n0,b\n")
        self.assertTrue(controller.setColumnType("flag", "text"), controller.statusMessage)
        self.assertTrue(controller.setColumnType("flag", "whole_number"), controller.statusMessage)
        self.assertTrue(self.add_calculated_column(controller, source, "copy", "[flag]"))
        self.assertTrue(self.create_calculated_table(controller, source, "copy", "D"))
        table_d = self.source_id(controller, "D")
        self.assertEqual(self.rows(controller, table_d, "copy"), [1, 0])
        controller.selectTable(source)
        notes: list[str] = []

        def replace_and_apply(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source))
            for step in (
                {"op": "convert_type", "column": "flag", "type": "text"},
                {"op": "replace_value", "column": "flag", "value": "1", "replacement": "true"},
                {"op": "replace_value", "column": "flag", "value": "0", "replacement": "false"},
                {"op": "convert_type", "column": "flag", "type": "boolean"},
            ):
                self.assertTrue(dialog._add_step(step), dialog.error_label.text())
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=replace_and_apply):
            self.assertTrue(controller.transform_data_dialog(), controller.statusMessage)

        self.assertEqual(self.rows(controller, source, "copy"), [True, False])
        self.assertEqual(self.rows(controller, table_d, "copy"), [True, False])
        self.assertEqual(self.column_type(controller, table_d, "copy"), "boolean")
        self.assert_warns(controller, "D", "copy")

        def preview_note(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(table_d))
            notes.append(dialog.preview_stale_note.text())
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        reopened = self.assert_saved_and_reopened(controller, "D", "copy", [True, False], "boolean")
        table_d = self.source_id(reopened, "D")
        with patch.object(TransformDataDialog, "exec", new=preview_note):
            self.assertTrue(reopened.transform_data_dialog(), reopened.statusMessage)
        self.assertIn("Calculated table 'D'", notes[0])
        self.assertEqual(self.rows(reopened, table_d, "copy"), [True, False])
        self.assert_no_boxes()

    def test_file_refresh_turns_an_all_blank_column_into_logicals(self) -> None:
        controller = self.controller("settings.ini")
        source = self.import_csv(controller, "Orders", "amount,k\n1,a\n2,b\n")
        self.assertTrue(self.add_calculated_column(controller, source, "big", "IF([amount] > 100, TRUE())"))
        self.assertTrue(self.create_calculated_table(controller, source, "big", "D"))
        table_d = self.source_id(controller, "D")
        self.assertEqual(self.rows(controller, table_d, "big"), [None])

        # While the project is healthy, reopening and saving it again changes nothing and warns about nothing.
        # The saved file's `modified_at` is a fresh wall-clock read on every save; freeze it for this round
        # trip so the byte comparison checks the project's content, not whether both saves landed in the same
        # clock second (reopening and re-saving does real work between them, so under load they do not always).
        path = self.root / "healthy.npa"
        with patch("analytics_studio.project.utc_now", return_value="2026-01-01T00:00:00Z"):
            self.assertTrue(controller._save_to(path), controller.statusMessage)
            saved = path.read_bytes()
            controller = self.controller("healthy-reopened.ini")
            self.assertTrue(controller.open_project_path(path), controller.statusMessage)
            self.assertFalse(controller._dirty)
            self.assertEqual(controller.sourceWarning, "")
            self.assertEqual(self.rows(controller, self.source_id(controller, "D"), "big"), [None])
            self.assertTrue(controller._save_to(path), controller.statusMessage)
            self.assertEqual(path.read_bytes(), saved)
        source = self.source_id(controller, "Orders")
        table_d = self.source_id(controller, "D")
        (self.root / "Orders.csv").write_text("amount,k\n200,a\n2,b\n", encoding="utf-8")
        controller.selectTable(source)

        controller.refresh_source()

        self.assertEqual(self.rows(controller, table_d, "big"), [True, None])
        self.assertEqual(self.column_type(controller, table_d, "big"), "boolean")
        self.assert_warns(controller, "D", "big")
        reopened = self.assert_saved_and_reopened(controller, "D", "big", [True, None], "boolean")
        reopened.selectTable(self.source_id(reopened, "D"))
        reopened.refresh_source()
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "D"), "big"), [True, None])
        # The input goes back to all blank: the saved step is right again and the warning goes away.
        (self.root / "Orders.csv").write_text("amount,k\n1,a\n2,b\n", encoding="utf-8")
        reopened.refresh_all_sources()
        self.assertEqual(self.rows(reopened, self.source_id(reopened, "D"), "big"), [None])
        self.assertNotIn("Calculated table", reopened.sourceWarning)
        self.assert_no_boxes()
