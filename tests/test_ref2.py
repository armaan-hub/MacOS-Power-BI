"""REF2 pass 1: a pasted Blank Query that starts from another query is stored as a reference query.

``let Source = <ExistingQuery>, ... in <name>`` (no steps when the script is only that) creates a reference query of the
parent with one m_script step. Values and column types must equal one script run over the parent's data, and every
refusal leaves the project unchanged. Real controller, offscreen; no dialog is shown.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import PowerQueryMEditorDialog
from analytics_studio.file_import import parse_file
from analytics_studio.project import ProjectFileError
from analytics_studio.query_parameters import validate_query_parameters
from analytics_studio.transformations import apply_transformations, column_types_after_steps

REFUSED = "Could not create query"


def script_step(script: str) -> dict:
    return {"op": "m_script", "script": script, "source_binding": "Source"}


class ReferenceFromScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.csv = self.root / "Sales.csv"
        self.csv.write_text(
            "Region,Units,Price,Day\n"
            " North ,2,1.5,2024-01-15\n"
            "South,5,1.5,2024-01-20\n"
            ",1,12,2024-02-03\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def csv_controller(self) -> tuple[StudioController, str]:
        controller = self.controller()
        self.assertTrue(controller._commit_import(self.csv, parse_file(self.csv)))
        return controller, controller._active_model_table_name()

    def source_named(self, controller: StudioController, name: str) -> dict:
        """The data source of the model table ``name`` (the M name of a query)."""
        table = next(item for item in controller._project["model"]["tables"] if item["name"] == name)
        source_id = table.get("source_id") or table["id"]
        return next(item for item in controller._project["data_sources"] if item["id"] == source_id)

    def expected_for(self, controller: StudioController, parent_name: str, script: str):
        """One script over the parent's Power Query rows with the types project open reads (the reference check)."""
        parent = self.source_named(controller, parent_name)
        raw = controller._query_candidates.get(parent["id"]) or controller._loaded_candidates[parent["id"]]
        types = controller._project["model"]["tables"]
        table = next(item for item in types if item.get("source_id") == parent["id"] or item.get("id") == parent["id"])
        initial = dict(table.get("column_types", {}))
        steps = [script_step(script)]
        result = apply_transformations(raw, steps, initial_types=initial)
        return result, column_types_after_steps(
            raw.headers, steps, output_headers=result.headers, initial_types=initial, source_candidate=raw,
        )

    def assert_matches_one_script(self, controller, parent_name: str, child_name: str, script: str) -> None:
        expected, expected_types = self.expected_for(controller, parent_name, script)
        child = self.source_named(controller, child_name)
        result = controller._query_candidates[child["id"]]
        self.assertEqual(list(result.headers), list(expected.headers))
        self.assertEqual([dict(row) for row in result.rows], [dict(row) for row in expected.rows])
        table = next(item for item in controller._project["model"]["tables"] if item.get("source_id") == child["id"])
        self.assertEqual(table["column_types"], expected_types)

    def create(self, controller, name: str, script: str) -> bool:
        return controller.create_query_from_script(name, script)

    def assert_refused(self, controller, name: str, script: str) -> None:
        before = deepcopy(controller._project)
        self.assertFalse(self.create(controller, name, script), script)
        self.assertIn(REFUSED, controller.statusMessage)
        self.assertEqual(controller._project, before)

    # --- accepted shapes -----------------------------------------------------------------------------------------

    def test_one_step_matches_one_script_over_the_parent(self) -> None:
        controller, parent = self.csv_controller()
        script = (
            f"let\n    Source = {parent},\n"
            '    Kept = Table.SelectRows(Source, each [Units] > 1),\n'
            '    Sales = Table.AddColumn(Kept, "Sales", each [Units] * [Price], type number)\n'
            "in\n    Sales"
        )
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        child = self.source_named(controller, "Child")
        self.assertEqual(child["query_definition"], {"operation": "reference", "source_ids": [self.source_named(controller, parent)["id"]]})
        self.assertEqual([step["op"] for step in child["transform_steps"]], ["m_script"])
        self.assertEqual(child["transform_steps"][0]["source_binding"], "Source")
        self.assert_matches_one_script(controller, parent, "Child", script)

    def test_no_step_form_is_a_plain_reference(self) -> None:
        controller, parent = self.csv_controller()
        script = f"// start from the sales rows\nlet\n    Source = {parent}\nin\n    Source"
        self.assertTrue(self.create(controller, "Copy", script), controller.statusMessage)
        child = self.source_named(controller, "Copy")
        self.assertEqual(child["transform_steps"], [])
        self.assertEqual(len(controller._rows), 3)

    def test_quoted_parent_name_and_source_used_again(self) -> None:
        controller, parent = self.csv_controller()
        quoted = f'#"{parent}"'
        script = (
            f"let Source = {quoted}, Kept = Table.SelectRows(Source, each [Units] > 1), "
            "Joined = Table.Combine({Kept, Source}) in #\"Joined\""
        )
        self.assertTrue(self.create(controller, "Joined Rows", script), controller.statusMessage)
        self.assert_matches_one_script(controller, parent, "Joined Rows", script)

    def test_script_query_parent_keeps_padded_text_null_and_empty(self) -> None:
        controller, _parent = self.csv_controller()
        parent_script = 'let S = #table(type table [A = text, N = number], {{"  pad  ", 1}, {null, 2}, {"", 3}}) in S'
        self.assertTrue(self.create(controller, "Padded", parent_script), controller.statusMessage)
        script = "let Source = Padded, Same = Table.SelectRows(Source, each [N] > 0) in Same"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        # The Power Query rows keep the padding; the model stores text under the VertiPaq rule (trailing spaces dropped).
        self.assertEqual([row["A"] for row in controller._query_candidates[self.source_named(controller, "Child")["id"]].rows],
                         ["  pad  ", None, ""])
        self.assertEqual([row["A"] for row in controller._rows], ["  pad", None, ""])
        self.assert_matches_one_script(controller, "Padded", "Child", script)

    def test_special_values_match_one_script(self) -> None:
        controller, _parent = self.csv_controller()
        parent_script = (
            "let S = #table(type table [A = text, N = number, D = number, T = date, M = datetime], "
            "{{null, 9007199254740993, 0.1, #date(2024, 2, 29), #datetime(2024, 1, 2, 3, 4, 5)}, "
            "{\"x\", 0, -2.5, #date(2000, 1, 1), #datetime(2000, 1, 1, 0, 0, 0)}}) in S"
        )
        self.assertTrue(self.create(controller, "Values", parent_script), controller.statusMessage)
        script = (
            "let Source = Values, Bad = Table.AddColumn(Source, \"Ratio\", "
            "each if [N] = 0 then error \"zero\" else [N] / 2, type number) in Bad"
        )
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        self.assert_matches_one_script(controller, "Values", "Child", script)
        empty = "let Source = Values, None = Table.SelectRows(Source, each false) in None"
        self.assertTrue(self.create(controller, "Empty", empty), controller.statusMessage)
        self.assertEqual(controller._rows, [])

    def test_save_reopen_and_refresh_are_identical_with_a_csv_parent(self) -> None:
        controller, parent = self.csv_controller()
        script = f"let Source = {parent}, Kept = Table.SelectRows(Source, each [Units] > 1) in Kept"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        project_path = self.root / "reference.npa"
        self.assertTrue(controller._save_to(project_path))
        reopened = self.controller("reopened.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual([dict(row) for row in reopened._rows], [dict(row) for row in controller._rows])
        self.csv.write_text("Region,Units,Price,Day\nEast,4,2,2024-03-01\nWest,1,2,2024-03-02\n", encoding="utf-8")
        reopened.refresh_source()
        self.assertEqual([row["Region"] for row in reopened._rows], ["East"])

    def test_save_reopen_and_refresh_with_a_script_query_parent(self) -> None:
        controller = self.controller()
        parent_script = 'let S = #table(type table [A = text, N = number], {{"  pad  ", 1}, {"b", 2}}) in S'
        self.assertTrue(self.create(controller, "Padded", parent_script), controller.statusMessage)
        script = "let Source = Padded, Kept = Table.SelectRows(Source, each [N] > 0) in Kept"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        project_path = self.root / "script_parent.npa"
        self.assertTrue(controller._save_to(project_path))
        reopened = self.controller("script_reopened.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        reopened.refresh_source()
        self.assertEqual([row["A"] for row in reopened._rows], ["  pad", "b"])  # model text: trailing spaces dropped

    # --- refusals: the project does not change -------------------------------------------------------------------

    def test_refusals_leave_the_project_unchanged(self) -> None:
        controller, parent = self.csv_controller()
        cases = {
            "missing parent": ("Child", "let Source = Nowhere in Source"),
            "parent is the new name": (parent, f"let Source = {parent} in Source"),
            "other query read": ("Child", f"let Source = {parent}, Other = Sales2 in Other"),
            "file read": ("Child", f'let Source = {parent}, F = File.Contents("x.csv") in F'),
            "shared": ("Child", f"let Source = {parent}, S = #shared in S"),
            "parameter read": ("Child", f"let Source = {parent}, P = Limit in P"),
            "volatile": (
                "Child",
                f'let Source = {parent}, R = Table.AddColumn(Source, "R", each Number.Random(), type number) in R',
            ),
        }
        for label, (name, script) in cases.items():
            with self.subTest(label):
                self.assert_refused(controller, name, script)

    def test_library_name_collision_is_refused(self) -> None:
        controller, parent = self.csv_controller()
        self.assertTrue(self.create(controller, "Table", f"let Source = {parent} in Source"), controller.statusMessage)
        self.assert_refused(
            controller, "Child", f"let Source = {parent}, Kept = Table.SelectRows(Source, each true) in Kept"
        )

    def test_parent_load_disabled_and_refresh_excluded_are_referenced(self) -> None:
        controller, parent = self.csv_controller()
        self.assertTrue(self.create(controller, "Base", f"let Source = {parent} in Source"), controller.statusMessage)
        base_id = self.source_named(controller, "Base")["id"]
        self.assertTrue(controller.setQueryLoadEnabled(base_id, False))
        self.assertTrue(controller.setQueryRefreshIncluded(base_id, False))
        script = "let Source = Base, Kept = Table.SelectRows(Source, each [Units] > 1) in Kept"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        self.assertEqual(len(controller._rows), 2)

    def test_reference_of_a_reference_follows_its_parent(self) -> None:
        controller, parent = self.csv_controller()
        self.assertTrue(self.create(controller, "First", f"let Source = {parent}, K = Table.SelectRows(Source, each [Units] > 1) in K"))
        self.assertTrue(self.create(controller, "Second", "let Source = First in Source"), controller.statusMessage)
        self.assertEqual([row["Units"] for row in controller._rows], [2, 5])

    def test_parent_column_removed_fails_only_the_child(self) -> None:
        controller, parent = self.csv_controller()
        script = f"let Source = {parent}, K = Table.SelectRows(Source, each [Units] > 1) in K"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        child_id = self.source_named(controller, "Child")["id"]
        parent_id = self.source_named(controller, parent)["id"]
        project_path = self.root / "removed.npa"
        self.assertTrue(controller._save_to(project_path))
        self.csv.write_text("Region,Price,Day\nEast,2,2024-03-01\n", encoding="utf-8")
        reopened = self.controller("after_edit.ini")
        with patch("analytics_studio.controller.QMessageBox"):  # a failed rebuild may show a message box
            self.assertTrue(reopened.open_project_path(project_path))
        self.assertIn(child_id, reopened._source_load_errors)
        self.assertNotIn(parent_id, reopened._source_load_errors)

    # --- pass 1 cases the dialogs make possible ------------------------------------------------------------------

    def rename_query(self, controller: StudioController, source_id: str, new_name: str) -> bool:
        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
            dialog.query_name_edit.setText(new_name)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=action):
            return controller.transform_data_dialog()

    def test_parent_renamed_then_a_new_query_takes_the_old_name(self) -> None:
        controller, parent = self.csv_controller()
        script = f"let Source = {parent}, K = Table.SelectRows(Source, each [Units] > 1) in K"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        child_id = self.source_named(controller, "Child")["id"]
        parent_id = self.source_named(controller, parent)["id"]
        before_rows = [dict(row) for row in controller._rows]
        self.assertTrue(self.rename_query(controller, parent_id, "RenamedSales"), controller.statusMessage)
        self.assertEqual([dict(row) for row in controller._loaded_candidates[child_id].rows], before_rows)
        taken = 'let S = #table(type table [A = number], {{1}}) in S'
        self.assertTrue(self.create(controller, parent, taken), controller.statusMessage)
        self.assertEqual([dict(row) for row in controller._loaded_candidates[child_id].rows], before_rows)
        self.assertEqual(self.source_named(controller, "Child")["query_definition"]["source_ids"], [parent_id])

    def test_parent_delete_is_refused_and_leaves_the_project_unchanged(self) -> None:
        controller, parent = self.csv_controller()
        self.assertTrue(self.create(controller, "Child", f"let Source = {parent} in Source"), controller.statusMessage)
        parent_id = self.source_named(controller, parent)["id"]
        before = deepcopy(controller._project)
        with patch("analytics_studio.controller.QMessageBox"):
            self.assertFalse(controller.removeTable(parent_id), controller.statusMessage)
        self.assertEqual(controller._project, before)

    def test_parent_with_a_calculated_column_passes_only_its_power_query_rows(self) -> None:
        controller, parent = self.csv_controller()
        self.assertTrue(controller.selectTable(self.source_named(controller, parent)["id"]))
        self.assertEqual(controller.save_calculated_column("Double", "[Units] * 2"), "", controller.statusMessage)
        script = f"let Source = {parent}, K = Table.SelectRows(Source, each [Units] > 1) in K"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        child_table = next(item for item in controller._project["model"]["tables"] if item["name"] == "Child")
        self.assertNotIn("Double", child_table.get("column_types", {}))
        self.assert_matches_one_script(controller, parent, "Child", script)

    def test_parent_column_added_then_type_changed_fails_only_the_child(self) -> None:
        controller, parent = self.csv_controller()
        script = f"let Source = {parent}, K = Table.SelectRows(Source, each [Units] > 1) in K"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        child_id = self.source_named(controller, "Child")["id"]
        parent_id = self.source_named(controller, parent)["id"]
        project_path = self.root / "typed.npa"
        self.assertTrue(controller._save_to(project_path))
        self.csv.write_text("Region,Units,Price,Day,Extra\nEast,4,2,2024-03-01,x\nWest,1,2,2024-03-02,y\n", encoding="utf-8")
        added = self.controller("added.ini")
        self.assertTrue(added.open_project_path(project_path))
        added.refresh_source()
        self.assertEqual([row["Units"] for row in added._rows], [4])
        self.csv.write_text("Region,Units,Price,Day\nEast,pass,2,2024-03-01\n", encoding="utf-8")
        typed = self.controller("typed.ini")
        with patch("analytics_studio.controller.QMessageBox"):
            self.assertTrue(typed.open_project_path(project_path))
        self.assertIn(child_id, typed._source_load_errors)
        self.assertNotIn(parent_id, typed._source_load_errors)

    # --- pass 2: Blank Query preview, Done and create; Advanced Editor; formula bar -------------------------------

    def blank_dialog(self, controller: StudioController, script: str, accept: bool = True) -> tuple[bool, dict]:
        seen: dict = {}

        def action(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            seen["dialog"] = dialog
            dialog.editor.setPlainText(script)
            dialog._preview_query()
            seen["enabled"] = dialog.done_button.isEnabled()
            seen["status"] = dialog.status_label.text()
            if accept:
                dialog._accept_query()
            return QDialog.DialogCode.Accepted if dialog.result() == QDialog.DialogCode.Accepted else QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=action), patch("analytics_studio.controller.QMessageBox"):
            ok = controller.blank_query_dialog()
        return ok, seen

    def test_blank_query_preview_and_done_match_create(self) -> None:
        controller, parent = self.csv_controller()
        script = f"let Source = {parent}, K = Table.SelectRows(Source, each [Units] > 1) in K"
        ok, seen = self.blank_dialog(controller, script, accept=False)
        self.assertTrue(seen["enabled"], seen["status"])
        preview, reason = controller._reference_preview("Query9", script)
        self.assertIsNone(reason)
        ok, seen = self.blank_dialog(controller, script)
        self.assertTrue(ok, controller.statusMessage)
        child_id = self.source_named(controller, controller._active_model_table_name())["id"]
        self.assertEqual([dict(row) for row in controller._query_candidates[child_id].rows], [dict(row) for row in preview.rows])

    def test_blank_query_refusals_match_create(self) -> None:
        controller, parent = self.csv_controller()
        for script in (f"let Source = {parent}, F = File.Contents(\"x.csv\") in F", "let Source = Nowhere in Source"):
            with self.subTest(script=script):
                ok, seen = self.blank_dialog(controller, script, accept=False)
                self.assertFalse(seen["enabled"])
                before = deepcopy(controller._project)
                self.assertFalse(controller.create_query_from_script("Query9", script))
                self.assertIn(REFUSED, controller.statusMessage)
                self.assertEqual(controller._project, before)
                if script == "let Source = Nowhere in Source":
                    # no such query: the script takes the existing path, whose refusal create reports with a prefix
                    detail = controller.statusMessage[len(f"{REFUSED}: "):]
                    self.assertTrue(seen["status"].startswith(detail), (detail, seen["status"]))  # preview adds "(line, column)"
                else:
                    _, reason = controller._reference_preview("Query9", script)
                    self.assertEqual(seen["status"], reason)
                    self.assertEqual(controller.statusMessage, reason)

    def test_step_expression_shows_the_parent_name_for_a_reference_script_step(self) -> None:
        from analytics_studio.power_query_m import step_expression_to_m

        script = "let Source = Sales, K = Table.SelectRows(Source, each [Units] > 1) in K"
        steps = [{"op": "m_script", "script": script, "source_binding": "Source"}]
        shown = step_expression_to_m(steps, "Child", 0, script_source_name="Sales")
        self.assertIn("Source = Sales", shown)
        own = step_expression_to_m(steps, "Child", 0)
        self.assertIn('Source = #"Child"', own)  # a plain query keeps its own name

    def open_editor(self, controller: StudioController, text: str | None, accept: bool) -> tuple[bool, dict]:
        seen: dict = {}

        def action(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            seen["dialog"] = dialog
            seen["text"] = dialog.editor.toPlainText()
            if text is not None:
                dialog.editor.setPlainText(text)
            if accept:
                dialog._accept_query()
            return QDialog.DialogCode.Accepted if dialog.result() == QDialog.DialogCode.Accepted else QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=action), patch("analytics_studio.controller.QMessageBox"):
            ok = controller.power_query_m_editor_dialog()
        return ok, seen

    def test_advanced_editor_shows_the_parent_name_and_done_unchanged_keeps_the_step(self) -> None:
        controller, parent = self.csv_controller()
        script = f"let Source = {parent}, K = Table.SelectRows(Source, each [Units] > 1) in K"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        child_id = self.source_named(controller, "Child")["id"]
        before_project = deepcopy(controller._project)
        before_rows = [dict(row) for row in controller._rows]
        ok, seen = self.open_editor(controller, None, accept=True)
        self.assertIn(f"Source = {parent}", seen["text"])
        self.assertNotIn("Source = Child", seen["text"])
        self.assertEqual(controller._project, before_project)
        self.assertEqual([dict(row) for row in controller._rows], before_rows)
        self.assertEqual(self.source_named(controller, "Child")["id"], child_id)

    def test_advanced_editor_refuses_another_query_in_the_source_line(self) -> None:
        controller, parent = self.csv_controller()
        self.assertTrue(self.create(controller, "Other", f"let Source = {parent} in Source"), controller.statusMessage)
        script = f"let Source = {parent}, K = Table.SelectRows(Source, each [Units] > 1) in K"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        before = deepcopy(controller._project)
        ok, seen = self.open_editor(controller, 'let Source = #"Other", K = Table.SelectRows(Source, each true) in K', accept=True)
        self.assertFalse(ok)
        self.assertIn("starts from", seen["dialog"].status_label.text())
        self.assertEqual(controller._project, before)

    def test_advanced_editor_after_parent_rename_shows_the_new_name(self) -> None:
        controller, parent = self.csv_controller()
        script = f"let Source = {parent}, K = Table.SelectRows(Source, each [Units] > 1) in K"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        parent_id = self.source_named(controller, parent)["id"]
        self.assertTrue(self.rename_query(controller, parent_id, "RenamedSales"), controller.statusMessage)
        child_id = self.source_named(controller, "Child")["id"]
        self.assertTrue(controller.selectTable(child_id))
        before_rows = [dict(row) for row in controller._rows]
        ok, seen = self.open_editor(controller, None, accept=True)
        self.assertIn("RenamedSales", seen["text"].split(",")[0])
        self.assertEqual([dict(row) for row in controller._loaded_candidates[child_id].rows], before_rows)
        self.assertTrue(self.create(controller, parent, 'let S = #table(type table [A = number], {{1}}) in S'), controller.statusMessage)
        self.assertEqual([dict(row) for row in controller._loaded_candidates[child_id].rows], before_rows)


class ReferenceReviewFaultTests(unittest.TestCase):
    """Review faults on pass 1: a draw is refused every time (F1), a parameter or function start keeps the existing path
    (F3), a failed validation sets the status (F4), and only a plain ``Source`` binding is a reference (F5).
    The helpers are the ones of ReferenceFromScriptTests (shared, not re-run here)."""

    setUpClass = classmethod(ReferenceFromScriptTests.setUpClass.__func__)
    setUp = ReferenceFromScriptTests.setUp
    tearDown = ReferenceFromScriptTests.tearDown
    controller = ReferenceFromScriptTests.controller
    csv_controller = ReferenceFromScriptTests.csv_controller
    source_named = ReferenceFromScriptTests.source_named
    create = ReferenceFromScriptTests.create
    assert_refused = ReferenceFromScriptTests.assert_refused


    def child_script(self, parent: str) -> str:
        return f'let Source = {parent}, N = Table.AddColumn(Source, "d", each Number.Random() > 0.5, type logical) in N'

    def test_a_draw_is_refused_every_time_whatever_the_random_values(self) -> None:
        controller, parent = self.csv_controller()
        script = self.child_script(parent)
        for value in (0.9, 0.1):
            with self.subTest(value=value), patch("random.random", return_value=value):
                self.assert_refused(controller, "Child", script)
        for _ in range(25):  # the real random source: two runs can agree by chance, the draw must still refuse
            self.assert_refused(controller, "Child", script)

    def test_a_parameter_start_takes_the_existing_path(self) -> None:
        controller, parent = self.csv_controller()
        controller._project["query_parameters"] = validate_query_parameters(
            [{"name": "p", "type": "text", "current_value": "padded "}]
        )
        script = "let Source = p, T = #table(type table [A = text], {{Source}}) in T"
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)
        child = self.source_named(controller, controller._active_model_table_name())
        self.assertEqual(child["kind"], "m_query")
        self.assertEqual([dict(row) for row in controller._raw_candidates[child["id"]].rows], [{"A": "padded "}])

    def test_a_library_start_takes_the_existing_path(self) -> None:
        controller, parent = self.csv_controller()
        script = 'let Source = Text.Upper, T = #table(type table [A = text], {{Source("abc")}}) in T'
        self.assertTrue(self.create(controller, "Child", script), controller.statusMessage)

    def test_a_wrong_case_query_name_is_still_refused(self) -> None:
        controller, parent = self.csv_controller()
        self.assertNotEqual(parent.lower(), parent)
        self.assert_refused(controller, "Child", f"let Source = {parent.lower()} in Source")
        self.assert_refused(controller, "Child", f"let Source = {parent.lower()}, T = Table.SelectRows(Source, each true) in T")

    def test_a_validation_failure_sets_the_status_and_returns_false(self) -> None:
        controller, parent = self.csv_controller()
        before = deepcopy(controller._project)
        with patch("analytics_studio.controller.validate_project", side_effect=ProjectFileError("forced")):
            self.assertFalse(self.create(controller, "Child", f"let Source = {parent} in Source"))
        self.assertEqual(controller.statusMessage, "Could not create query: forced")
        self.assertEqual(controller._project, before)

    def test_only_a_plain_source_binding_is_a_reference(self) -> None:
        controller, parent = self.csv_controller()
        scripts = (
            f'let #"Source" = {parent}, T = Table.SelectRows(#"Source", each true) in T',
            f"let Source = ({parent}), T = Table.SelectRows(Source, each true) in T",
        )
        for script in scripts:
            with self.subTest(script=script):
                _, reason = controller._reference_preview("Child", script)
                self.assertIsNotNone(reason)
                self.assert_refused(controller, "Child", script)


if __name__ == "__main__":
    unittest.main()
