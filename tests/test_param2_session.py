"""PARAM2: parameter and parent-step orders keep the Power Query session (no UI, no Power BI, no disk re-read).

Each sequence runs through the real Manage parameters path and Close & Apply of TransformDataDialog, then compares the
committed rows with the rows after save and reopen. Tiny in-memory tables only; a CSV root is written to a temp folder.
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
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import ManageQueryParametersDialog, TransformDataDialog
from analytics_studio.query_engine import append_candidates
from analytics_studio.transformations import apply_transformations, validate_steps

MIN_PARAMETER = {"name": "Min", "type": "whole_number", "current_value": "3"}
FILTER_BY_MIN = {"op": "filter_rows", "column": "A", "operator": "greater_than", "parameter": "Min"}
LESS_THAN_5 = {"op": "filter_rows", "column": "A", "operator": "less_than", "value": "5"}
OTHER_FILTER = {"op": "filter_rows", "column": "B", "operator": "greater_than", "value": "5"}


def numbers_script(values: str) -> str:
    rows = ", ".join("{" + value.strip() + "}" for value in values.split(","))
    return f"let S = #table(type table [A = number], {{{rows}}}) in S"


def two_column_script() -> str:
    return "let S = #table(type table [A = number, B = number], {{1, 1}, {2, 8}, {3, 9}, {4, 2}}) in S"


class Param2SessionTests(unittest.TestCase):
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
        timer_patcher = patch("analytics_studio.controller.QTimer")
        timer_patcher.start()
        self.addCleanup(timer_patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    # ---- fixture helpers (same style as tests/test_param_session.py) ----

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def source_id(self, controller: StudioController, name: str) -> str:
        return next(
            str(item["id"]) for item in controller._project["data_sources"]
            if str(item.get("query_name", item.get("name", ""))) == name
        )

    def rows(self, controller: StudioController, source_id: str) -> list:
        return [dict(row) for row in controller._loaded_candidates[source_id].rows]

    def values(self, rows: list) -> list[int]:
        return [int(Decimal(str(row["A"]))) for row in rows]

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

    def stage_parameters(self, dialog: TransformDataDialog, parameters: list[dict]) -> None:
        def manager_apply(manager: ManageQueryParametersDialog):
            manager._parameters = copy.deepcopy(parameters)
            manager._accept_parameters()
            return QDialog.DialogCode.Accepted

        with patch.object(ManageQueryParametersDialog, "exec", new=manager_apply):
            dialog._manage_query_parameters()

    def set_steps(self, dialog: TransformDataDialog, query_id: str, steps: list[dict]) -> None:
        dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
        dialog._steps = copy.deepcopy(steps)
        dialog._step_metadata = [{} for _ in steps]
        dialog._preview_candidate = apply_transformations(
            dialog._source_candidate, dialog._steps, parameters=dialog._parameter_values(),
        )
        dialog._render_steps()
        dialog._refresh_preview()
        dialog._save_active_query_state()

    def set_min(self, value: str):
        """Action: stage Min = value in the Manage parameters path, then stop (caller decides what else to do)."""
        def stage(dialog: TransformDataDialog) -> None:
            self.stage_parameters(dialog, [{**MIN_PARAMETER, "current_value": value}])
        return stage

    def then(self, *steps):
        """Build a session action from ordered steps; each step is a callable taking the dialog."""
        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            for step in steps:
                step(dialog)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted
        return action

    def parent_step(self, query_id: str, steps: list[dict]):
        return lambda dialog: self.set_steps(dialog, query_id, steps)

    def refresh_dependents(self, controller: StudioController, dialog: TransformDataDialog, changed_id: str) -> None:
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
                candidate, validate_steps(state["steps"]), parameters=dialog._parameter_values(),
                initial_types=dict(types),
            )
            if dialog._active_query_id == query_id:
                dialog._source_candidate = candidate
                dialog._preview_candidate = state["preview_candidate"]

    def assert_committed_and_reopened(self, controller: StudioController, ids: dict[str, str],
                                      expected: dict[str, list[int]], name: str) -> None:
        for label, want in expected.items():
            self.assertEqual(self.values(self.rows(controller, ids[label])), want, f"committed {label}")
        reopened = self.save_and_reopen(controller, name)
        for label, want in expected.items():
            self.assertEqual(self.values(self.rows(reopened, ids[label])), want, f"reopened {label}")

    def make_chain(self, controller: StudioController) -> dict[str, str]:
        """P = numbers 1..6 filtered by Min (3) = [4, 5, 6]. R = reference of P, no steps. Min is a project parameter."""
        self.assertTrue(controller.create_query_from_script("P", numbers_script("1, 2, 3, 4, 5, 6")), controller.statusMessage)
        p_id = self.source_id(controller, "P")

        def setup(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [MIN_PARAMETER])
            self.set_steps(dialog, p_id, [FILTER_BY_MIN])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, setup), controller.statusMessage)
        self.assertTrue(controller._create_saved_query(
            "R", [p_id], controller._loaded_candidates[p_id],
            {"operation": "reference", "source_ids": [p_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        return {"P": p_id, "R": self.source_id(controller, "R")}

    def make_reader_chain(self, controller: StudioController) -> dict[str, str]:
        """Only the reference reads Min: P = numbers 1..6 with no steps; R = reference of P with FILTER_BY_MIN = [4, 5, 6]."""
        self.assertTrue(controller.create_query_from_script("P", numbers_script("1, 2, 3, 4, 5, 6")), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        self.assertTrue(controller._create_saved_query(
            "R", [p_id], controller._loaded_candidates[p_id],
            {"operation": "reference", "source_ids": [p_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        r_id = self.source_id(controller, "R")

        def setup(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [MIN_PARAMETER])
            self.set_steps(dialog, r_id, [FILTER_BY_MIN])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, setup), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, r_id)), [4, 5, 6])
        return {"P": p_id, "R": r_id}

    # ---- case 1: parameter and parent step, both orders, change and change back ----

    def test_parent_step_after_change_and_change_back_commits_dependents(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        action = self.then(self.set_min("2"), self.set_min("3"), self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [4], "R": [4]}, "change-back-step.aproj")

    def test_parent_step_before_change_and_change_back_commits_dependents(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        action = self.then(self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]), self.set_min("2"), self.set_min("3"))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [4], "R": [4]}, "step-change-back.aproj")

    def test_parent_step_after_change_commits_dependents(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        action = self.then(self.set_min("2"), self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [3, 4], "R": [3, 4]}, "change-step.aproj")

    def test_parent_step_before_change_commits_dependents(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        action = self.then(self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]), self.set_min("2"))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [3, 4], "R": [3, 4]}, "step-change.aproj")

    # ---- case 2: only the dependent reads the parameter ----

    def test_only_reference_reads_parameter_then_parent_step_commits(self) -> None:
        controller = self.controller()
        ids = self.make_reader_chain(controller)
        action = self.then(self.set_min("2"), self.parent_step(ids["P"], [LESS_THAN_5]))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [1, 2, 3, 4], "R": [3, 4]}, "reader-change-step.aproj")

    def test_parent_step_then_only_reference_parameter_change_commits(self) -> None:
        controller = self.controller()
        ids = self.make_reader_chain(controller)
        action = self.then(self.parent_step(ids["P"], [LESS_THAN_5]), self.set_min("2"))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [1, 2, 3, 4], "R": [3, 4]}, "reader-step-change.aproj")

    def test_only_reference_reads_parameter_change_back_then_parent_step_commits(self) -> None:
        controller = self.controller()
        ids = self.make_reader_chain(controller)
        action = self.then(self.set_min("2"), self.set_min("3"), self.parent_step(ids["P"], [LESS_THAN_5]))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [1, 2, 3, 4], "R": [4]}, "reader-back-step.aproj")

    def test_parent_step_then_only_reference_change_back_commits(self) -> None:
        controller = self.controller()
        ids = self.make_reader_chain(controller)
        action = self.then(self.parent_step(ids["P"], [LESS_THAN_5]), self.set_min("2"), self.set_min("3"))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [1, 2, 3, 4], "R": [4]}, "reader-step-back.aproj")

    # ---- case 4: parameter change, then a step on the reference itself ----

    def test_parameter_change_then_step_on_the_reference_commits(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        action = self.then(self.set_min("2"), self.parent_step(ids["R"], [LESS_THAN_5]))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [3, 4, 5, 6], "R": [3, 4]}, "ref-step.aproj")

    def test_step_on_the_reference_then_parameter_change_commits(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        action = self.then(self.parent_step(ids["R"], [LESS_THAN_5]), self.set_min("2"))
        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [3, 4, 5, 6], "R": [3, 4]}, "ref-step-first.aproj")

    # ---- reference of a reference, and append over an affected reference ----

    def test_reference_of_reference_both_orders_commit(self) -> None:
        for order in ("change-first", "step-first"):
            controller = self.controller(f"r2-{order}.ini")
            ids = self.make_chain(controller)
            self.assertTrue(controller._create_saved_query(
                "R2", [ids["R"]], controller._loaded_candidates[ids["R"]],
                {"operation": "reference", "source_ids": [ids["R"]]}, {"A": "decimal_number"},
            ), controller.statusMessage)
            ids["R2"] = self.source_id(controller, "R2")
            step = self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5])
            change = self.set_min("2")
            action = self.then(change, step) if order == "change-first" else self.then(step, change)
            self.assertTrue(self.run_session(controller, action), f"{order}: {controller.statusMessage}")
            self.assert_committed_and_reopened(
                controller, ids, {"P": [3, 4], "R": [3, 4], "R2": [3, 4]}, f"r2-{order}.aproj",
            )

    def test_append_over_affected_reference_both_orders_commit(self) -> None:
        for order in ("change-first", "step-first"):
            controller = self.controller(f"app-{order}.ini")
            ids = self.make_chain(controller)
            self.assertTrue(controller.create_query_from_script("Other", numbers_script("20")), controller.statusMessage)
            ids["Other"] = self.source_id(controller, "Other")
            combined = append_candidates([controller._loaded_candidates[ids["R"]], controller._loaded_candidates[ids["Other"]]])
            self.assertTrue(controller._create_saved_query(
                "Ap", [ids["R"], ids["Other"]], combined,
                {"operation": "append", "source_ids": [ids["R"], ids["Other"]]}, {"A": "decimal_number"},
            ), controller.statusMessage)
            ids["Ap"] = self.source_id(controller, "Ap")
            step = self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5])
            change = self.set_min("2")
            action = self.then(change, step) if order == "change-first" else self.then(step, change)
            self.assertTrue(self.run_session(controller, action), f"{order}: {controller.statusMessage}")
            self.assert_committed_and_reopened(
                controller, ids, {"P": [3, 4], "R": [3, 4], "Ap": [3, 4, 20]}, f"app-{order}.aproj",
            )

    # ---- refusals keep the session and the project ----

    def test_parent_step_removing_a_column_the_reference_uses_is_refused_and_session_kept(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("P", two_column_script()), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        self.assertTrue(controller._create_saved_query(
            "R", [p_id], controller._loaded_candidates[p_id],
            {"operation": "reference", "source_ids": [p_id]}, {"A": "decimal_number", "B": "decimal_number"},
        ), controller.statusMessage)
        r_id = self.source_id(controller, "R")

        def setup(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, r_id, [OTHER_FILTER])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, setup), controller.statusMessage)
        before = self.rows(controller, r_id)
        kept: dict[str, object] = {}

        def remove_b_from_parent(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, p_id, [{"op": "remove_column", "column": "B"}])
            kept["staged"] = len(dialog._query_states[p_id]["steps"])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        ok = self.run_session(controller, remove_b_from_parent, expect_apply=False)
        self.assertFalse(ok)
        self.assertEqual(kept["staged"], 1)
        self.assertEqual(self.rows(controller, r_id), before)

    def test_changed_csv_root_under_a_reference_is_refused_and_project_kept(self) -> None:
        controller = self.controller()
        csv_path = self.root / "numbers.csv"
        csv_path.write_text("A\n1\n2\n3\n4\n5\n6\n", encoding="utf-8")
        self.assertTrue(controller._commit_import(csv_path, parse_file(csv_path)), controller.statusMessage)
        root_id = str(controller._active_source_id)
        controller._project["query_parameters"] = [dict(MIN_PARAMETER)]
        self.assertTrue(controller._create_saved_query(
            "R", [root_id], controller._loaded_candidates[root_id],
            {"operation": "reference", "source_ids": [root_id]}, {"A": "whole_number"},
        ), controller.statusMessage)
        r_id = self.source_id(controller, "R")

        def setup(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, r_id, [FILTER_BY_MIN])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, setup), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, r_id)), [4, 5, 6])

        def change_min_and_rewrite_csv(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [{**MIN_PARAMETER, "current_value": "2"}])
            csv_path.write_text("A\n100\n200\n", encoding="utf-8")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        ok = self.run_session(controller, change_min_and_rewrite_csv, expect_apply=False)
        self.assertFalse(ok)
        self.assertIn("changed during the Power Query session", controller.statusMessage)
        self.assertEqual(controller._project["query_parameters"][0]["current_value"], "3")
        self.assertEqual(self.values(self.rows(controller, r_id)), [4, 5, 6])


if __name__ == "__main__":
    unittest.main()
