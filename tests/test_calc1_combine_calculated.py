"""CALC1: appended and merged queries leave out model calculated columns.

Creation (dialog and editor paths), open, refresh, save and reopen must agree on the columns and rows.
Projects saved before the fix (combine steps naming a calculated column) are repaired on open.
Invented data only; offscreen; every dialog is patched.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog, QToolButton

from analytics_studio.calculated_column_dialog import CalculatedColumnDialog
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file, without_calculated_columns
from analytics_studio.local_table_dialogs import (
    AppendQueriesDialog,
    MergeQueriesDialog,
    TransformDataDialog,
)
from analytics_studio.measures import normalize_measure


NORTH = "id,amount,region\nN1,10,North\nN2,3,North\n"
SOUTH = "id,amount,region\nS1,20,South\n"
WEST = "id,amount,region\nW1,7,West\n"


def snapshot(controller: StudioController, source_id: str) -> tuple[list[str], list[tuple[str, ...]]]:
    """Columns and rows of a loaded table, as text, for stage-by-stage comparison."""
    candidate = controller._loaded_candidates[source_id]
    headers = list(candidate.headers)
    rows = [tuple(str(row.get(header, "")) for header in headers) for row in candidate.rows]
    return headers, rows


def double_relationship(query_id: str, south_id: str) -> dict:
    """Active many-to-one relationship from the combined query's Double column to South's id."""
    return {
        "relationship_version": 1,
        "id": "rel-double",
        "from": "Combined[Double]",
        "to": "South[id]",
        "from_table_id": query_id,
        "from_column": "Double",
        "to_table_id": south_id,
        "to_column": "id",
        "cardinality": "many_to_one",
        "cross_filter_direction": "single",
        "is_active": True,
    }


class CalcCombineBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.warnings: list[str] = []
        # Every modal dialog is patched so no test can block: warnings are kept for assertions; critical,
        # information and question calls are recorded and fail the test unless it clears them.
        self.other_dialogs: list[str] = []
        patchers = [
            patch(
                "analytics_studio.controller.QMessageBox.warning",
                side_effect=lambda *args, **kwargs: self.warnings.append(str(args[2])),
            ),
        ]
        for kind in ("critical", "information", "question"):
            patchers.append(patch(
                f"analytics_studio.controller.QMessageBox.{kind}",
                side_effect=lambda *args, _kind=kind, **kwargs: self.other_dialogs.append(
                    f"{_kind}: {args[2] if len(args) > 2 else ''}"
                ),
            ))
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.assert_no_unexpected_dialogs)

    def assert_no_unexpected_dialogs(self) -> None:
        self.assertEqual(self.other_dialogs, [])

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def controller(self, name: str) -> StudioController:
        settings = QSettings(str(self.root / name), QSettings.Format.IniFormat)
        return StudioController(self.app, settings)

    def write(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def import_table(self, controller: StudioController, name: str, text: str) -> str:
        path = self.write(name, text)
        self.assertTrue(controller._commit_import(path, parse_file(path)))
        return str(controller.activeTableId)

    def add_calc(self, controller: StudioController, name: str, expression: str) -> bool:
        """Add a calculated column to the active table through the real dialog."""
        table = controller._model_table_for_source(controller._project, controller.activeTableId)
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

    def append(self, controller: StudioController, source_ids: list[str], name: str) -> bool:
        """Create an append query through the controller's dialog path, accepting the real dialog."""
        def factory(*args, **kwargs):
            dialog = AppendQueriesDialog(*args, **kwargs)
            first, second = source_ids
            dialog.first_combo.setCurrentIndex(dialog.first_combo.findData(first))
            dialog.second_combo.setCurrentIndex(dialog.second_combo.findData(second))
            dialog.query_name_edit.setText(name)
            dialog.exec = lambda: (dialog._accept_query(), dialog.result())[1]
            return dialog

        with patch("analytics_studio.controller.AppendQueriesDialog", side_effect=factory):
            return controller.append_queries_dialog()

    def merge(self, controller: StudioController, left: str, right: str, name: str,
              join_kind: str = "inner") -> bool:
        def factory(*args, **kwargs):
            dialog = MergeQueriesDialog(*args, **kwargs)
            dialog.left_combo.setCurrentIndex(dialog.left_combo.findData(left))
            dialog.right_combo.setCurrentIndex(dialog.right_combo.findData(right))
            dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData(join_kind))
            dialog.query_name_edit.setText(name)
            dialog.exec = lambda: (dialog._accept_query(), dialog.result())[1]
            return dialog

        with patch("analytics_studio.controller.MergeQueriesDialog", side_effect=factory):
            return controller.merge_queries_dialog()

    def query_id(self, controller: StudioController, name: str) -> str:
        for source in controller._project["data_sources"]:
            if source.get("kind") == "query" and source.get("name") == name:
                return str(source["id"])
        raise AssertionError(f"no query named {name!r}")

    def table_id(self, controller: StudioController, name: str) -> str:
        for source in controller._project["data_sources"]:
            if source.get("name") == name:
                return str(source["id"])
        raise AssertionError(f"no source named {name!r}")

    def reopen(self, controller: StudioController, path: Path, name: str) -> StudioController:
        self.assertTrue(controller._save_to(path))
        reopened = self.controller(name)
        self.assertTrue(reopened.open_project_path(path))
        return reopened

    def assert_stages(self, controller: StudioController, query_name: str,
                      expected_headers: list[str], expected_rows: list[tuple[str, ...]]) -> None:
        """Columns and rows of the query at each stage must match and never contain a calculated column."""
        path = self.root / f"stages-{uuid4().hex}.npa"
        query_id = self.query_id(controller, query_name)
        stages = [snapshot(controller, query_id)]
        controller.refresh_all_sources()
        stages.append(snapshot(controller, query_id))
        controller.selectTable(query_id)
        controller.refresh_source()
        stages.append(snapshot(controller, query_id))
        reopened = self.reopen(controller, path, f"stage-{uuid4().hex}.ini")
        stages.append(snapshot(reopened, self.query_id(reopened, query_name)))
        reopened.refresh_all_sources()
        stages.append(snapshot(reopened, self.query_id(reopened, query_name)))
        again = self.reopen(reopened, path, f"stage-{uuid4().hex}.ini")
        stages.append(snapshot(again, self.query_id(again, query_name)))
        for headers, rows in stages:
            self.assertEqual(headers, expected_headers)
            self.assertEqual(rows, expected_rows)
            self.assertNotIn("Double", headers)
            self.assertNotIn("Flag", headers)
        self.assertEqual(self.warnings, [])


