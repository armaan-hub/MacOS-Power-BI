"""S2b-1: session plumbing for a changed script query (no UI, no windows, no Power BI).

Tests set session state directly on the real controller and TransformDataDialog. Nothing here is large.
Every file lives in a temporary folder.
"""

from __future__ import annotations

import copy
import tempfile
from decimal import Decimal
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.m_query_source import evaluate_m_query
from analytics_studio.query_engine import append_candidates
from analytics_studio.transformations import apply_transformations, source_column_types, validate_steps

RANDOM_SCRIPT = 'let S = #table(type table [A = number], {{Number.Random()}}) in S'
TEXT_SCRIPT = 'let S = #table(type table [A = text], {{"x"}}) in S'


def numbers_script(values: str) -> str:
    rows = ", ".join("{" + value.strip() + "}" for value in values.split(","))
    return f"let S = #table(type table [A = number], {{{rows}}}) in S"


class S2b1SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.warned: list[str] = []
        for target in ("analytics_studio.controller.QMessageBox", "analytics_studio.local_table_dialogs.QMessageBox"):
            patcher = patch(target)  # a modal message box must never block a test run
            box = patcher.start()
            box.warning.side_effect = lambda *args: self.warned.append(str(args[-1]))
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def source_id(self, controller: StudioController, name: str) -> str:
        return next(
            str(item["id"]) for item in controller._project["data_sources"]
            if str(item.get("query_name", item.get("name", ""))) == name
        )

    def record(self, controller: StudioController, source_id: str) -> dict:
        return next(item for item in controller._project["data_sources"] if str(item["id"]) == source_id)

    def rows(self, controller: StudioController, source_id: str) -> list:
        return [dict(row) for row in controller._loaded_candidates[source_id].rows]

    def stage_script(self, controller: StudioController, dialog: TransformDataDialog,
                     query_id: str, script: str, files: list[dict] | None = None) -> None:
        """Set the dialog's staged script exactly as the editor will (S2b-2), then flag it."""
        state = dialog._query_states[query_id]
        file_list = [dict(item) for item in (files or [])]
        candidate = evaluate_m_query(
            script, query_id, str(state["name"]),
            files=controller._m_query_file_bytes({"m_script": script, "files": file_list}),
        )
        candidate.set_source_identity(query_id)  # as the controller attaches it to a real evaluation
        state["m_script"] = script
        record = state["source_record"]
        record["m_script"] = script
        if file_list:
            record["files"] = file_list
        else:
            record.pop("files", None)
        state["source_candidate"] = candidate
        state["source_column_types"] = source_column_types(candidate)
        state["preview_candidate"] = apply_transformations(
            candidate, validate_steps(state["steps"]),
            initial_types=dict(state["source_column_types"]),
        )
        state["is_script_changed"] = True
        if dialog._active_query_id == query_id:
            # The dialog keeps the active query's live preview in these fields and copies them on save.
            dialog._source_candidate = candidate
            dialog._preview_candidate = state["preview_candidate"]

    def refresh_dependents(self, controller: StudioController, dialog: TransformDataDialog, changed_id: str) -> None:
        """Re-read the staged queries that read the changed one, as the editor does after a Done (S2b-2)."""
        for query_id in list(dialog._query_order):
            state = dialog._query_states[query_id]
            parents = [str(item) for item in state.get("query_definition", {}).get("source_ids", [])]
            if query_id == changed_id or changed_id not in parents:
                continue
            candidate, types, _dependents = controller._refresh_transform_query_preview(
                query_id, session_queries=dialog._query_states,
            )
            state["source_candidate"] = candidate
            state["source_column_types"] = dict(types)
            state["preview_candidate"] = apply_transformations(
                candidate, validate_steps(state["steps"]), initial_types=dict(types),
            )
            if dialog._active_query_id == query_id:
                dialog._source_candidate = candidate
                dialog._preview_candidate = state["preview_candidate"]

    def run_session(self, controller: StudioController, action, *, expect_apply: bool = True) -> bool:
        with patch.object(TransformDataDialog, "exec", new=action):
            ok = controller.transform_data_dialog()
        if expect_apply and not ok:
            self.fail(f"apply refused: {controller.statusMessage} | dialog warnings: {self.warned}")
        return ok

    def save_and_reopen(self, controller: StudioController, name: str) -> StudioController:
        path = self.root / name
        self.assertTrue(controller._save_to(path), controller.statusMessage)
        reopened = self.controller("reopened-" + name + ".ini")
        self.assertTrue(reopened.open_project_path(path), reopened.statusMessage)
        return reopened

    def two_queries(self, controller: StudioController, base_values: str = "1, 2") -> tuple[str, str]:
        self.assertTrue(controller.create_query_from_script("Base", numbers_script(base_values)), controller.statusMessage)
        self.assertTrue(controller.create_query_from_script("Other", TEXT_SCRIPT), controller.statusMessage)
        return self.source_id(controller, "Base"), self.source_id(controller, "Other")

    # 1. The Number.Random bug: renaming another query must not re-run the random script.
    def test_renaming_another_query_keeps_a_random_script_query(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Rand", RANDOM_SCRIPT), controller.statusMessage)
        self.assertTrue(controller.create_query_from_script("Other", TEXT_SCRIPT), controller.statusMessage)
        rand_id = self.source_id(controller, "Rand")
        other_id = self.source_id(controller, "Other")
        before = self.rows(controller, rand_id)

        def rename_other(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(other_id))
            dialog.query_name_edit.setText("Renamed")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, rename_other), controller.statusMessage)
        self.assertEqual(self.rows(controller, rand_id), before)
        self.assertEqual(self.record(controller, other_id).get("query_name"), "Renamed")

    # 2. A flagged script change: rows, types, a reference query and the saved project show the new values.
    def test_changed_script_shows_new_rows_types_and_reference_after_apply_save_and_reopen(self) -> None:
        controller = self.controller()
        base_id, _other_id = self.two_queries(controller)
        self.assertTrue(controller._create_saved_query(
            "Ref", [base_id], controller._loaded_candidates[base_id],
            {"operation": "reference", "source_ids": [base_id]},
            {"A": "decimal_number"},
        ), controller.statusMessage)
        ref_id = self.source_id(controller, "Ref")
        text_script = 'let S = #table(type table [A = number], {{5.5}, {6.5}, {7}}) in S'
        new_rows = [{"A": Decimal("5.5")}, {"A": Decimal("6.5")}, {"A": Decimal("7")}]

        def edit_base(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(base_id))
            self.stage_script(controller, dialog, base_id, text_script)
            self.refresh_dependents(controller, dialog, base_id)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, edit_base), getattr(self, "reason", ""))
        self.assertEqual(self.rows(controller, base_id), new_rows)
        self.assertEqual(self.rows(controller, ref_id), new_rows)
        self.assertEqual(self.record(controller, base_id)["m_script"], text_script)
        table = next(t for t in controller._project["model"]["tables"] if t.get("source_id") == base_id)
        self.assertEqual(table["column_types"]["A"], "decimal_number")

        project_path = self.root / "one.aproj"
        self.assertTrue(controller._save_to(project_path), controller.statusMessage)
        reopened = self.controller("reopened.ini")
        self.assertTrue(reopened.open_project_path(project_path), reopened.statusMessage)
        self.assertEqual(self.rows(reopened, base_id), new_rows)
        self.assertEqual(self.rows(reopened, ref_id), new_rows)
        reopened.refresh_all_sources()
        self.assertEqual(self.rows(reopened, base_id), new_rows)
        self.assertEqual(self.rows(reopened, ref_id), new_rows)

    # 3. Identical output with new text, and a files-only change, are both stored.
    def test_identical_output_and_files_only_changes_are_stored(self) -> None:
        controller = self.controller()
        base_id, _other_id = self.two_queries(controller)
        controller = self.save_and_reopen(controller, "identical.aproj")
        before_rows = self.rows(controller, base_id)
        refactored = "let\n    S = #table(type table [A = number], {{1}, {2}})\nin\n    S"
        self.assertNotEqual(refactored, numbers_script("1, 2"))

        def refactor(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(base_id))
            self.stage_script(controller, dialog, base_id, refactored)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, refactor), controller.statusMessage)
        self.assertEqual(self.record(controller, base_id)["m_script"], refactored)
        self.assertEqual(self.rows(controller, base_id), before_rows)

        csv = self.root / "same.csv"
        csv.write_text("A\n1\n", encoding="utf-8")
        csv_script = 'let S = Csv.Document(File.Contents("%s"), [Delimiter=",", Columns=1, Encoding=65001]) in S' % csv
        self.assertTrue(controller.create_query_from_script(
            "Files", csv_script, files={str(csv): str(csv)}), controller.statusMessage)
        files_id = self.source_id(controller, "Files")
        copy_csv = self.root / "same-copy.csv"
        copy_csv.write_text("A\n1\n", encoding="utf-8")
        new_files = [{"script_path": str(csv), "path": str(copy_csv)}]
        seen: dict[str, bool] = {}

        def files_only(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(files_id))
            self.stage_script(controller, dialog, files_id, csv_script, files=new_files)
            seen["pending"] = dialog.has_pending_changes()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, files_only), controller.statusMessage)
        self.assertTrue(seen["pending"])
        self.assertEqual(self.record(controller, files_id)["files"][0]["path"], str(copy_csv))

    def test_files_only_change_makes_closing_without_apply_ask(self) -> None:
        controller = self.controller()
        base_id, _other_id = self.two_queries(controller)
        csv = self.root / "data.csv"
        csv.write_text("A\n1\n", encoding="utf-8")
        script = 'let S = Csv.Document(File.Contents("%s"), [Delimiter=",", Columns=1, Encoding=65001]) in S' % csv
        self.assertTrue(controller.create_query_from_script("Files", script, files={str(csv): str(csv)}))
        files_id = self.source_id(controller, "Files")
        seen: dict[str, bool] = {}

        def files_only(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(files_id))
            state = dialog._query_states[files_id]
            state["source_record"]["files"] = [{"script_path": str(csv), "path": str(csv)}]
            state["is_script_changed"] = True
            seen["pending"] = dialog.has_pending_changes()
            return QDialog.DialogCode.Rejected

        self.assertFalse(self.run_session(controller, files_only, expect_apply=False))
        self.assertTrue(seen["pending"])

    # 4. Discard keeps the old script, files and rows.
    def test_discard_keeps_old_script_files_and_rows(self) -> None:
        controller = self.controller()
        base_id, _other_id = self.two_queries(controller)
        before_record = copy.deepcopy(self.record(controller, base_id))
        before_rows = self.rows(controller, base_id)

        def edit_then_discard(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(base_id))
            self.stage_script(controller, dialog, base_id, numbers_script("9"))
            return QDialog.DialogCode.Rejected

        self.assertFalse(self.run_session(controller, edit_then_discard, expect_apply=False))
        self.assertEqual(self.record(controller, base_id), before_record)
        self.assertEqual(self.rows(controller, base_id), before_rows)

    # 5. Duplicates take their script and files from their own state, both orders.
    def test_edit_then_duplicate_copies_the_edited_script(self) -> None:
        controller = self.controller()
        base_id, _other_id = self.two_queries(controller)
        original_script = self.record(controller, base_id)["m_script"]
        seen: dict[str, str] = {}

        def edit_and_duplicate(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(base_id))
            self.stage_script(controller, dialog, base_id, numbers_script("5, 6"))
            dialog._duplicate_selected_query()
            copy_id = next(qid for qid in dialog._query_order if dialog._query_states[qid].get("is_duplicate"))
            seen["copy"] = copy_id
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, edit_and_duplicate), controller.statusMessage)
        copy_record = self.record(controller, seen["copy"])
        self.assertEqual(copy_record["m_script"], numbers_script("5, 6"))
        self.assertEqual(self.rows(controller, seen["copy"]), [{"A": 5}, {"A": 6}])
        self.assertEqual(self.record(controller, base_id)["m_script"], numbers_script("5, 6"))
        self.assertNotEqual(original_script, numbers_script("5, 6"))

    def test_duplicate_then_edit_the_copy_leaves_the_original_alone(self) -> None:
        controller = self.controller()
        base_id, _other_id = self.two_queries(controller)
        before_record = copy.deepcopy(self.record(controller, base_id))
        before_rows = self.rows(controller, base_id)
        seen: dict[str, str] = {}

        def duplicate_then_edit(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(base_id))
            dialog._duplicate_selected_query()
            copy_id = next(qid for qid in dialog._query_order if dialog._query_states[qid].get("is_duplicate"))
            seen["copy"] = copy_id
            self.stage_script(controller, dialog, copy_id, numbers_script("8, 9"))
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, duplicate_then_edit), controller.statusMessage)
        self.assertEqual(self.record(controller, base_id), before_record)
        self.assertEqual(self.rows(controller, base_id), before_rows)
        self.assertEqual(self.record(controller, seen["copy"])["m_script"], numbers_script("8, 9"))
        self.assertEqual(self.rows(controller, seen["copy"]), [{"A": 8}, {"A": 9}])

    # 6. A flagged query that is also renamed.
    def test_flagged_query_that_is_also_renamed(self) -> None:
        controller = self.controller()
        base_id, _other_id = self.two_queries(controller)

        def edit_and_rename(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(base_id))
            self.stage_script(controller, dialog, base_id, numbers_script("3"))
            dialog.query_name_edit.setText("Renamed Base")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, edit_and_rename), controller.statusMessage)
        self.assertEqual(self.record(controller, base_id).get("query_name"), "Renamed Base")
        self.assertEqual(self.record(controller, base_id)["m_script"], numbers_script("3"))
        self.assertEqual(self.rows(controller, base_id), [{"A": 3}])

    # 7. Refresh preview and switching queries after a script change keep the new rows.
    def test_refresh_preview_and_switching_queries_keep_the_new_rows(self) -> None:
        controller = self.controller()
        base_id, other_id = self.two_queries(controller)
        seen: dict[str, object] = {}

        def edit_switch_and_refresh(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(base_id))
            self.stage_script(controller, dialog, base_id, numbers_script("4, 4"))
            dialog.query_list.setCurrentRow(dialog._query_order.index(other_id))
            dialog.query_list.setCurrentRow(dialog._query_order.index(base_id))
            seen["switched"] = dialog._query_states[base_id]["source_candidate"].rows
            candidate, _types, _dependents = controller._refresh_transform_query_preview(
                base_id, session_queries={base_id: dialog._query_states[base_id]},
            )
            seen["refreshed"] = candidate.rows
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, edit_switch_and_refresh), controller.statusMessage)
        self.assertEqual(seen["switched"], [{"A": 4}, {"A": 4}])
        self.assertEqual(seen["refreshed"], [{"A": 4}, {"A": 4}])
        self.assertEqual(self.rows(controller, base_id), [{"A": 4}, {"A": 4}])

    # 8. A commit that fails for another reason changes nothing.
    def test_commit_that_fails_for_another_reason_changes_nothing(self) -> None:
        controller = self.controller()
        base_id, other_id = self.two_queries(controller)
        csv = self.root / "keep.csv"
        csv.write_bytes(b"A\n1\n")
        before_raw = {key: value for key, value in controller._raw_candidates.items()}
        captured: dict[str, object] = {}

        def stage_then_hold_back(dialog: TransformDataDialog) -> QDialog.DialogCode:
            # Accept in the dialog, then keep the controller from committing, so the test commits by hand.
            dialog.query_list.setCurrentRow(dialog._query_order.index(base_id))
            self.stage_script(controller, dialog, base_id, numbers_script("6, 7"))
            dialog._accept_candidate()
            captured["accepted"] = copy.deepcopy(dialog.accepted_queries)
            return QDialog.DialogCode.Rejected

        self.assertFalse(self.run_session(controller, stage_then_hold_back, expect_apply=False))
        before_record = copy.deepcopy(controller._project)
        before_rows = self.rows(controller, base_id)
        accepted = captured["accepted"]
        accepted[other_id]["steps"] = [{"op": "no_such_step"}]
        self.assertFalse(controller._commit_transform_session(accepted))
        self.assertEqual(controller._project, before_record)
        self.assertEqual(self.rows(controller, base_id), before_rows)
        self.assertEqual(controller._raw_candidates.keys(), before_raw.keys())
        self.assertTrue(all(controller._raw_candidates[key] is before_raw[key] for key in before_raw))
        self.assertEqual(csv.read_bytes(), b"A\n1\n")

    # 9. Calculated columns on a script query keep the rows of its last Refresh or open.
    def accept_only(self, controller: StudioController, query_id: str):
        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted
        return action

    def add_and_remove_calculated_column(self, controller: StudioController, source_id: str,
                                         expression: str, values) -> None:
        """Add, Close & Apply, remove, with the rows checked after every step."""
        before = values(controller, source_id)
        self.assertEqual(controller.save_calculated_column("Twice", expression), "")
        self.assertEqual(values(controller, source_id), before, "after adding the column")
        self.assertTrue(self.run_session(controller, self.accept_only(controller, source_id)))
        self.assertEqual(values(controller, source_id), before, "after Close & Apply")
        plan = controller._plan_calculated_column_change(source_id, "delete", "Twice", None)
        self.assertIsNotNone(plan)
        controller._apply_calculated_column_plan(source_id, plan)
        self.assertEqual(values(controller, source_id), before, "after removing the column")
        self.assertTrue(self.run_session(controller, self.accept_only(controller, source_id)))
        self.assertEqual(values(controller, source_id), before, "after the last Close & Apply")

    def test_calculated_column_on_a_csv_script_query_keeps_the_last_refresh_rows(self) -> None:
        controller = self.controller()
        csv = self.root / "data.csv"
        csv.write_text("A\n1\n2\n", encoding="utf-8")
        script = 'let S = Csv.Document(File.Contents("%s"), [Delimiter=",", Columns=1, Encoding=65001]) in S' % csv
        self.assertTrue(controller.create_query_from_script("Csv", script, files={str(csv): str(csv)}),
                        controller.statusMessage)
        source_id = self.source_id(controller, "Csv")
        controller._active_source_id = source_id
        column_values = lambda c, sid: [row["Column1"] for row in self.rows(c, sid)]
        before = column_values(controller, source_id)
        csv.write_text("A\n7\n8\n9\n", encoding="utf-8")
        self.add_and_remove_calculated_column(controller, source_id, "1 + 1", column_values)
        controller.refresh_all_sources()
        # This script does not promote headers, so the header line is a data row after Refresh.
        self.assertEqual([row["Column1"] for row in self.rows(controller, source_id)], ["A", "7", "8", "9"])

    def test_calculated_column_on_a_random_script_query_keeps_its_rows(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Rand", RANDOM_SCRIPT), controller.statusMessage)
        source_id = self.source_id(controller, "Rand")
        controller._active_source_id = source_id
        self.add_and_remove_calculated_column(
            controller, source_id, "[A] * 2", lambda c, sid: [row["A"] for row in self.rows(c, sid)],
        )

    def test_changing_a_column_type_on_a_random_script_query_keeps_its_rows(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Rand", RANDOM_SCRIPT), controller.statusMessage)
        source_id = self.source_id(controller, "Rand")
        controller._active_source_id = source_id
        before = [row["A"] for row in self.rows(controller, source_id)]
        self.assertTrue(controller.setColumnType("A", "text"), controller.statusMessage)
        self.assertEqual([row["A"] for row in self.rows(controller, source_id)], [str(value) for value in before])

    # 10. New script on A, Refresh preview, Apply: reference, append and measures follow, also after reopen.
    def test_new_script_reaches_reference_append_and_measures_after_refresh_apply_save_and_reopen(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Alpha", numbers_script("1, 2")), controller.statusMessage)
        alpha_id = self.source_id(controller, "Alpha")
        self.assertTrue(controller._create_saved_query(
            "AlphaRef", [alpha_id], controller._loaded_candidates[alpha_id],
            {"operation": "reference", "source_ids": [alpha_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        self.assertTrue(controller.create_query_from_script("Beta", numbers_script("10")), controller.statusMessage)
        beta_id = self.source_id(controller, "Beta")
        combined = append_candidates([controller._loaded_candidates[alpha_id], controller._loaded_candidates[beta_id]])
        self.assertTrue(controller._create_saved_query(
            "Both", [alpha_id, beta_id], combined,
            {"operation": "append", "source_ids": [alpha_id, beta_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        both_id = self.source_id(controller, "Both")
        self.assertTrue(controller.create_measure("AlphaSum", "SUM(Alpha[A])"), controller.statusMessage)
        self.assertTrue(controller.create_measure("BothSum", "SUM(Both[A])"), controller.statusMessage)

        def edit_alpha(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(alpha_id))
            self.stage_script(controller, dialog, alpha_id, numbers_script("5, 6, 7"))
            self.refresh_dependents(controller, dialog, alpha_id)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, edit_alpha))

        def check(c: StudioController) -> None:
            ids = {"alpha": self.source_id(c, "Alpha"), "ref": self.source_id(c, "AlphaRef"),
                   "both": self.source_id(c, "Both")}
            self.assertEqual(self.rows(c, ids["alpha"]), [{"A": 5}, {"A": 6}, {"A": 7}])
            self.assertEqual(self.rows(c, ids["ref"]), [{"A": 5}, {"A": 6}, {"A": 7}])
            self.assertEqual(self.rows(c, ids["both"]), [{"A": 5}, {"A": 6}, {"A": 7}, {"A": 10}])
            self.assertEqual(c._preview_measure_expression("Probe", "[AlphaSum]"), "18")
            self.assertEqual(c._preview_measure_expression("Probe", "[BothSum]"), "28")

        check(controller)
        reopened = self.save_and_reopen(controller, "alpha.aproj")
        check(reopened)
        reopened.refresh_all_sources()
        check(reopened)


if __name__ == "__main__":
    unittest.main()
