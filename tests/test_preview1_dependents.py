"""PREVIEW1: the Power Query window replays saved dependents after a parent step (no UI, no Power BI, no re-read).

Each sequence runs through the real TransformDataDialog session and Close & Apply. The window rows, the committed rows
and the rows after save and reopen must agree. Tiny in-memory tables, plus one 5,000-row timing that prints its number.
"""

from __future__ import annotations

import copy
import sys
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import ManageQueryParametersDialog, TransformDataDialog
from analytics_studio.query_engine import append_candidates, merge_candidates
from analytics_studio.transformations import apply_transformations

MIN_PARAMETER = {"name": "Min", "type": "whole_number", "current_value": "3"}
FILTER_BY_MIN = {"op": "filter_rows", "column": "A", "operator": "greater_than", "parameter": "Min"}
LESS_THAN_5 = {"op": "filter_rows", "column": "A", "operator": "less_than", "value": "5"}
GREATER_THAN_4 = {"op": "filter_rows", "column": "A", "operator": "greater_than", "value": "4"}
OTHER_FILTER = {"op": "filter_rows", "column": "B", "operator": "greater_than", "value": "5"}
REMOVE_B = {"op": "remove_column", "column": "B"}
DOUBLE_A = {
    "op": "add_custom_column", "name": "Doubled", "expression": "DoubleAmount([A])",
    "output_type": "decimal_number",
}
DOUBLE_FUNCTION = {
    "name": "DoubleAmount", "parameter": "Value", "parameter_type": "decimal_number",
    "return_type": "decimal_number", "expression": "Value * 2",
}
PARENT_KEY = {"left_keys": ["A"], "right_keys": ["A"], "join_kind": "left_outer", "right_name": "Lookup"}


def numbers_script(values: str) -> str:
    rows = ", ".join("{" + value.strip() + "}" for value in values.split(","))
    return f"let S = #table(type table [A = number], {{{rows}}}) in S"


def two_column_script() -> str:
    return "let S = #table(type table [A = number, B = number], {{1, 1}, {2, 8}, {3, 9}, {4, 2}}) in S"