class AppendCreationTests(CalcCombineBase):
    def two_tables(self, controller: StudioController) -> tuple[str, str]:
        north = self.import_table(controller, "North.csv", NORTH)
        south = self.import_table(controller, "South.csv", SOUTH)
        return north, south

    def test_calc_on_first_input_is_left_out_of_the_append(self) -> None:
        controller = self.controller("first.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        self.assertIn("Calculated columns are not included: Double.", controller.statusMessage)
        headers, rows = snapshot(controller, self.query_id(controller, "Combined"))
        self.assertEqual(headers, ["id", "amount", "region"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(snapshot(controller, north)[0], ["id", "amount", "region", "Double"])
        self.assert_stages(controller, "Combined", ["id", "amount", "region"], [
            ("N1", "10", "North"), ("N2", "3", "North"), ("S1", "20", "South"),
        ])

    def test_calc_on_second_input_is_left_out_of_the_append(self) -> None:
        controller = self.controller("second.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        self.assert_stages(controller, "Combined", ["id", "amount", "region"], [
            ("N1", "10", "North"), ("N2", "3", "North"), ("S1", "20", "South"),
        ])

    def test_boolean_calc_on_both_inputs_is_left_out_of_the_append(self) -> None:
        controller = self.controller("both-bool.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Flag", "[amount] > 5"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Flag", "[amount] > 5"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        self.assertIn("Flag", controller.statusMessage)
        self.assert_stages(controller, "Combined", ["id", "amount", "region"], [
            ("N1", "10", "North"), ("N2", "3", "North"), ("S1", "20", "South"),
        ])

    def test_decimal_calc_on_one_side_and_boolean_on_the_other_with_one_name(self) -> None:
        controller = self.controller("decimal-bool.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Flag", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Flag", "[amount] > 5"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        self.assert_stages(controller, "Combined", ["id", "amount", "region"], [
            ("N1", "10", "North"), ("N2", "3", "North"), ("S1", "20", "South"),
        ])

    def test_calc_on_both_inputs_with_different_names_on_each_side(self) -> None:
        controller = self.controller("both-names.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Triple", "[amount] * 3"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        self.assertIn("Double, Triple", controller.statusMessage)
        self.assert_stages(controller, "Combined", ["id", "amount", "region"], [
            ("N1", "10", "North"), ("N2", "3", "North"), ("S1", "20", "South"),
        ])

    def test_append_of_an_append_keeps_calc_out_of_every_stage(self) -> None:
        controller = self.controller("chain.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [north, south], "First"))
        west = self.import_table(controller, "West.csv", WEST)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        first_id = self.query_id(controller, "First")
        self.assertTrue(self.append(controller, [first_id, west], "Second"))
        self.assert_stages(controller, "Second", ["id", "amount", "region"], [
            ("N1", "10", "North"), ("N2", "3", "North"), ("S1", "20", "South"), ("W1", "7", "West"),
        ])

    def test_calc_added_to_a_source_after_the_append_does_not_change_the_append(self) -> None:
        controller = self.controller("after.ini")
        north, south = self.two_tables(controller)
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        controller.selectTable(north)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assert_stages(controller, "Combined", ["id", "amount", "region"], [
            ("N1", "10", "North"), ("N2", "3", "North"), ("S1", "20", "South"),
        ])

    def test_calc_added_to_the_combined_query_itself_still_works(self) -> None:
        controller = self.controller("own-calc.ini")
        north, south = self.two_tables(controller)
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        controller.selectTable(self.query_id(controller, "Combined"))
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        path = self.root / "own.npa"
        reopened = self.reopen(controller, path, "own-reopened.ini")
        query_id = self.query_id(reopened, "Combined")
        headers, rows = snapshot(reopened, query_id)
        self.assertEqual(headers, ["id", "amount", "region", "Double"])
        self.assertEqual([row[3] for row in rows], ["20", "6", "40"])
        self.assertEqual(self.warnings, [])

    def test_append_of_a_different_schema_unions_the_columns_and_names_the_calculated_column(self) -> None:
        # UX4.2 DT-014: a schema mismatch is no longer refused. Power Query's Table.Combine keeps every column and fills the missing
        # ones with null (from docs, not measured); the dialog still names the calculated column it leaves out.
        controller = self.controller("refused.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        other = self.import_table(controller, "Other.csv", "id,score\nO1,5\n")
        dialog = AppendQueriesDialog(
            [{"sourceId": north, "displayName": "North"}, {"sourceId": other, "displayName": "Other"}],
            {
                north: without_calculated_columns(controller._loaded_candidates[north]),
                other: controller._loaded_candidates[other],
            },
            calculated_columns={north: ("Double",)},
        )
        dialog.first_combo.setCurrentIndex(dialog.first_combo.findData(north))
        dialog.second_combo.setCurrentIndex(dialog.second_combo.findData(other))
        dialog._refresh_preview()
        self.assertEqual(dialog.error_label.text(), "")
        self.assertIn("Calculated columns are not included: Double.", dialog.count_label.text())
        dialog.deleteLater()


class MergeCreationTests(CalcCombineBase):
    def test_calc_on_left_input_is_left_out_of_the_merge(self) -> None:
        controller = self.controller("merge-left.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.merge(controller, north, south, "Joined", join_kind="left_outer"))
        expected_headers = ["id", "amount", "region", "South.id", "South.amount", "South.region"]
        headers, rows = snapshot(controller, self.query_id(controller, "Joined"))
        self.assertEqual(headers, expected_headers)
        self.assertEqual(len(rows), 2)
        self.assertNotIn("Double", headers)

    def test_calc_on_right_input_is_left_out_of_the_merge(self) -> None:
        controller = self.controller("merge-right.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.merge(controller, north, south, "Joined"))
        headers, _rows = snapshot(controller, self.query_id(controller, "Joined"))
        self.assertNotIn("Double", headers)
        self.assertNotIn("Right.Double", headers)

    def test_calc_on_both_inputs_is_left_out_of_the_merge(self) -> None:
        controller = self.controller("merge-both.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.merge(controller, north, south, "Joined", join_kind="left_outer"))
        self.assertIn("Double", controller.statusMessage)
        headers, rows = snapshot(controller, self.query_id(controller, "Joined"))
        self.assertEqual(headers, ["id", "amount", "region", "South.id", "South.amount", "South.region"])
        self.assertEqual(len(rows), 2)
        # The merge reopens and refreshes with the same columns and rows.
        path = self.root / "merge-both.npa"
        reopened = self.reopen(controller, path, "merge-both-reopened.ini")
        self.assertEqual(snapshot(reopened, self.query_id(reopened, "Joined")), (headers, rows))
        reopened.refresh_all_sources()
        self.assertEqual(snapshot(reopened, self.query_id(reopened, "Joined")), (headers, rows))
        self.assertEqual(self.warnings, [])

    def test_calculated_column_is_not_offered_as_a_merge_key(self) -> None:
        controller = self.controller("merge-keys.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        candidates, calculated = controller._combine_dialog_inputs([
            {"sourceId": north}, {"sourceId": south},
        ])
        dialog = MergeQueriesDialog(
            [{"sourceId": north, "displayName": "North"}, {"sourceId": south, "displayName": "South"}],
            candidates,
            calculated_columns=calculated,
        )
        key_combos = [
            pair["left"] for pair in dialog._key_pair_rows
        ] + [pair["right"] for pair in dialog._key_pair_rows]
        for combo in key_combos:
            self.assertNotIn("Double", [combo.itemText(i) for i in range(combo.count())])
        dialog.deleteLater()


class EditorPathTests(CalcCombineBase):
    """Power Query editor combines.

    Editor-path tests for the new combines also pass on the pre-fix code, because the editor already left the
    calculated columns out of the combine; they are regression tests. The note assertions (the status text and the
    schema-mismatch text) fail on the pre-fix code, because the editor did not name the columns before the fix.
    """

    def test_editor_append_leaves_calculated_columns_out_and_survives_reopen(self) -> None:
        controller = self.controller("editor.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        accepted: list[str] = []

        def accept_append(dialog: AppendQueriesDialog) -> QDialog.DialogCode:
            dialog.query_name_edit.setText("Editor combined")
            dialog._accept_query()
            return QDialog.DialogCode.Accepted

        def accept_editor(dialog: TransformDataDialog) -> QDialog.DialogCode:
            button = dialog.findChild(QToolButton, "powerQueryAppendQueriesButton")
            self.assertIsNotNone(button)
            with patch.object(AppendQueriesDialog, "exec", new=accept_append):
                button.click()
            combined_id = dialog._query_order[-1]
            dialog._accept_candidate()
            accepted.append(combined_id)
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=accept_editor):
            self.assertTrue(controller.transform_data_dialog(), controller.statusMessage)
        self.assertEqual(len(accepted), 1)
        self.assertIn(north, controller._loaded_candidates)
        path = self.root / "editor.npa"
        reopened = self.reopen(controller, path, "editor-reopened.ini")
        query_id = self.query_id(reopened, "Editor combined")
        headers, rows = snapshot(reopened, query_id)
        self.assertEqual(headers, ["id", "amount", "region"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(snapshot(reopened, north)[0], ["id", "amount", "region", "Double"])
        reopened.refresh_all_sources()
        self.assertEqual(snapshot(reopened, query_id), (headers, rows))
        self.assertEqual(self.warnings, [])

    def test_editor_merge_with_calculated_columns_survives_close_and_apply_and_reopen(self) -> None:
        controller = self.controller("editor-merge.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        seen: dict[str, str] = {}

        def accept_merge(dialog: MergeQueriesDialog) -> QDialog.DialogCode:
            dialog.left_combo.setCurrentIndex(dialog.left_combo.findData(north))
            dialog.right_combo.setCurrentIndex(dialog.right_combo.findData(south))
            dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData("left_outer"))
            dialog.query_name_edit.setText("Editor merged")
            dialog._accept_query()
            seen["note"] = dialog.count_label.text()
            return QDialog.DialogCode.Accepted

        def accept_editor(dialog: TransformDataDialog) -> QDialog.DialogCode:
            button = dialog.findChild(QToolButton, "powerQueryMergeQueriesButton")
            self.assertIsNotNone(button)
            with patch.object(MergeQueriesDialog, "exec", new=accept_merge):
                button.click()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=accept_editor):
            self.assertTrue(controller.transform_data_dialog(), controller.statusMessage)
        self.assertIn("Calculated columns are not included: Double.", seen["note"])
        path = self.root / "editor-merge.npa"
        reopened = self.reopen(controller, path, "editor-merge-reopened.ini")
        query_id = self.query_id(reopened, "Editor merged")
        headers, rows = snapshot(reopened, query_id)
        self.assertEqual(headers, ["id", "amount", "region", "South.id", "South.amount", "South.region"])
        self.assertNotIn("Double", headers)
        self.assertEqual(snapshot(reopened, north)[0], ["id", "amount", "region", "Double"])
        reopened.refresh_all_sources()
        self.assertEqual(snapshot(reopened, query_id), (headers, rows))
        self.assertEqual(self.warnings, [])

    def test_editor_append_dialog_names_the_calculated_columns_it_leaves_out(self) -> None:
        controller = self.controller("editor-note.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        seen: dict[str, str] = {}

        def accept_append(dialog: AppendQueriesDialog) -> QDialog.DialogCode:
            dialog.first_combo.setCurrentIndex(dialog.first_combo.findData(north))
            dialog.second_combo.setCurrentIndex(dialog.second_combo.findData(south))
            dialog.query_name_edit.setText("Editor note")
            dialog._accept_query()
            seen["note"] = dialog.count_label.text()
            return QDialog.DialogCode.Accepted

        def accept_editor(dialog: TransformDataDialog) -> QDialog.DialogCode:
            button = dialog.findChild(QToolButton, "powerQueryAppendQueriesButton")
            self.assertIsNotNone(button)
            with patch.object(AppendQueriesDialog, "exec", new=accept_append):
                button.click()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=accept_editor):
            self.assertTrue(controller.transform_data_dialog(), controller.statusMessage)
        self.assertIn("Calculated columns are not included: Double.", seen["note"])
        self.assertEqual(self.warnings, [])

    def test_editor_append_of_a_different_schema_names_the_calculated_column(self) -> None:  # UX4.2 DT-014: no longer refused
        controller = self.controller("editor-refused.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        other = self.import_table(controller, "Other.csv", "id,score\nO1,5\n")
        seen: dict[str, str] = {}

        def refuse_append(dialog: AppendQueriesDialog) -> QDialog.DialogCode:
            dialog.first_combo.setCurrentIndex(dialog.first_combo.findData(north))
            dialog.second_combo.setCurrentIndex(dialog.second_combo.findData(other))
            dialog._refresh_preview()
            seen["error"] = dialog.error_label.text()
            seen["note"] = dialog.count_label.text()
            return QDialog.DialogCode.Rejected

        def accept_editor(dialog: TransformDataDialog) -> QDialog.DialogCode:
            button = dialog.findChild(QToolButton, "powerQueryAppendQueriesButton")
            self.assertIsNotNone(button)
            with patch.object(AppendQueriesDialog, "exec", new=refuse_append):
                button.click()
            return QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=accept_editor):
            controller.transform_data_dialog()
        self.assertEqual(seen["error"], "")
        self.assertIn("Calculated columns are not included: Double.", seen["note"])
        self.assertEqual(self.warnings, [])


class ReferenceAndCalculatedTableTests(CalcCombineBase):
    def test_reference_of_a_table_with_calc_keeps_the_existing_behaviour(self) -> None:
        controller = self.controller("reference.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        reference_id = "reference-check"
        project = controller._project
        project["data_sources"].append({
            "id": reference_id,
            "name": "NorthRef",
            "kind": "query",
            "load_enabled": True,
            "include_in_report_refresh": True,
            "query_definition": {"operation": "reference", "source_ids": [north]},
            "transform_steps": [],
        })
        project["model"]["tables"].append({
            "id": reference_id,
            "name": "NorthRef",
            "source_id": reference_id,
            "column_types": {"id": "text", "amount": "whole_number", "region": "text"},
        })
        path = self.root / "reference.npa"
        reopened = self.reopen(controller, path, "reference-reopened.ini")
        headers, rows = snapshot(reopened, self.query_id(reopened, "NorthRef"))
        self.assertEqual(headers, ["id", "amount", "region"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.warnings, [])

    def test_reference_of_an_append_then_append_keeps_calc_out_of_every_stage(self) -> None:
        controller = self.controller("ref-append.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [north, south], "First"))
        first_id = self.query_id(controller, "First")
        reference_id = "ref-of-first"
        controller._project["data_sources"].append({
            "id": reference_id,
            "name": "FirstRef",
            "kind": "query",
            "load_enabled": True,
            "include_in_report_refresh": True,
            "query_definition": {"operation": "reference", "source_ids": [first_id]},
            "transform_steps": [],
        })
        controller._project["model"]["tables"].append({
            "id": reference_id,
            "name": "FirstRef",
            "source_id": reference_id,
            "column_types": {"id": "text", "amount": "whole_number", "region": "text"},
        })
        # Reopen so the hand-added reference is loaded and listed as an append input (as in a real session).
        controller = self.reopen(controller, self.root / "ref-append.npa", "ref-append-reopened.ini")
        self.warnings.clear()
        west = self.import_table(controller, "West.csv", WEST)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [reference_id, west], "Second"))
        self.assert_stages(controller, "Second", ["id", "amount", "region"], [
            ("N1", "10", "North"), ("N2", "3", "North"), ("S1", "20", "South"), ("W1", "7", "West"),
        ])


class SavedShapeRepairTests(CalcCombineBase):
    """Projects saved with the fault: the combine keeps convert steps for the calculated column."""

    def save_broken_append(self, controller: StudioController, path: Path,
                           *, with_metadata: bool = False, with_relationship: bool = False) -> str:
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        query_id = self.query_id(controller, "Combined")
        source = next(item for item in controller._project["data_sources"] if item["id"] == query_id)
        steps = [{"op": "convert_type", "column": "Double", "type": "decimal_number"}]
        source["transform_steps"] = steps + list(source.get("transform_steps", []))
        if with_metadata:
            source["step_metadata"] = [{"name": "Typed Double", "description": ""}] + [
                {"name": "", "description": ""} for _ in source.get("transform_steps", [])[1:]
            ]
        if with_relationship:
            controller._project["model"]["relationships"].append({
                "relationship_version": 1,
                "id": "rel-double",
                "from": "Combined[Double]",
                "to": "South[id]",
                "from_table_id": query_id,
                "from_column": "Double",
                "to_table_id": self.table_id(controller, "South.csv"),
                "to_column": "id",
                "cardinality": "many_to_one",
                "cross_filter_direction": "single",
                "is_active": True,
            })
        self.assertTrue(controller._save_to(path))
        return query_id

    def test_broken_append_opens_with_rows_and_one_warning_then_saves_clean(self) -> None:
        controller = self.controller("broken.ini")
        path = self.root / "broken.npa"
        self.save_broken_append(controller, path)
        reopened = self.controller("broken-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("Combined", self.warnings[0])
        self.assertIn("Double", self.warnings[0])
        self.assertIn("appended and merged queries do not include calculated columns", self.warnings[0])
        query_id = self.query_id(reopened, "Combined")
        headers, rows = snapshot(reopened, query_id)
        self.assertEqual(headers, ["id", "amount", "region"])
        self.assertEqual(len(rows), 3)
        self.warnings.clear()
        reopened.refresh_all_sources()
        self.assertEqual(snapshot(reopened, query_id), (headers, rows))
        clean_path = self.root / "clean.npa"
        clean = self.reopen(reopened, clean_path, "clean.ini")
        self.assertEqual(self.warnings, [])
        self.assertEqual(snapshot(clean, self.query_id(clean, "Combined")), (headers, rows))
        steps = next(
            item for item in clean._project["data_sources"] if item["id"] == self.query_id(clean, "Combined")
        )["transform_steps"]
        self.assertFalse(any(step.get("column") == "Double" for step in steps))

    def test_repair_removes_step_metadata_at_the_same_index(self) -> None:
        controller = self.controller("meta.ini")
        path = self.root / "meta.npa"
        self.save_broken_append(controller, path, with_metadata=True)
        reopened = self.controller("meta-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(len(self.warnings), 1)
        source = next(item for item in reopened._project["data_sources"] if item["name"] == "Combined")
        self.assertEqual(source.get("transform_steps", []), [
            {"op": "convert_type", "column": "amount", "type": "whole_number"},
        ])
        self.assertNotIn("Typed Double", repr(source))
        self.assertEqual(len(source.get("step_metadata", [])), len(source["transform_steps"]))
        self.assertEqual(snapshot(reopened, source["id"])[0], ["id", "amount", "region"])

    def test_repair_sets_an_active_relationship_on_the_removed_column_inactive(self) -> None:
        controller = self.controller("rel.ini")
        path = self.root / "rel.npa"
        self.save_broken_append(controller, path, with_relationship=True)
        reopened = self.controller("rel-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("relationship", self.warnings[0])
        relationships = reopened._project["model"]["relationships"]
        self.assertEqual([item["id"] for item in relationships], ["rel-double"])
        self.assertIs(relationships[0]["is_active"], False)
        self.assertEqual(len(snapshot(reopened, self.query_id(reopened, "Combined"))[1]), 3)

    def test_repair_chain_append_of_repaired_append(self) -> None:
        controller = self.controller("chain-repair.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [north, south], "First"))
        west = self.import_table(controller, "West.csv", WEST)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [self.query_id(controller, "First"), west], "Second"))
        second = next(item for item in controller._project["data_sources"] if item["name"] == "Second")
        first = next(item for item in controller._project["data_sources"] if item["name"] == "First")
        for item in (first, second):
            item["transform_steps"] = [
                {"op": "convert_type", "column": "Double", "type": "decimal_number"},
            ] + list(item.get("transform_steps", []))
        path = self.root / "chain.npa"
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("chain-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(self.warnings[0].count("calculated column(s) Double"), 2)
        self.warnings.clear()
        headers, rows = snapshot(reopened, self.query_id(reopened, "Second"))
        self.assertEqual(headers, ["id", "amount", "region"])
        self.assertEqual(len(rows), 4)
        reopened.refresh_all_sources()
        self.assertEqual(snapshot(reopened, self.query_id(reopened, "Second")), (headers, rows))
        self.assertEqual(self.warnings, [])

    def test_real_missing_column_is_still_an_error_and_nothing_is_dropped_for_it(self) -> None:
        controller = self.controller("missing.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        query_id = self.query_id(controller, "Combined")
        source = next(item for item in controller._project["data_sources"] if item["id"] == query_id)
        source["transform_steps"] = [
            {"op": "convert_type", "column": "Missing", "type": "decimal_number"},
        ]
        path = self.root / "missing.npa"
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("missing-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("Could not load query Combined", self.warnings[0])
        self.assertIn("Missing", self.warnings[0])
        self.assertNotIn("calculated column", self.warnings[0])
        source_after = next(item for item in reopened._project["data_sources"] if item["id"] == query_id)
        self.assertEqual(len(source_after["transform_steps"]), 1)

    def test_missing_real_column_with_a_calculated_column_of_the_same_name_stays_an_error(self) -> None:
        controller = self.controller("real-amount.ini")
        north = self.import_table(controller, "NorthNoAmount.csv", "id,region\nN1,North\nN2,North\n")
        self.assertTrue(self.add_calc(controller, "amount", "1 > 0"))
        south = self.import_table(controller, "SouthNoAmount.csv", "id,region\nS1,South\n")
        self.assertTrue(self.add_calc(controller, "amount", "1 > 0"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        self.warnings.clear()
        query_id = self.query_id(controller, "Combined")
        source = next(item for item in controller._project["data_sources"] if item["id"] == query_id)
        source["transform_steps"] = [
            {"op": "convert_type", "column": "amount", "type": "whole_number"},
        ] + list(source.get("transform_steps", []))
        path = self.root / "real-amount.npa"
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("real-amount-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("Could not load query Combined", self.warnings[0])
        self.assertNotIn("removed the saved steps", self.warnings[0])
        source_after = next(item for item in reopened._project["data_sources"] if item["id"] == query_id)
        self.assertEqual(source_after["transform_steps"][0], {"op": "convert_type", "column": "amount", "type": "whole_number"})

    def test_calc_on_both_sources_and_own_calc_on_the_query_keep_relationship_active(self) -> None:
        controller = self.controller("case-a.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        query_id = self.query_id(controller, "Combined")
        controller.selectTable(query_id)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 3"))
        controller._project["model"]["relationships"].append(
            double_relationship(query_id, self.table_id(controller, "South.csv"))
        )
        path = self.root / "case-a.npa"
        reopened = self.reopen(controller, path, "case-a-open.ini")
        self.assertEqual(self.warnings, [])
        self.assertFalse(reopened.dirty)
        relationships = reopened._project["model"]["relationships"]
        self.assertIs(relationships[0]["is_active"], True)
        self.assertEqual(snapshot(reopened, query_id)[0], ["id", "amount", "region", "Double"])

    def test_duplicate_step_that_creates_the_name_keeps_relationship_active(self) -> None:
        controller = self.controller("case-b.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        query_id = self.query_id(controller, "Combined")
        source = next(item for item in controller._project["data_sources"] if item["id"] == query_id)
        source["transform_steps"] = [{"op": "duplicate_column", "column": "amount", "new_name": "Double"}]
        # The stored column types are what the app keeps after the duplicate step (no re-save is needed).
        table = next(item for item in controller._project["model"]["tables"] if item["id"] == query_id)
        table["column_types"] = {**table.get("column_types", {}), "Double": "whole_number"}
        controller._project["model"]["relationships"].append(
            double_relationship(query_id, self.table_id(controller, "South.csv"))
        )
        path = self.root / "case-b.npa"
        reopened = self.reopen(controller, path, "case-b-open.ini")
        self.assertEqual(self.warnings, [])
        self.assertFalse(reopened.dirty)
        self.assertIs(reopened._project["model"]["relationships"][0]["is_active"], True)
        self.assertEqual(snapshot(reopened, query_id)[0], ["id", "amount", "region", "Double"])

    def test_merge_keyed_on_a_calculated_column_gives_a_clear_message(self) -> None:
        controller = self.controller("merge-key-broken.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.merge(controller, north, south, "Joined"))
        source = next(item for item in controller._project["data_sources"] if item["name"] == "Joined")
        source["query_definition"]["left_keys"] = ["Double"]
        source["query_definition"]["right_keys"] = ["amount"]
        path = self.root / "merge-key.npa"
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("merge-key-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("'Double' is a calculated column", self.warnings[0])
        self.assertIn("Appended and merged queries do not include calculated columns", self.warnings[0])

    def test_calculated_column_on_the_combined_query_referencing_a_removed_column_has_a_clear_message(self) -> None:
        controller = self.controller("calc-on-q.ini")
        path = self.root / "calc-on-q.npa"
        self.save_broken_append(controller, path)
        project = controller._project
        source = next(item for item in project["data_sources"] if item["name"] == "Combined")
        table = next(item for item in project["model"]["tables"] if item["id"] == source["id"])
        table["calculated_columns"] = [{"name": "Plus", "expression": "[Double] + 1"}]
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("calc-on-q-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        messages = " ".join(self.warnings)
        self.assertIn("'Double' is a calculated column", messages)
        self.assertIn("Appended and merged queries do not include calculated columns", messages)

    def test_measure_and_visual_on_a_removed_column_do_not_crash_open_refresh_or_save(self) -> None:
        controller = self.controller("measure.ini")
        path = self.root / "measure.npa"
        query_id = self.save_broken_append(controller, path)
        project = controller._project
        project["model"]["measures"].append(normalize_measure(
            "Double total", "SUM('Combined'[Double])", home_table_id=query_id,
        ))
        page = controller._active_page()
        self.assertIsNotNone(page)
        page.setdefault("visuals", []).append({
            "id": "v-removed", "title": "Removed column table", "type": "table", "table_id": query_id,
            "fields": {"Values": ["Double"]},
        })
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("measure-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(len(self.warnings), 1)  # the open repair only
        self.warnings.clear()
        reopened.refresh_all_sources()
        self.assertTrue(reopened._save_to(self.root / "measure-saved.npa"))
        final = self.controller("measure-final.ini")
        self.assertTrue(final.open_project_path(self.root / "measure-saved.npa"))
        self.assertEqual(snapshot(final, self.query_id(final, "Combined"))[0], ["id", "amount", "region"])
        visuals = [item for item in final._active_page()["visuals"] if item.get("id") == "v-removed"]
        self.assertEqual([item["fields"] for item in visuals], [{"Values": ["Double"]}])


class RepairAllOrNothingTests(CalcCombineBase):
    """A query that fails to load keeps its saved steps and relationships, so a later open retries."""

    def source(self, controller: StudioController, name: str) -> dict:
        return next(item for item in controller._project["data_sources"] if item["name"] == name)

    def assert_refresh_save_reopen_clean(self, controller: StudioController, name: str, rows: int) -> None:
        self.warnings.clear()
        controller.refresh_all_sources()
        self.assertEqual(self.other_dialogs, [])
        clean = self.reopen(controller, self.root / "clean.npa", "clean.ini")
        self.assertEqual(self.warnings, [])
        headers, found = snapshot(clean, self.query_id(clean, name))
        self.assertEqual(headers, ["id", "amount", "region"])
        self.assertEqual(len(found), rows)

    def test_failing_later_step_keeps_the_saved_query_and_repairs_after_the_fix(self) -> None:
        controller = self.controller("later.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        query_id = self.query_id(controller, "Combined")
        source = self.source(controller, "Combined")
        bad_step = {"op": "filter_rows", "column": "Double", "operator": "greater_than", "value": "1"}
        steps = [
            {"op": "convert_type", "column": "Double", "type": "decimal_number"},
            *source["transform_steps"],
            bad_step,
        ]
        metadata = [{"name": f"Step {index}"} for index in range(len(steps))]
        source["transform_steps"] = list(steps)
        source["step_metadata"] = list(metadata)
        controller._project["model"]["relationships"].append(double_relationship(query_id, south))
        controller.selectTable(south)
        path = self.root / "later.npa"
        self.assertTrue(controller._save_to(path))

        failed = self.controller("later-open.ini")
        self.assertTrue(failed.open_project_path(path))
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("Could not load query Combined", self.warnings[0])
        self.assertIn("'Double' is a calculated column", self.warnings[0])
        self.assertNotIn("removed the saved steps", self.warnings[0])
        self.assertEqual(self.source(failed, "Combined")["transform_steps"], steps)
        self.assertEqual(self.source(failed, "Combined")["step_metadata"], metadata)
        self.assertIs(failed._project["model"]["relationships"][0]["is_active"], True)
        self.assertFalse(failed.dirty)

        # Saving the failed project keeps the shape; the user then takes the bad step out.
        saved = self.reopen(failed, self.root / "later-saved.npa", "later-saved.ini")
        broken = self.source(saved, "Combined")
        self.assertEqual(broken["transform_steps"], steps)
        broken["transform_steps"] = steps[:-1]
        broken["step_metadata"] = metadata[:-1]
        self.warnings.clear()
        fixed = self.reopen(saved, self.root / "later-fixed.npa", "later-fixed.ini")
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("removed the saved steps", self.warnings[0])
        self.assertIn("inactive", self.warnings[0])
        self.assertTrue(fixed.dirty)
        self.assertIs(fixed._project["model"]["relationships"][0]["is_active"], False)
        self.assertEqual(self.source(fixed, "Combined")["step_metadata"], metadata[1:-1])
        self.assert_refresh_save_reopen_clean(fixed, "Combined", 3)

    def test_failing_calculated_column_keeps_the_query_and_the_chain_as_saved(self) -> None:
        controller = self.controller("calc-chain.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [north, south], "First"))
        west = self.import_table(controller, "West.csv", WEST)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [self.query_id(controller, "First"), west], "Second"))
        saved_steps = {}
        for name in ("First", "Second"):
            source = self.source(controller, name)
            source["transform_steps"] = [
                {"op": "convert_type", "column": "Double", "type": "decimal_number"},
                *source["transform_steps"],
            ]
            saved_steps[name] = list(source["transform_steps"])
        first_id = self.query_id(controller, "First")
        table = next(item for item in controller._project["model"]["tables"] if item["id"] == first_id)
        table["calculated_columns"] = [{"name": "Plus", "expression": "[Double] + 1"}]
        controller._project["model"]["relationships"].append(double_relationship(first_id, south))
        controller.selectTable(south)
        path = self.root / "calc-chain.npa"
        self.assertTrue(controller._save_to(path))

        failed = self.controller("calc-chain-open.ini")
        self.assertTrue(failed.open_project_path(path))
        messages = " ".join(self.warnings)
        self.assertIn("Could not load query First", messages)
        self.assertIn("'Double' is a calculated column", messages)
        self.assertIn("Could not load query Second", messages)
        self.assertNotIn("removed the saved steps", messages)
        for name in ("First", "Second"):
            self.assertEqual(self.source(failed, name)["transform_steps"], saved_steps[name])
            self.assertNotIn(self.query_id(failed, name), failed._loaded_candidates)
        self.assertIs(failed._project["model"]["relationships"][0]["is_active"], True)
        self.assertFalse(failed.dirty)

        saved = self.reopen(failed, self.root / "calc-chain-saved.npa", "calc-chain-saved.ini")
        table = next(item for item in saved._project["model"]["tables"] if item["id"] == first_id)
        table["calculated_columns"] = []
        self.warnings.clear()
        fixed = self.reopen(saved, self.root / "calc-chain-fixed.npa", "calc-chain-fixed.ini")
        self.assertEqual(" ".join(self.warnings).count("removed the saved steps"), 2)
        self.assertIs(fixed._project["model"]["relationships"][0]["is_active"], False)
        self.assert_refresh_save_reopen_clean(fixed, "Second", 4)


class RepairWithoutSavedStepTests(CalcCombineBase):
    """Combines that saved no type step for the calculated column still lose its relationship."""

    def assert_deactivated(self, controller: StudioController, names: list[str]) -> None:
        path = self.root / "no-step.npa"
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("no-step-open.ini")
        self.assertTrue(reopened.open_project_path(path))
        messages = " ".join(self.warnings)
        self.assertNotIn("removed the saved steps", messages)
        for name in names:
            self.assertIn(f"{name}: appended and merged queries do not include calculated columns.", messages)
        self.assertEqual(
            [item["is_active"] for item in reopened._project["model"]["relationships"]],
            [False] * len(names),
        )
        self.assertTrue(reopened.dirty)
        self.warnings.clear()
        reopened.refresh_all_sources()
        self.assertEqual(self.other_dialogs, [])
        clean = self.reopen(reopened, self.root / "no-step-clean.npa", "no-step-clean.ini")
        self.assertEqual(self.warnings, [])
        self.assertFalse(clean.dirty)

    def relate(self, controller: StudioController, name: str, south: str) -> None:
        relationship = double_relationship(self.query_id(controller, name), south)
        relationship.update(id=f"rel-{name}", **{"from": f"{name}[Double]"})
        controller._project["model"]["relationships"].append(relationship)

    def test_append_of_decimal_and_boolean_calculated_columns_and_its_chain(self) -> None:
        controller = self.controller("mixed.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] > 2"))
        self.assertTrue(self.append(controller, [north, south], "Combined"))
        west = self.import_table(controller, "West.csv", WEST)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        self.assertTrue(self.append(controller, [self.query_id(controller, "Combined"), west], "Second"))
        self.relate(controller, "Combined", south)
        self.relate(controller, "Second", west)
        self.assert_deactivated(controller, ["Combined", "Second"])

    def test_merge_without_a_saved_step_for_the_calculated_column(self) -> None:
        controller = self.controller("merge-no-step.ini")
        north = self.import_table(controller, "North.csv", NORTH)
        self.assertTrue(self.add_calc(controller, "Double", "[amount] * 2"))
        south = self.import_table(controller, "South.csv", SOUTH)
        self.assertTrue(self.merge(controller, north, south, "Joined", join_kind="left_outer"))
        self.relate(controller, "Joined", south)
        self.assert_deactivated(controller, ["Joined"])

    def test_append_name_is_certain_only_when_every_input_calculates_it(self) -> None:
        source = {"query_definition": {"operation": "append", "source_ids": ["a", "b"]}}

        def project(*calculating: str) -> dict:
            return {"model": {"tables": [
                {"id": item, "source_id": item,
                 "calculated_columns": [{"name": "Double"}] if item in calculating else []}
                for item in ("a", "b")
            ]}}

        names = StudioController._calculated_phantom_names
        self.assertEqual(names(source, project("a"), {}, {}), ("Double",))
        self.assertEqual(names(source, project("a"), {}, {}, every_input=True), ())
        self.assertEqual(names(source, project("a", "b"), {}, {}, every_input=True), ("Double",))
        self.assertEqual(names(source, project("a"), {}, {"b": ("Double",)}, every_input=True), ("Double",))


class HelperTests(unittest.TestCase):
    def test_helper_returns_same_object_without_marks_and_strips_marked_columns(self) -> None:
        plain = ImportCandidate("csv", ["id", "Double"], [{"id": "1", "Double": "x"}], {}, [])
        self.assertIs(without_calculated_columns(plain), plain)
        marked = ImportCandidate(
            "csv", ["id", "amount", "Double"], [{"id": "1", "amount": "2", "Double": "4"}],
            {}, [], calculated_headers=("Double",),
        )
        stripped = without_calculated_columns(marked)
        self.assertEqual(stripped.headers, ["id", "amount"])
        self.assertEqual(stripped.rows, [{"id": "1", "amount": "2"}])
        self.assertEqual(stripped.calculated_headers, ())
        self.assertEqual(marked.headers, ["id", "amount", "Double"])


if __name__ == "__main__":
    unittest.main()
