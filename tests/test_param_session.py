"""PARAM1: changing a query parameter under a dependent query keeps the Power Query session (no UI, no Power BI).

Parameters are changed through the real Manage parameters path of TransformDataDialog and committed through
Close & Apply. Nothing here opens a window, queues a dialog, or re-reads a file or connector.
"""

from __future__ import annotations

import copy
import tempfile
from decimal import Decimal
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.local_table_dialogs import ManageQueryParametersDialog, TransformDataDialog
from analytics_studio.query_engine import append_candidates
from analytics_studio.m_query_source import evaluate_m_query
from analytics_studio.transformations import apply_transformations, source_column_types, validate_steps

RANDOM_SCRIPT = 'let S = #table(type table [A = number], {{Number.Random()}}) in S'
MIN_PARAMETER = {"name": "Min", "type": "whole_number", "current_value": "3"}
FILTER_BY_MIN = {"op": "filter_rows", "column": "A", "operator": "greater_than", "parameter": "Min"}


def numbers_script(values: str) -> str:
    rows = ", ".join("{" + value.strip() + "}" for value in values.split(","))
    return f"let S = #table(type table [A = number], {{{rows}}}) in S"


class ParamSessionTests(unittest.TestCase):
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
        # No timer may queue a dialog or a callback that outlives the test.
        timer_patcher = patch("analytics_studio.controller.QTimer")
        timer_patcher.start()
        self.addCleanup(timer_patcher.stop)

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
        """Run the real Manage parameters path with the given list, as the user would after Apply there."""
        def manager_apply(manager: ManageQueryParametersDialog):
            manager._parameters = copy.deepcopy(parameters)
            manager._accept_parameters()
            return QDialog.DialogCode.Accepted

        with patch.object(ManageQueryParametersDialog, "exec", new=manager_apply):
            dialog._manage_query_parameters()

    def set_steps(self, dialog: TransformDataDialog, query_id: str, steps: list[dict]) -> None:
        """Make the query active and stage its steps, as the step list does; the parameter values come from the dialog."""
        dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
        dialog._steps = copy.deepcopy(steps)
        dialog._step_metadata = [{} for _ in steps]
        dialog._preview_candidate = apply_transformations(
            dialog._source_candidate, dialog._steps, parameters=dialog._parameter_values(),
        )
        dialog._render_steps()
        dialog._refresh_preview()
        dialog._save_active_query_state()

    def make_base_with_parameter(self, controller: StudioController) -> tuple[str, str]:
        """Base = numbers 1, 5, 10 filtered by Min (3). Ref = reference over Base. Both saved, Min is in the project."""
        self.assertTrue(controller.create_query_from_script("Base", numbers_script("1, 5, 10")), controller.statusMessage)
        base_id = self.source_id(controller, "Base")

        def setup(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [MIN_PARAMETER])
            self.set_steps(dialog, base_id, [FILTER_BY_MIN])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, setup), controller.statusMessage)
        self.assertEqual(self.rows(controller, base_id), [{"A": 5}, {"A": 10}])
        self.assertTrue(controller._create_saved_query(
            "Ref", [base_id], controller._loaded_candidates[base_id],
            {"operation": "reference", "source_ids": [base_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        return base_id, self.source_id(controller, "Ref")

    def change_min_and_apply(self, controller: StudioController, new_value: str):
        def change(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [{**MIN_PARAMETER, "current_value": new_value}])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted
        return change

    # 1. The reported case: a parameter used by a query that has a reference query.
    def test_parameter_change_under_a_reference_query_applies(self) -> None:
        controller = self.controller()
        base_id, ref_id = self.make_base_with_parameter(controller)
        self.assertTrue(self.run_session(controller, self.change_min_and_apply(controller, "7")), controller.statusMessage)
        self.assertEqual(self.rows(controller, base_id), [{"A": 10}])
        self.assertEqual(self.rows(controller, ref_id), [{"A": 10}])
        self.assertEqual(controller._project["query_parameters"][0]["current_value"], "7")

    # 2. A reference of a reference.
    def test_parameter_change_under_a_reference_of_a_reference_applies(self) -> None:
        controller = self.controller()
        base_id, ref_id = self.make_base_with_parameter(controller)
        self.assertTrue(controller._create_saved_query(
            "Ref2", [ref_id], controller._loaded_candidates[ref_id],
            {"operation": "reference", "source_ids": [ref_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        ref2_id = self.source_id(controller, "Ref2")
        self.assertTrue(self.run_session(controller, self.change_min_and_apply(controller, "7")), controller.statusMessage)
        self.assertEqual(self.rows(controller, ref_id), [{"A": 10}])
        self.assertEqual(self.rows(controller, ref2_id), [{"A": 10}])

    # 3. An append and a merge over the parameter query.
    def test_parameter_change_under_append_and_merge_applies(self) -> None:
        controller = self.controller()
        base_id, ref_id = self.make_base_with_parameter(controller)
        self.assertTrue(controller.create_query_from_script("Other", numbers_script("20")), controller.statusMessage)
        other_id = self.source_id(controller, "Other")
        combined = append_candidates([controller._loaded_candidates[base_id], controller._loaded_candidates[other_id]])
        self.assertTrue(controller._create_saved_query(
            "Both", [base_id, other_id], combined,
            {"operation": "append", "source_ids": [base_id, other_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        both_id = self.source_id(controller, "Both")
        self.assertTrue(self.run_session(controller, self.change_min_and_apply(controller, "7")), controller.statusMessage)
        self.assertEqual(self.rows(controller, both_id), [{"A": 10}, {"A": 20}])

    def test_parameter_change_under_merge_applies(self) -> None:
        controller = self.controller()
        base_id, _ref_id = self.make_base_with_parameter(controller)
        self.assertTrue(controller.create_query_from_script("Lookup", numbers_script("10, 20")), controller.statusMessage)
        lookup_id = self.source_id(controller, "Lookup")
        left = controller._loaded_candidates[base_id]
        right = controller._loaded_candidates[lookup_id]
        from analytics_studio.query_engine import merge_candidates
        merged = merge_candidates(
            left, right, left_keys=["A"], right_keys=["A"], join_kind="left_outer", right_name="Lookup",
        )
        self.assertTrue(controller._create_saved_query(
            "Merged", [base_id, lookup_id], merged,
            {
                "operation": "merge", "source_ids": [base_id, lookup_id],
                "left_keys": ["A"], "right_keys": ["A"], "join_kind": "left_outer", "right_name": "Lookup",
            },
            {"A": "decimal_number"},
        ), controller.statusMessage)
        merged_id = self.source_id(controller, "Merged")
        self.assertTrue(self.run_session(controller, self.change_min_and_apply(controller, "7")), controller.statusMessage)
        self.assertEqual(self.rows(controller, merged_id), [{"A": Decimal("10"), "Lookup.A": Decimal("10")}])

    # 4. The parameter used by the reference's own step.
    def test_parameter_used_by_the_reference_own_step_applies(self) -> None:
        controller = self.controller()
        base_id, ref_id = self.make_base_with_parameter(controller)

        def add_filter_to_ref(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ref_id, [FILTER_BY_MIN])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, add_filter_to_ref), controller.statusMessage)
        self.assertEqual(self.rows(controller, ref_id), [{"A": 5}, {"A": 10}])
        self.assertTrue(self.run_session(controller, self.change_min_and_apply(controller, "7")), controller.statusMessage)
        self.assertEqual(self.rows(controller, base_id), [{"A": 10}])
        self.assertEqual(self.rows(controller, ref_id), [{"A": 10}])

    # 5. A Number.Random script query in the project keeps its rows when the parameter changes.
    def test_random_script_query_keeps_its_rows_when_a_parameter_changes(self) -> None:
        controller = self.controller()
        base_id, ref_id = self.make_base_with_parameter(controller)
        self.assertTrue(controller.create_query_from_script("Rand", RANDOM_SCRIPT), controller.statusMessage)
        rand_id = self.source_id(controller, "Rand")
        before = self.rows(controller, rand_id)
        self.assertTrue(self.run_session(controller, self.change_min_and_apply(controller, "7")), controller.statusMessage)
        self.assertEqual(self.rows(controller, rand_id), before)
        self.assertEqual(self.rows(controller, ref_id), [{"A": 10}])

    # 6. Change then Discard leaves the session, the parameters and the rows as they were.
    def test_parameter_change_then_discard_changes_nothing(self) -> None:
        controller = self.controller()
        base_id, ref_id = self.make_base_with_parameter(controller)
        before_project = copy.deepcopy(controller._project)
        before_base = self.rows(controller, base_id)
        before_ref = self.rows(controller, ref_id)

        def change_then_discard(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [{**MIN_PARAMETER, "current_value": "7"}])
            return QDialog.DialogCode.Rejected

        self.assertFalse(self.run_session(controller, change_then_discard, expect_apply=False))
        self.assertEqual(controller._project, before_project)
        self.assertEqual(self.rows(controller, base_id), before_base)
        self.assertEqual(self.rows(controller, ref_id), before_ref)

    # 7. Save and reopen after Apply keeps the changed parameter and the dependent rows.
    def test_save_and_reopen_after_parameter_change_keeps_dependent_rows(self) -> None:
        controller = self.controller()
        base_id, ref_id = self.make_base_with_parameter(controller)
        self.assertTrue(self.run_session(controller, self.change_min_and_apply(controller, "7")), controller.statusMessage)
        reopened = self.save_and_reopen(controller, "param.aproj")
        self.assertEqual(reopened._project["query_parameters"][0]["current_value"], "7")
        self.assertEqual(self.rows(reopened, base_id), [{"A": 10}])
        self.assertEqual(self.rows(reopened, ref_id), [{"A": 10}])


    # --- Stale-rows review (reviewer on b3146b3): dependents with their own parameter step after a step on the parent.
    LESS_THAN_5 = {"op": "filter_rows", "column": "A", "operator": "less_than", "value": "5"}

    def make_parent_chain(self, controller: StudioController) -> dict[str, str]:
        """P = numbers 1..6 filtered by Min (3). R = reference of P with Min step; R2 = reference of R with Min step;
        Ap = append of P and Other (20); AR = reference of Ap with Min step. Min is a project parameter."""
        self.assertTrue(controller.create_query_from_script("P", numbers_script("1, 2, 3, 4, 5, 6")), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        self.assertTrue(controller.create_query_from_script("Other", numbers_script("20")), controller.statusMessage)
        other_id = self.source_id(controller, "Other")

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
        r_id = self.source_id(controller, "R")
        self.assertTrue(controller._create_saved_query(
            "R2", [r_id], controller._loaded_candidates[r_id],
            {"operation": "reference", "source_ids": [r_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        r2_id = self.source_id(controller, "R2")
        combined = append_candidates([controller._loaded_candidates[p_id], controller._loaded_candidates[other_id]])
        self.assertTrue(controller._create_saved_query(
            "Ap", [p_id, other_id], combined,
            {"operation": "append", "source_ids": [p_id, other_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        ap_id = self.source_id(controller, "Ap")
        self.assertTrue(controller._create_saved_query(
            "AR", [ap_id], controller._loaded_candidates[ap_id],
            {"operation": "reference", "source_ids": [ap_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        ar_id = self.source_id(controller, "AR")

        # One session per dependent: the one-at-a-time rule refuses dependents staged together.
        for query_id in (r_id, r2_id, ar_id):
            def give_step(dialog: TransformDataDialog, query_id: str = query_id) -> QDialog.DialogCode:
                self.set_steps(dialog, query_id, [FILTER_BY_MIN])
                dialog._accept_candidate()
                return QDialog.DialogCode.Accepted

            self.assertTrue(self.run_session(controller, give_step), controller.statusMessage)
        return {"P": p_id, "R": r_id, "R2": r2_id, "AR": ar_id, "Other": other_id}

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
                candidate, validate_steps(state["steps"]), parameters=dialog._parameter_values(),
                initial_types=dict(types),
            )
            if dialog._active_query_id == query_id:
                dialog._source_candidate = candidate
                dialog._preview_candidate = state["preview_candidate"]

    def values(self, rows: list) -> list[int]:
        return [int(Decimal(str(row["A"]))) for row in rows]

    def assert_committed_and_reopened(self, controller: StudioController, ids: dict[str, str],
                                      expected: dict[str, list[int]], name: str) -> None:
        for label, want in expected.items():
            self.assertEqual(self.values(self.rows(controller, ids[label])), want, f"committed {label}")
        reopened = self.save_and_reopen(controller, name)
        for label, want in expected.items():
            self.assertEqual(self.values(self.rows(reopened, ids[label])), want, f"reopened {label}")

    def test_parameter_then_parent_step_commits_dependents_from_the_committed_parent(self) -> None:
        controller = self.controller()
        ids = self.make_parent_chain(controller)

        def change_min_then_add_step_on_parent(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [{**MIN_PARAMETER, "current_value": "2"}])
            self.set_steps(dialog, ids["P"], [FILTER_BY_MIN, self.LESS_THAN_5])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, change_min_then_add_step_on_parent), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {
            "P": [3, 4], "R": [3, 4], "R2": [3, 4], "AR": [3, 4, 20],
        }, "stale-step.aproj")

    def test_parameter_then_script_edit_on_parent_commits_dependents_from_the_committed_parent(self) -> None:
        controller = self.controller()
        ids = self.make_parent_chain(controller)
        ids["Ap"] = self.source_id(controller, "Ap")
        new_script = numbers_script("1, 2, 3, 4, 5, 6, 7")

        def change_min_then_edit_script(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [{**MIN_PARAMETER, "current_value": "2"}])
            state = dialog._query_states[ids["P"]]
            state["m_script"] = new_script
            state["source_record"]["m_script"] = new_script
            state["is_script_changed"] = True
            candidate = evaluate_m_query(new_script, ids["P"], str(state["name"]))
            candidate.set_source_identity(ids["P"])
            state["source_candidate"] = candidate
            state["source_column_types"] = source_column_types(candidate)
            state["preview_candidate"] = apply_transformations(
                candidate, validate_steps(state["steps"]),
                parameters=dialog._parameter_values(), initial_types=dict(state["source_column_types"]),
            )
            if dialog._active_query_id == ids["P"]:
                dialog._source_candidate = candidate
                dialog._preview_candidate = state["preview_candidate"]
            # Re-read the staged dependents as the editor does after Done: parents first, then their children.
            for parent_id in (ids["P"], ids["R"], ids["Ap"]):
                self.refresh_dependents(controller, dialog, parent_id)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, change_min_then_edit_script), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {
            "P": [3, 4, 5, 6, 7], "R": [3, 4, 5, 6, 7], "R2": [3, 4, 5, 6, 7], "AR": [3, 4, 5, 6, 7, 20],
        }, "script-edit.aproj")


if __name__ == "__main__":
    unittest.main()