class Preview1Fixtures(unittest.TestCase):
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

    # ---- fixture helpers ----

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def source_id(self, controller: StudioController, name: str) -> str:
        return next(
            str(item["id"]) for item in controller._project["data_sources"]
            if str(item.get("query_name", item.get("name", ""))) == name
        )

    def source_record(self, controller: StudioController, name: str) -> dict:
        return next(
            item for item in controller._project["data_sources"]
            if str(item.get("query_name", item.get("name", ""))) == name
        )

    def rows(self, controller: StudioController, source_id: str) -> list:
        return [dict(row) for row in controller._loaded_candidates[source_id].rows]

    def values(self, rows: list, column: str = "A") -> list[int]:
        return [int(Decimal(str(row[column]))) for row in rows]

    def window(self, dialog: TransformDataDialog, query_id: str) -> list:
        return [dict(row) for row in dialog._query_states[query_id]["preview_candidate"].rows]

    def assert_window(self, dialog: TransformDataDialog, ids: dict[str, str], expected: dict[str, list[int]],
                      label: str, column: str = "A") -> None:
        for name, want in expected.items():
            self.assertEqual(self.values(self.window(dialog, ids[name]), column), want, f"{label}: window {name}")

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

    def assert_committed_and_reopened(self, controller: StudioController, ids: dict[str, str],
                                      expected: dict[str, list[int]], name: str, column: str = "A") -> None:
        for label, want in expected.items():
            self.assertEqual(self.values(self.rows(controller, ids[label]), column), want, f"committed {label}")
        reopened = self.save_and_reopen(controller, name)
        for label, want in expected.items():
            self.assertEqual(self.values(self.rows(reopened, ids[label]), column), want, f"reopened {label}")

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

    def set_min(self, value: str):
        return lambda dialog: self.stage_parameters(dialog, [{**MIN_PARAMETER, "current_value": value}])

    def make_chain(self, controller: StudioController) -> dict[str, str]:
        """P = numbers 1..6. R = reference of P. R2 = reference of R. Other = 20. Ap = append(P, Other).
        Lookup = 2, 9. Mg = left outer merge of P with Lookup on A. No steps anywhere."""
        self.assertTrue(controller.create_query_from_script("P", numbers_script("1, 2, 3, 4, 5, 6")), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        self.assertTrue(controller.create_query_from_script("Other", numbers_script("20")), controller.statusMessage)
        other_id = self.source_id(controller, "Other")
        self.assertTrue(controller.create_query_from_script("Lookup", numbers_script("2, 9")), controller.statusMessage)
        lookup_id = self.source_id(controller, "Lookup")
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
        appended = append_candidates([controller._loaded_candidates[p_id], controller._loaded_candidates[other_id]])
        self.assertTrue(controller._create_saved_query(
            "Ap", [p_id, other_id], appended,
            {"operation": "append", "source_ids": [p_id, other_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        ap_id = self.source_id(controller, "Ap")
        merged = merge_candidates(
            controller._loaded_candidates[p_id], controller._loaded_candidates[lookup_id],
            left_keys=["A"], right_keys=["A"], join_kind="left_outer", right_name="Lookup",
        )
        self.assertTrue(controller._create_saved_query(
            "Mg", [p_id, lookup_id], merged,
            {"operation": "merge", "source_ids": [p_id, lookup_id], **PARENT_KEY},
            {"A": "decimal_number"},
        ), controller.statusMessage)
        mg_id = self.source_id(controller, "Mg")
        return {"P": p_id, "R": r_id, "R2": r2_id, "Ap": ap_id, "Mg": mg_id, "Other": other_id, "Lookup": lookup_id}

    def make_parameter_chain(self, controller: StudioController) -> dict[str, str]:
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

    # ---- add then remove a parent step; chain, append and merge follow ----

    # ---- excluded from report refresh: the excluded query and its descendants keep today's rows ----

    # ---- a broken dependent blocks Apply and says how to get out; reverting the parent step clears it ----

    def make_two_column_chain(self, controller: StudioController) -> dict[str, str]:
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
        return {"P": p_id, "R": r_id}

    # ---- parameter and parent step, both orders: the window follows both ----

    # ---- a reference whose own step calls a query function ----

    # ---- no recompute on a plain switch or a save with nothing changed upstream ----

    # ---- 5,000 rows with three dependents: window == committed == reopened, and the time ----


class Preview1DependentTests(Preview1Fixtures):
    def test_add_then_remove_parent_step_follows_in_window_and_applies(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        everything = {"P": [1, 2, 3, 4, 5, 6], "R": [1, 2, 3, 4, 5, 6], "R2": [1, 2, 3, 4, 5, 6],
                      "Ap": [1, 2, 3, 4, 5, 6, 20], "Mg": [1, 2, 3, 4, 5, 6]}
        added = {"P": [1, 2, 3, 4], "R": [1, 2, 3, 4], "R2": [1, 2, 3, 4], "Ap": [1, 2, 3, 4, 20], "Mg": [1, 2, 3, 4]}

        def add_then_remove(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [LESS_THAN_5])
            self.assert_window(dialog, ids, added, "added")
            self.set_steps(dialog, ids["P"], [])
            self.assert_window(dialog, ids, everything, "removed")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, add_then_remove), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, everything, "add-remove.aproj")

    def test_parent_step_follows_through_chain_append_and_merge(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        expected = {"P": [1, 2, 3, 4], "R": [1, 2, 3, 4], "R2": [1, 2, 3, 4], "Ap": [1, 2, 3, 4, 20], "Mg": [1, 2, 3, 4]}

        def step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [LESS_THAN_5])
            self.assert_window(dialog, ids, expected, "step")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, step), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, expected, "chain-step.aproj")

    def test_parent_script_edit_then_parent_step_follows_in_window_and_applies(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        new_script = numbers_script("1, 2, 3, 4, 5, 6, 7")

        def edit_script_then_step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(ids["P"]))
            state = dialog._query_states[ids["P"]]
            state["m_script"] = new_script
            state["source_record"]["m_script"] = new_script
            state["is_script_changed"] = True
            from analytics_studio.m_query_source import evaluate_m_query
            from analytics_studio.transformations import source_column_types
            candidate = evaluate_m_query(new_script, ids["P"], str(state["name"]))
            candidate.set_source_identity(ids["P"])
            state["source_candidate"] = candidate
            state["source_column_types"] = source_column_types(candidate)
            dialog._source_candidate = candidate
            self.set_steps(dialog, ids["P"], [GREATER_THAN_4])
            self.assert_window(dialog, ids, {"P": [5, 6, 7], "R": [5, 6, 7], "R2": [5, 6, 7]}, "script edit then step")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, edit_script_then_step), controller.statusMessage)
        self.assert_committed_and_reopened(
            controller, ids, {"P": [5, 6, 7], "R": [5, 6, 7], "R2": [5, 6, 7]}, "script-then-step.aproj",
        )

    def test_excluded_child_and_grandchild_keep_their_rows(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        self.assertTrue(controller._create_saved_query(
            "X", [ids["P"]], controller._loaded_candidates[ids["P"]],
            {"operation": "reference", "source_ids": [ids["P"]]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        ids["X"] = self.source_id(controller, "X")
        self.assertTrue(controller._create_saved_query(
            "G", [ids["X"]], controller._loaded_candidates[ids["X"]],
            {"operation": "reference", "source_ids": [ids["X"]]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        ids["G"] = self.source_id(controller, "G")
        self.source_record(controller, "X")["include_in_report_refresh"] = False
        frozen = [1, 2, 3, 4, 5, 6]

        def step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [LESS_THAN_5])
            self.assert_window(dialog, ids, {"P": [1, 2, 3, 4], "X": frozen, "G": frozen}, "excluded")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, step), controller.statusMessage)
        for label, want in {"P": [1, 2, 3, 4], "X": frozen, "G": frozen}.items():
            self.assertEqual(self.values(self.rows(controller, ids[label])), want, f"committed {label}")

    @unittest.expectedFailure  # Pre-existing, not PREVIEW1: after save and reopen an excluded query recomputes from its parent.
    def test_excluded_child_reopen_keeps_committed_rows_known_gap(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)
        self.assertTrue(controller._create_saved_query(
            "X", [ids["P"]], controller._loaded_candidates[ids["P"]],
            {"operation": "reference", "source_ids": [ids["P"]]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        ids["X"] = self.source_id(controller, "X")
        self.source_record(controller, "X")["include_in_report_refresh"] = False

        def step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [LESS_THAN_5])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, step), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"X": [1, 2, 3, 4, 5, 6]}, "excluded-reopen.aproj")

    def test_broken_child_shows_error_blocks_apply_then_revert_clears_it(self) -> None:
        controller = self.controller()
        ids = self.make_two_column_chain(controller)
        before = self.rows(controller, ids["R"])
        seen: dict[str, str] = {}

        def break_then_revert(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [REMOVE_B])
            seen["error"] = str(dialog._query_states[ids["R"]].get("preview_error", ""))
            self.assertTrue(seen["error"], "the broken dependent must show its error")
            self.assertIn("Undo", seen["error"])
            self.assertEqual(self.window(dialog, ids["R"]), [])
            dialog._accept_candidate()
            self.assertIsNone(dialog._accepted_queries)
            self.set_steps(dialog, ids["P"], [])
            self.assertNotIn("preview_error", dialog._query_states[ids["R"]])
            self.assert_window(dialog, ids, {"P": [1, 2, 3, 4], "R": [2, 3]}, "reverted")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, break_then_revert), controller.statusMessage)
        self.assert_committed_and_reopened(controller, ids, {"P": [1, 2, 3, 4], "R": [2, 3]}, "broken-revert.aproj")
        self.assertEqual(before, [{"A": Decimal("2"), "B": Decimal("8")}, {"A": Decimal("3"), "B": Decimal("9")}])

    def test_broken_child_left_in_place_refuses_apply_and_keeps_project(self) -> None:
        controller = self.controller()
        ids = self.make_two_column_chain(controller)
        before = self.rows(controller, ids["R"])

        def break_and_apply(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [REMOVE_B])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        ok = self.run_session(controller, break_and_apply, expect_apply=False)
        self.assertFalse(ok)
        self.assertEqual(self.rows(controller, ids["R"]), before)

    def test_parameter_and_parent_step_both_orders_window_matches_committed(self) -> None:
        for order in ("change-first", "step-first"):
            controller = self.controller(f"both-{order}.ini")
            ids = self.make_parameter_chain(controller)
            step = self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5])
            change = self.set_min("2")
            if order == "change-first":
                def action(dialog: TransformDataDialog, change=change, step=step) -> QDialog.DialogCode:
                    change(dialog)
                    self.assert_window(dialog, ids, {"P": [3, 4, 5, 6], "R": [3, 4, 5, 6]}, "change")
                    step(dialog)
                    self.assert_window(dialog, ids, {"P": [3, 4], "R": [3, 4]}, "change then step")
                    dialog._accept_candidate()
                    return QDialog.DialogCode.Accepted
            else:
                def action(dialog: TransformDataDialog, change=change, step=step) -> QDialog.DialogCode:
                    step(dialog)
                    self.assert_window(dialog, ids, {"P": [4], "R": [4]}, "step")
                    change(dialog)
                    self.assert_window(dialog, ids, {"P": [3, 4], "R": [3, 4]}, "step then change")
                    dialog._accept_candidate()
                    return QDialog.DialogCode.Accepted
            self.assertTrue(self.run_session(controller, action), f"{order}: {controller.statusMessage}")
            self.assert_committed_and_reopened(controller, ids, {"P": [3, 4], "R": [3, 4]}, f"both-{order}.aproj")

    def test_function_affected_reference_follows_parent_step(self) -> None:
        controller = self.controller()
        controller._project["query_functions"] = [dict(DOUBLE_FUNCTION)]
        self.assertTrue(controller.create_query_from_script("P", numbers_script("1, 2, 3, 4, 5, 6")), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        self.assertTrue(controller._create_saved_query(
            "R", [p_id], controller._loaded_candidates[p_id],
            {"operation": "reference", "source_ids": [p_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        r_id = self.source_id(controller, "R")
        ids = {"P": p_id, "R": r_id}

        def setup(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, r_id, [DOUBLE_A])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, setup), controller.statusMessage)

        def step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, p_id, [LESS_THAN_5])
            self.assert_window(dialog, ids, {"P": [1, 2, 3, 4]}, "function step")
            self.assertEqual(self.values(self.window(dialog, r_id), "Doubled"), [2, 4, 6, 8])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, step), controller.statusMessage)
        reopened = self.save_and_reopen(controller, "function.aproj")
        self.assertEqual(self.values(self.rows(controller, p_id)), [1, 2, 3, 4])
        self.assertEqual(self.values(self.rows(controller, r_id), "Doubled"), [2, 4, 6, 8])
        self.assertEqual(self.values(self.rows(reopened, r_id), "Doubled"), [2, 4, 6, 8])

    def test_plain_switch_and_save_do_not_recompute_dependents(self) -> None:
        controller = self.controller()
        ids = self.make_chain(controller)

        def step_then_switch(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [LESS_THAN_5])
            with patch("analytics_studio.local_table_dialogs.apply_transformations",
                       wraps=apply_transformations) as spy:
                for name in ("R", "P", "Ap", "P", "Mg", "R2", "P"):
                    dialog.query_list.setCurrentRow(dialog._query_order.index(ids[name]))
                    dialog._save_active_query_state()
                    dialog._save_active_query_state()
                calls = spy.call_count
            self.assertEqual(calls, 0, "a plain switch or save with nothing changed upstream must not recompute")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, step_then_switch), controller.statusMessage)
        self.assert_committed_and_reopened(
            controller, ids, {"P": [1, 2, 3, 4], "R": [1, 2, 3, 4], "R2": [1, 2, 3, 4]}, "no-recompute.aproj",
        )

    def test_five_thousand_rows_three_dependents_timing(self) -> None:
        controller = self.controller()
        csv_path = self.root / "numbers5000.csv"
        csv_path.write_text("A\n" + "".join(f"{number}\n" for number in range(1, 5001)), encoding="utf-8")
        self.assertTrue(controller._commit_import(csv_path, parse_file(csv_path)), controller.statusMessage)
        root_id = str(controller._active_source_id)
        self.assertTrue(controller._create_saved_query(
            "P", [root_id], controller._loaded_candidates[root_id],
            {"operation": "reference", "source_ids": [root_id]}, {"A": "whole_number"},
        ), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        self.assertTrue(controller.create_query_from_script("Other", numbers_script("20")), controller.statusMessage)
        other_id = self.source_id(controller, "Other")
        self.assertTrue(controller.create_query_from_script("Lookup", numbers_script("2, 9")), controller.statusMessage)
        lookup_id = self.source_id(controller, "Lookup")
        self.assertTrue(controller._create_saved_query(
            "R", [p_id], controller._loaded_candidates[p_id],
            {"operation": "reference", "source_ids": [p_id]}, {"A": "whole_number"},
        ), controller.statusMessage)
        r_id = self.source_id(controller, "R")
        appended = append_candidates([controller._loaded_candidates[p_id], controller._loaded_candidates[other_id]])
        self.assertTrue(controller._create_saved_query(
            "Ap", [p_id, other_id], appended,
            {"operation": "append", "source_ids": [p_id, other_id]}, {"A": "whole_number"},
        ), controller.statusMessage)
        ap_id = self.source_id(controller, "Ap")
        merged = merge_candidates(
            controller._loaded_candidates[p_id], controller._loaded_candidates[lookup_id],
            left_keys=["A"], right_keys=["A"], join_kind="left_outer", right_name="Lookup",
        )
        self.assertTrue(controller._create_saved_query(
            "Mg", [p_id, lookup_id], merged,
            {"operation": "merge", "source_ids": [p_id, lookup_id], **PARENT_KEY},
            {"A": "whole_number"},
        ), controller.statusMessage)
        mg_id = self.source_id(controller, "Mg")
        ids = {"P": p_id, "R": r_id, "Ap": ap_id, "Mg": mg_id}
        timing: dict[str, float] = {}
        big_filter = {"op": "filter_rows", "column": "A", "operator": "less_than", "value": "2501"}

        def step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            started = time.perf_counter()
            self.set_steps(dialog, p_id, [big_filter])
            timing["seconds"] = time.perf_counter() - started
            self.assertEqual(len(self.window(dialog, r_id)), 2500)
            self.assertEqual(len(self.window(dialog, ap_id)), 2501)
            self.assertEqual(len(self.window(dialog, mg_id)), 2500)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, step), controller.statusMessage)
        print(f"PREVIEW1 timing 5000 rows, 3 dependents: {timing['seconds']:.3f} s", file=sys.stderr)
        self.assertEqual(len(self.rows(controller, r_id)), 2500)
        self.assertEqual(len(self.rows(controller, ap_id)), 2501)
        self.assertEqual(len(self.rows(controller, mg_id)), 2500)


