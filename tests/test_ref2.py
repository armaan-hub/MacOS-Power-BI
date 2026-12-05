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
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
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


if __name__ == "__main__":
    unittest.main()