class Preview1ReviewTests(Preview1Fixtures):
    """Review of a88a70a: exclusion after a replay, grandchild exclusion, re-include, own steps on append and merge,
    a click on a broken dependent step, and the error wording when no parent changed."""

    LESS_THAN_3 = {"op": "filter_rows", "column": "A", "operator": "less_than", "value": "3"}
    LESS_THAN_100 = {"op": "filter_rows", "column": "A", "operator": "less_than", "value": "100"}
    DOUBLED = {
        "op": "add_custom_column", "name": "Doubled", "expression": "DoubleAmount([A])",
        "output_type": "decimal_number",
    }

    def make_refs(self, controller: StudioController) -> dict[str, str]:
        """P = 1, 2, 3. R = reference of P. R2 = reference of R. Other = 10. Both = append(P, Other). No steps."""
        self.assertTrue(controller.create_query_from_script("P", numbers_script("1, 2, 3")), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        self.assertTrue(controller.create_query_from_script("Other", numbers_script("10")), controller.statusMessage)
        other_id = self.source_id(controller, "Other")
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
        appended = append_candidates([controller._loaded_candidates[p_id], controller._loaded_candidates[other_id]])
        self.assertTrue(controller._create_saved_query(
            "Both", [p_id, other_id], appended,
            {"operation": "append", "source_ids": [p_id, other_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        both_id = self.source_id(controller, "Both")

        def commit_as_saved(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog._accept_candidate()  # a no-op Close & Apply: the raw cache takes the committed form, as in the app
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, commit_as_saved), controller.statusMessage)
        return {"P": p_id, "R": r_id, "R2": r2_id, "Other": other_id, "Both": both_id}

    def set_include(self, dialog: TransformDataDialog, query_id: str, included: bool) -> None:
        dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
        dialog.query_refresh_included_checkbox.setChecked(included)
        dialog._save_active_query_state()

    def raw_values(self, controller: StudioController, query_id: str) -> list[int]:
        return self.values([dict(row) for row in controller._raw_candidates[query_id].rows])

    def test_exclude_child_after_replay_keeps_session_open_raw_and_rows(self) -> None:
        controller = self.controller()
        ids = self.make_refs(controller)

        def step_then_exclude(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [self.LESS_THAN_3])
            self.assert_window(dialog, ids, {"P": [1, 2], "R": [1, 2]}, "replayed")
            self.set_include(dialog, ids["R"], False)
            self.assert_window(dialog, ids, {"R": [1, 2, 3]}, "excluded after replay")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, step_then_exclude), controller.statusMessage)
        self.assertEqual(self.raw_values(controller, ids["R"]), [1, 2, 3], "stored raw snapshot")
        self.assertEqual(self.values(self.rows(controller, ids["P"])), [1, 2])
        self.assertEqual(self.values(self.rows(controller, ids["R"])), [1, 2, 3], "committed excluded rows")

        def following_session(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, following_session), controller.statusMessage)
        self.assertEqual(self.raw_values(controller, ids["R"]), [1, 2, 3], "raw after a following session")
        self.assertEqual(self.values(self.rows(controller, ids["R"])), [1, 2, 3])

    def test_exclude_grandchild_after_replay_applies_and_keeps_its_raw(self) -> None:
        controller = self.controller()
        ids = self.make_refs(controller)

        def step_then_exclude_grandchild(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [self.LESS_THAN_3])
            self.set_include(dialog, ids["R2"], False)
            # A report-refresh toggle returns every replayed saved dependent to its session-open rows (main's rule).
            self.assert_window(dialog, ids, {"P": [1, 2], "R": [1, 2, 3], "R2": [1, 2, 3]}, "grandchild excluded")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, step_then_exclude_grandchild), controller.statusMessage)
        self.assertEqual(self.raw_values(controller, ids["R2"]), [1, 2, 3], "grandchild stored raw")
        self.assertEqual(self.values(self.rows(controller, ids["P"])), [1, 2])
        # Apply rebuilds a derived reference from the committed parent, as main does: P changed, so R stores [1, 2].
        self.assertEqual(self.values(self.rows(controller, ids["R"])), [1, 2], "committed R as main stores it")
        self.assertEqual(self.values(self.rows(controller, ids["R2"])), [1, 2, 3], "committed excluded grandchild")

    def test_reinclude_next_session_keeps_the_rows_main_keeps(self) -> None:
        controller = self.controller()
        ids = self.make_refs(controller)

        def step_then_exclude(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [self.LESS_THAN_3])
            self.set_include(dialog, ids["R"], False)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, step_then_exclude), controller.statusMessage)

        def reinclude(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_include(dialog, ids["R"], True)
            # The toggle keeps saved queries from replaying: the re-included reference shows its stored rows, as main does.
            self.assert_window(dialog, ids, {"R": [1, 2, 3]}, "re-included")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, reinclude), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, ids["R"])), [1, 2, 3], "committed re-included rows")
        self.assertEqual(self.raw_values(controller, ids["R"]), [1, 2, 3])

    def test_add_then_remove_parent_step_with_exclusion_applies(self) -> None:
        controller = self.controller()
        ids = self.make_refs(controller)

        def exclude_then_add_remove(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [self.LESS_THAN_3])
            self.set_include(dialog, ids["R"], False)
            self.set_steps(dialog, ids["P"], [])
            self.set_steps(dialog, ids["P"], [self.LESS_THAN_3])
            self.set_steps(dialog, ids["P"], [])
            self.assert_window(dialog, ids, {"P": [1, 2, 3], "R": [1, 2, 3]}, "added and removed")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, exclude_then_add_remove), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, ids["P"])), [1, 2, 3])
        self.assertEqual(self.values(self.rows(controller, ids["R"])), [1, 2, 3])
        self.assertEqual(self.raw_values(controller, ids["R"]), [1, 2, 3])

    def test_own_step_on_append_with_calculated_column_applies_and_reverts(self) -> None:
        controller = self.controller()
        controller._project["query_functions"] = [dict(DOUBLE_FUNCTION)]
        ids = self.make_refs(controller)

        def add_own_step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["Both"], [self.DOUBLED])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, add_own_step), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, ids["Both"])), [1, 2, 3, 10])
        self.assertEqual(self.values(self.rows(controller, ids["Both"]), "Doubled"), [2, 4, 6, 20])

        def remove_own_step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["Both"], [])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, remove_own_step), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, ids["Both"])), [1, 2, 3, 10])

    def test_own_step_on_merge_applies_and_reverts(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("P", numbers_script("1, 2, 3")), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        self.assertTrue(controller.create_query_from_script("Lookup", numbers_script("2, 9")), controller.statusMessage)
        lookup_id = self.source_id(controller, "Lookup")
        merged = merge_candidates(
            controller._loaded_candidates[p_id], controller._loaded_candidates[lookup_id],
            left_keys=["A"], right_keys=["A"], join_kind="left_outer", right_name="Lookup",
        )
        self.assertTrue(controller._create_saved_query(
            "Mg", [p_id, lookup_id], merged,
            {"operation": "merge", "source_ids": [p_id, lookup_id], **PARENT_KEY}, {"A": "decimal_number"},
        ), controller.statusMessage)
        mg_id = self.source_id(controller, "Mg")

        def add_own_step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, mg_id, [self.LESS_THAN_100])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, add_own_step), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, mg_id)), [1, 2, 3])

        def remove_own_step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, mg_id, [])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, remove_own_step), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, mg_id)), [1, 2, 3])

    def test_error_after_own_step_edit_does_not_blame_a_parent(self) -> None:
        controller = self.controller()
        ids = self.make_refs(controller)

        def step_then_break_own_step(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, ids["P"], [self.LESS_THAN_3])
            dialog._query_states[ids["R"]]["steps"] = [{"op": "remove_column", "column": "Missing"}]
            dialog._refresh_staged_query_dependencies()
            message = str(dialog._query_states[ids["R"]].get("preview_error", ""))
            self.assertTrue(message, "the broken own step must show an error")
            self.assertNotIn("Undo the step on", message)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.run_session(controller, step_then_break_own_step, expect_apply=False)

    def test_clicking_a_step_on_a_broken_dependent_shows_the_error(self) -> None:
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

        def break_then_click(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_steps(dialog, p_id, [REMOVE_B])
            dialog.query_list.setCurrentRow(dialog._query_order.index(r_id))
            self.assertTrue(dialog._query_states[r_id].get("preview_error"))
            uncaught: list[BaseException] = []
            hook = sys.excepthook
            sys.excepthook = lambda kind, value, _tb: uncaught.append(value)
            try:
                dialog.step_list.setCurrentRow(-1)
                dialog.step_list.setCurrentRow(0)
            finally:
                sys.excepthook = hook
            self.assertEqual(uncaught, [], "a click on a broken dependent step must not raise")
            self.assertIn("Undo", dialog.error_label.text())
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.run_session(controller, break_then_click, expect_apply=False)

    # ---- include-toggle cases from the PREVIEW1 re-review (main's rows) ----

    def test_reinclude_calculated_table_over_filtered_parent_stores_main_rows(self) -> None:
        from analytics_studio.measures import evaluate_calculated_table

        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("P", numbers_script("1, 2, 3, 4")), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        input_candidate = controller._loaded_candidates[p_id]
        headers, rows = evaluate_calculated_table("DISTINCT('P'[A])", input_candidate, "P")
        calc = type(input_candidate)("query", list(headers), list(rows), {}, [])
        self.assertTrue(controller._create_saved_query(
            "CT", [p_id], calc,
            {"operation": "calculated_table", "source_ids": [p_id], "expression": "DISTINCT('P'[A])", "source_table": "P"},
            {"A": "decimal_number"},
        ), controller.statusMessage)
        ct_id = self.source_id(controller, "CT")
        self.assertTrue(controller.setQueryRefreshIncluded(ct_id, False), controller.statusMessage)

        def include_and_filter_parent(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_include(dialog, ct_id, True)
            self.set_steps(dialog, p_id, [self.LESS_THAN_3])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, include_and_filter_parent), controller.statusMessage)
        stored = self.values(self.rows(controller, ct_id))
        self.assertEqual(stored, [1, 2], "calculated table stored rows (main)")
        self.assertEqual(self.values(self.rows(controller, p_id)), [1, 2])

    def test_untick_include_on_reference_to_csv_changed_on_disk_applies(self) -> None:
        controller = self.controller()
        csv_path = self.root / "numbers.csv"
        csv_path.write_text("A\n1\n2\n3\n", encoding="utf-8")
        self.assertTrue(controller._commit_import(csv_path, parse_file(csv_path)), controller.statusMessage)
        root_id = str(controller._active_source_id)
        self.assertTrue(controller._create_saved_query(
            "R", [root_id], controller._loaded_candidates[root_id],
            {"operation": "reference", "source_ids": [root_id]}, {"A": "whole_number"},
        ), controller.statusMessage)
        r_id = self.source_id(controller, "R")

        def commit_as_saved(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, commit_as_saved), controller.statusMessage)
        csv_path.write_text("A\n100\n200\n", encoding="utf-8")

        def untick(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_include(dialog, r_id, False)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, untick), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, r_id)), [1, 2, 3], "reference keeps its rows (no re-read)")
        self.assertFalse(self.source_record(controller, "R").get("include_in_report_refresh", True))

    def test_untick_include_on_merge_after_calculated_column_on_parent_applies(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("P", numbers_script("1, 2, 3")), controller.statusMessage)
        p_id = self.source_id(controller, "P")
        self.assertTrue(controller.create_query_from_script("Lookup", numbers_script("2, 9")), controller.statusMessage)
        lookup_id = self.source_id(controller, "Lookup")
        merged = merge_candidates(
            controller._loaded_candidates[p_id], controller._loaded_candidates[lookup_id],
            left_keys=["A"], right_keys=["A"], join_kind="left_outer", right_name="Lookup",
        )
        self.assertTrue(controller._create_saved_query(
            "Mg", [p_id, lookup_id], merged,
            {"operation": "merge", "source_ids": [p_id, lookup_id], **PARENT_KEY}, {"A": "decimal_number"},
        ), controller.statusMessage)
        mg_id = self.source_id(controller, "Mg")
        controller.selectTable(p_id)
        self.assertEqual(controller.save_calculated_column("Dbl", "1"), "")

        def untick(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_include(dialog, mg_id, False)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, untick), controller.statusMessage)
        self.assertEqual(self.values(self.rows(controller, mg_id)), [1, 2, 3])
        self.assertFalse(self.source_record(controller, "Mg").get("include_in_report_refresh", True))


if __name__ == "__main__":
    unittest.main()
