"""PARAM3: parameter and dependency faults in the Power Query session (real controller, real dialogs, offscreen).

Each fault is reproduced through Manage parameters and Close & Apply, then compared with the rows after save and reopen.
Small CSV and script tables only; temporary files in a fresh folder per test.
"""

from __future__ import annotations

import copy
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.m_query_source import evaluate_m_query
from analytics_studio.query_engine import append_candidates, merge_candidates
from analytics_studio.local_table_dialogs import CalculatedTableDialog, ManageQueryParametersDialog, TransformDataDialog
from analytics_studio.transformations import apply_transformations, source_column_types, validate_steps

PARAM_N = {"name": "N", "type": "whole_number", "current_value": "0"}
FILTER_BY_N = {"op": "filter_rows", "column": "A", "operator": "greater_than", "parameter": "N"}
GREATER_THAN_0 = {"op": "filter_rows", "column": "A", "operator": "greater_than", "value": "0"}


def numbers_script(values: str) -> str:
    rows = ", ".join("{" + value.strip() + "}" for value in values.split(","))
    return f"let S = #table(type table [A = number], {{{rows}}}) in S"


class Param3SessionTests(unittest.TestCase):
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
            if str(item.get("query_name") or Path(str(item.get("name", ""))).stem) == name
        )

    def values(self, controller: StudioController, source_id: str) -> list[int]:
        return [int(Decimal(str(row["A"]))) for row in controller._loaded_candidates[source_id].rows]

    def write_csv(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text)
        return path

    def import_csv(self, controller: StudioController, path: Path) -> None:
        self.assertTrue(controller._commit_import(path, parse_file(path)), controller.statusMessage)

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
        # UX2.4b: a freshly loaded CSV lists its import steps first; the test's steps follow them (never replace them)
        state = dialog._query_states[query_id]
        imports = copy.deepcopy(list(state.get("steps", []))[:int(state.get("import_step_count", 0))])
        dialog._steps = [*imports, *copy.deepcopy(steps)]
        dialog._step_metadata = [{} for _ in dialog._steps]
        dialog._preview_candidate = apply_transformations(
            dialog._source_candidate, dialog._steps, parameters=dialog._parameter_values(),
            initial_types=dialog._active_source_types(),
        )
        dialog._render_steps()
        dialog._refresh_preview()
        dialog._save_active_query_state()

    def set_n(self, value: str):
        """Action: stage N = value in the Manage parameters path."""
        def stage(dialog: TransformDataDialog) -> None:
            self.stage_parameters(dialog, [{**PARAM_N, "current_value": value}])
        return stage

    def then(self, *steps):
        """Build a session action from ordered steps, then Close & Apply."""
        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            for step in steps:
                step(dialog)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted
        return action

    def parent_step(self, query_id: str, steps: list[dict]):
        return lambda dialog: self.set_steps(dialog, query_id, steps)

    def create_calculated_table(self, controller: StudioController, source_id: str, column: str, name: str) -> bool:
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

    # ---- fault 1: calculated table over a parameter-dependent table ----

    def make_csv_with_parameter_step(self, controller: StudioController) -> str:
        """Table a = CSV 1,2,3 with the step 'A greater than parameter N' (N = 0 gives 1,2,3)."""
        self.import_csv(controller, self.write_csv("a.csv", "A\n1\n2\n3\n"))
        a_id = self.source_id(controller, "a")

        def setup(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [PARAM_N])
            self.set_steps(dialog, a_id, [FILTER_BY_N])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, setup), controller.statusMessage)
        self.assertEqual(self.values(controller, a_id), [1, 2, 3])
        return a_id

    def test_calculated_table_on_a_parameter_dependent_table_follows_the_parameter(self) -> None:
        controller = self.controller()
        a_id = self.make_csv_with_parameter_step(controller)
        self.assertTrue(self.create_calculated_table(controller, a_id, "A", "Ta"), controller.statusMessage)
        ta_id = self.source_id(controller, "Ta")
        self.assertEqual(self.values(controller, ta_id), [1, 2, 3])

        self.assertTrue(self.run_session(controller, self.then(self.set_n("1"))), controller.statusMessage)
        self.assertEqual(self.values(controller, a_id), [2, 3], "committed a")
        self.assertEqual(self.values(controller, ta_id), [2, 3], "committed Ta")
        reopened = self.save_and_reopen(controller, "fault1.npa")
        self.assertEqual(self.values(reopened, self.source_id(reopened, "a")), [2, 3], "reopened a")
        self.assertEqual(self.values(reopened, self.source_id(reopened, "Ta")), [2, 3], "reopened Ta")


    def test_calculated_table_over_a_reference_of_the_parameter_table_follows_the_parameter(self) -> None:
        controller = self.controller()
        a_id = self.make_csv_with_parameter_step(controller)
        self.assertTrue(controller._create_saved_query(
            "R", [a_id], controller._loaded_candidates[a_id],
            {"operation": "reference", "source_ids": [a_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        r_id = self.source_id(controller, "R")
        self.assertTrue(self.create_calculated_table(controller, r_id, "A", "Tr"), controller.statusMessage)
        tr_id = self.source_id(controller, "Tr")

        self.assertTrue(self.run_session(controller, self.then(self.set_n("1"))), controller.statusMessage)
        self.assertEqual(self.values(controller, r_id), [2, 3], "committed R")
        self.assertEqual(self.values(controller, tr_id), [2, 3], "committed Tr")
        reopened = self.save_and_reopen(controller, "fault1-ref.npa")
        self.assertEqual(self.values(reopened, self.source_id(reopened, "R")), [2, 3], "reopened R")
        self.assertEqual(self.values(reopened, self.source_id(reopened, "Tr")), [2, 3], "reopened Tr")

    def test_calculated_table_over_an_append_of_the_parameter_table_follows_the_parameter(self) -> None:
        controller = self.controller()
        a_id = self.make_csv_with_parameter_step(controller)
        self.import_csv(controller, self.write_csv("b.csv", "A\n7\n"))
        b_id = self.source_id(controller, "b")
        combined = append_candidates([controller._loaded_candidates[a_id], controller._loaded_candidates[b_id]])
        self.assertTrue(controller._create_saved_query(
            "Ap", [a_id, b_id], combined,
            {"operation": "append", "source_ids": [a_id, b_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        ap_id = self.source_id(controller, "Ap")
        self.assertTrue(self.create_calculated_table(controller, ap_id, "A", "Tp"), controller.statusMessage)
        tp_id = self.source_id(controller, "Tp")
        self.assertEqual(self.values(controller, tp_id), [1, 2, 3, 7])

        self.assertTrue(self.run_session(controller, self.then(self.set_n("1"))), controller.statusMessage)
        self.assertEqual(self.values(controller, ap_id), [2, 3, 7], "committed Ap")
        self.assertEqual(self.values(controller, tp_id), [2, 3, 7], "committed Tp")
        reopened = self.save_and_reopen(controller, "fault1-append.npa")
        self.assertEqual(self.values(reopened, self.source_id(reopened, "Tp")), [2, 3, 7], "reopened Tp")


    # ---- fault 2: dependents excluded from report refresh are recomputed by Close & Apply ----

    LESS_THAN_3 = {"op": "filter_rows", "column": "A", "operator": "less_than", "value": "3"}

    def make_excluded_dependents(self, controller: StudioController) -> dict[str, str]:
        """a = CSV 1,2,3 with the parameter step (N = 0); b = CSV 1,2,3,4 with no parameter; Lookup = script 2,3.
        Excluded from report refresh: R (reference of a), R2 (reference of R), Ap (append of a and b),
        Mg (left outer merge of a and Lookup), Tr (calculated table on R), Keep (reference of b, inputs unchanged)."""
        a_id = self.make_csv_with_parameter_step(controller)
        self.import_csv(controller, self.write_csv("b.csv", "A\n1\n2\n3\n4\n"))
        b_id = self.source_id(controller, "b")
        self.assertTrue(controller.create_query_from_script("Lookup", numbers_script("2, 3")), controller.statusMessage)
        lookup_id = self.source_id(controller, "Lookup")
        from analytics_studio.query_engine import append_candidates, merge_candidates

        def saved(name: str, sources: list[str], candidate, definition: dict) -> str:
            self.assertTrue(controller._create_saved_query(
                name, sources, candidate, definition, {"A": "decimal_number"},
            ), controller.statusMessage)
            return self.source_id(controller, name)

        ids = {"a": a_id, "b": b_id}
        ids["R"] = saved("R", [a_id], controller._loaded_candidates[a_id],
                         {"operation": "reference", "source_ids": [a_id]})
        ids["R2"] = saved("R2", [ids["R"]], controller._loaded_candidates[ids["R"]],
                          {"operation": "reference", "source_ids": [ids["R"]]})
        ids["Ap"] = saved("Ap", [a_id, b_id],
                          append_candidates([controller._loaded_candidates[a_id], controller._loaded_candidates[b_id]]),
                          {"operation": "append", "source_ids": [a_id, b_id]})
        ids["Mg"] = saved("Mg", [a_id, lookup_id], merge_candidates(
            controller._loaded_candidates[a_id], controller._loaded_candidates[lookup_id],
            left_keys=["A"], right_keys=["A"], join_kind="left_outer", right_name="Lookup",
        ), {"operation": "merge", "source_ids": [a_id, lookup_id], "left_keys": ["A"], "right_keys": ["A"],
            "join_kind": "left_outer", "right_name": "Lookup"})
        ids["Keep"] = saved("Keep", [b_id], controller._loaded_candidates[b_id],
                            {"operation": "reference", "source_ids": [b_id]})
        self.assertTrue(self.create_calculated_table(controller, ids["R"], "A", "Tr"), controller.statusMessage)
        ids["Tr"] = self.source_id(controller, "Tr")
        for source in controller._project["data_sources"]:
            if source.get("id") in ids.values() and source.get("id") not in (a_id, b_id):
                source["include_in_report_refresh"] = False
        return ids

    def check_excluded_dependents(self, controller: StudioController, ids: dict[str, str],
                                  expected: dict[str, list[int]], name: str) -> None:
        for label, want in expected.items():
            self.assertEqual(self.values(controller, ids[label]), want, f"committed {label}")
        for label in ("R", "R2", "Ap", "Mg", "Tr", "Keep"):
            source = next(item for item in controller._project["data_sources"] if item["id"] == ids[label])
            self.assertFalse(source.get("include_in_report_refresh", True), f"{label} must stay excluded")
        reopened = self.save_and_reopen(controller, name)
        for label, want in expected.items():
            self.assertEqual(self.values(reopened, ids[label]), want, f"reopened {label}")

    def test_parameter_change_recomputes_excluded_dependents_and_keeps_unchanged_ones(self) -> None:
        controller = self.controller()
        ids = self.make_excluded_dependents(controller)
        self.assertTrue(self.run_session(controller, self.then(self.set_n("1"))), controller.statusMessage)
        self.check_excluded_dependents(controller, ids, {
            "a": [2, 3], "R": [2, 3], "R2": [2, 3], "Tr": [2, 3], "Mg": [2, 3],
            "Ap": [2, 3, 1, 2, 3, 4], "Keep": [1, 2, 3, 4],
        }, "fault2-param.npa")

    def test_description_only_parameter_edit_leaves_excluded_dependents_as_they_were(self) -> None:
        controller = self.controller()
        ids = self.make_excluded_dependents(controller)
        self.assertTrue(self.run_session(controller, self.then(
            lambda dialog: self.stage_parameters(dialog, [{**PARAM_N, "description": "a note"}]),
        )), controller.statusMessage)
        self.check_excluded_dependents(controller, ids, {
            "a": [1, 2, 3], "R": [1, 2, 3], "R2": [1, 2, 3], "Tr": [1, 2, 3], "Mg": [1, 2, 3],
            "Ap": [1, 2, 3, 1, 2, 3, 4], "Keep": [1, 2, 3, 4],
        }, "fault2-description.npa")

    def test_parent_step_edit_recomputes_excluded_dependents_and_keeps_unchanged_ones(self) -> None:
        controller = self.controller()
        ids = self.make_excluded_dependents(controller)
        self.assertTrue(self.run_session(controller, self.then(
            self.parent_step(ids["a"], [FILTER_BY_N, self.LESS_THAN_3]),
        )), controller.statusMessage)
        self.check_excluded_dependents(controller, ids, {
            "a": [1, 2], "R": [1, 2], "R2": [1, 2], "Tr": [1, 2], "Mg": [1, 2],
            "Ap": [1, 2, 1, 2, 3, 4], "Keep": [1, 2, 3, 4],
        }, "fault2-step.npa")

    # ---- fault 3: an unavailable query that reads a changed parameter ----

    def make_two_parameter_csvs(self, controller: StudioController, b_reads_n: bool = True) -> tuple[str, str]:
        """a and b are CSV tables 1,2,3 with the step 'A greater than parameter N'; N = 0 in the saved project."""
        self.import_csv(controller, self.write_csv("a.csv", "A\n1\n2\n3\n"))
        self.import_csv(controller, self.write_csv("b.csv", "A\n1\n2\n3\n"))
        a_id = self.source_id(controller, "a")
        b_id = self.source_id(controller, "b")

        def setup(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [PARAM_N])
            self.set_steps(dialog, a_id, [FILTER_BY_N])
            if b_reads_n:
                self.set_steps(dialog, b_id, [FILTER_BY_N])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, setup), controller.statusMessage)
        self.assertEqual(self.values(controller, a_id), [1, 2, 3])
        self.assertEqual(self.values(controller, b_id), [1, 2, 3])
        return a_id, b_id

    def reopen_without_b(self, controller: StudioController) -> StudioController:
        """Save the project, delete b.csv, and open the project again: b is then an unavailable query."""
        path = self.root / "two-tables.npa"
        self.assertTrue(controller._save_to(path), controller.statusMessage)
        (self.root / "b.csv").unlink()
        reopened = self.controller("reopened-two-tables.ini")
        self.assertTrue(reopened.open_project_path(path), reopened.statusMessage)
        return reopened

    def run_session_recording_errors(self, controller: StudioController, action) -> tuple[bool, list[str]]:
        errors: list[str] = []

        def record(dialog: TransformDataDialog, message: str) -> None:
            errors.append(str(message))

        with patch.object(TransformDataDialog, "_show_error", new=record):
            ok = self.run_session(controller, action)
        return ok, errors

    def test_parameter_change_refused_when_an_unavailable_query_reads_it_and_nothing_changes(self) -> None:
        controller = self.controller()
        a_id, b_id = self.make_two_parameter_csvs(controller)
        controller = self.reopen_without_b(controller)
        seen: dict[str, object] = {}

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            seen["unavailable"] = bool(dialog._query_states[b_id].get("is_unavailable"))
            dialog.query_list.setCurrentRow(dialog._query_order.index(a_id))
            self.set_n("1")(dialog)
            seen["parameters"] = copy.deepcopy(dialog._query_parameters)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        ok, errors = self.run_session_recording_errors(controller, action)
        self.assertTrue(seen["unavailable"], "b must be unavailable in the session")
        self.assertEqual(seen["parameters"], [PARAM_N], "the refused parameter change must not be staged")
        self.assertTrue(any("uses it: b." in message and "retry" in message for message in errors), errors)
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.values(controller, a_id), [1, 2, 3])
        reopened = self.save_and_reopen(controller, "fault3.npa")
        self.assertEqual(self.values(reopened, self.source_id(reopened, "a")), [1, 2, 3], "reopened a")

    def test_description_only_parameter_edit_is_allowed_when_a_query_is_unavailable(self) -> None:
        controller = self.controller()
        a_id, b_id = self.make_two_parameter_csvs(controller)
        controller = self.reopen_without_b(controller)

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [{**PARAM_N, "description": "a note"}])
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        ok, errors = self.run_session_recording_errors(controller, action)
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(errors, [])

    def test_parameter_change_is_allowed_when_the_unavailable_query_does_not_read_it(self) -> None:
        controller = self.controller()
        a_id, b_id = self.make_two_parameter_csvs(controller, b_reads_n=False)
        self.assertTrue(controller.create_query_from_script("Other", numbers_script("1, 2")), controller.statusMessage)
        controller = self.reopen_without_b(controller)

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.set_n("1")(dialog)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        ok, errors = self.run_session_recording_errors(controller, action)
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(errors, [])
        self.assertEqual(self.values(controller, a_id), [2, 3])

    # ---- review F1: a parent gains steps in the session; excluded dependents with their own steps ----

    def make_steps_dependents(self, controller: StudioController) -> dict[str, str]:
        """a = CSV 1..5 with no steps; b = CSV 1..5; Lookup = script 2,3; parameter N = 0 with no steps on a.
        Excluded dependents, each with its own saved step 'A greater than parameter N':
        R (reference of a), Ap (append of a and b), Mg (left outer merge of a and Lookup); and Tc (calculated table on a)."""
        self.import_csv(controller, self.write_csv("a.csv", "A\n1\n2\n3\n4\n5\n"))
        a_id = self.source_id(controller, "a")
        self.import_csv(controller, self.write_csv("b.csv", "A\n1\n2\n3\n4\n5\n"))
        b_id = self.source_id(controller, "b")
        self.assertTrue(controller.create_query_from_script("Lookup", numbers_script("2, 3")), controller.statusMessage)
        lookup_id = self.source_id(controller, "Lookup")
        self.assertTrue(self.run_session(controller, self.then(
            lambda dialog: self.stage_parameters(dialog, [PARAM_N]),
        )), controller.statusMessage)

        def saved(name: str, sources: list[str], candidate, definition: dict) -> str:
            self.assertTrue(controller._create_saved_query(
                name, sources, candidate, definition, {"A": "decimal_number"},
            ), controller.statusMessage)
            return self.source_id(controller, name)

        ids = {"a": a_id, "b": b_id, "Lookup": lookup_id}
        ids["R"] = saved("R", [a_id], controller._loaded_candidates[a_id],
                         {"operation": "reference", "source_ids": [a_id]})
        ids["Ap"] = saved("Ap", [a_id, b_id],
                          append_candidates([controller._loaded_candidates[a_id], controller._loaded_candidates[b_id]]),
                          {"operation": "append", "source_ids": [a_id, b_id]})
        ids["Mg"] = saved("Mg", [a_id, lookup_id], merge_candidates(
            controller._loaded_candidates[a_id], controller._loaded_candidates[lookup_id],
            left_keys=["A"], right_keys=["A"], join_kind="left_outer", right_name="Lookup",
        ), {"operation": "merge", "source_ids": [a_id, lookup_id], "left_keys": ["A"], "right_keys": ["A"],
            "join_kind": "left_outer", "right_name": "Lookup"})
        self.assertTrue(self.create_calculated_table(controller, a_id, "A", "Tc"), controller.statusMessage)
        ids["Tc"] = self.source_id(controller, "Tc")
        # Each saved dependent gets its own step, set at N = 0 (every row passes, so nothing changes yet).
        self.assertTrue(self.run_session(controller, self.then(
            self.set_steps_action(ids["R"], [FILTER_BY_N]),
            self.set_steps_action(ids["Ap"], [FILTER_BY_N]),
            self.set_steps_action(ids["Mg"], [FILTER_BY_N]),
        )), controller.statusMessage)
        for label in ("R", "Ap", "Mg", "Tc"):
            source = next(item for item in controller._project["data_sources"] if item["id"] == ids[label])
            source["include_in_report_refresh"] = False
        return ids

    def set_steps_action(self, query_id: str, steps: list[dict]):
        return lambda dialog: self.set_steps(dialog, query_id, steps)

    def refresh_dependents(self, controller: StudioController, dialog: TransformDataDialog, changed_id: str) -> None:
        """Re-read the staged queries that read the changed one, as the editor does after a Done."""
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

    def check_expected_and_reopened(self, controller: StudioController, ids: dict[str, str],
                                    expected: dict[str, list[int]], name: str) -> None:
        for label, want in expected.items():
            self.assertEqual(self.values(controller, ids[label]), want, f"committed {label}")
        for label in ("R", "Ap", "Mg", "Tc"):
            source = next(item for item in controller._project["data_sources"] if item["id"] == ids[label])
            self.assertFalse(source.get("include_in_report_refresh", True), f"{label} must stay excluded")
        reopened = self.save_and_reopen(controller, name)
        for label, want in expected.items():
            self.assertEqual(self.values(reopened, ids[label]), want, f"reopened {label}")

    FAULT1_EXPECTED = {"a": [2], "R": [2], "Ap": [2, 2, 3, 4, 5], "Mg": [2], "Tc": [2], "b": [1, 2, 3, 4, 5]}

    def test_parent_steps_added_after_parameter_change_recompute_excluded_dependents(self) -> None:
        controller = self.controller()
        ids = self.make_steps_dependents(controller)
        self.assertTrue(self.run_session(controller, self.then(
            self.set_n("1"),
            self.parent_step(ids["a"], [FILTER_BY_N, self.LESS_THAN_3]),
        )), controller.statusMessage)
        self.check_expected_and_reopened(controller, ids, self.FAULT1_EXPECTED, "fault-f1-forward.npa")

    def test_parent_steps_added_before_parameter_change_recompute_excluded_dependents(self) -> None:
        controller = self.controller()
        ids = self.make_steps_dependents(controller)
        self.assertTrue(self.run_session(controller, self.then(
            self.parent_step(ids["a"], [FILTER_BY_N, self.LESS_THAN_3]),
            self.set_n("1"),
        )), controller.statusMessage)
        self.check_expected_and_reopened(controller, ids, self.FAULT1_EXPECTED, "fault-f1-reversed.npa")

    # ---- review F2: a script edit of a parent reaches its excluded dependents ----

    def make_script_parent_dependents(self, controller: StudioController) -> dict[str, str]:
        """Lk = script 1,2,3; b = CSV 1..4. Excluded dependents of Lk: R (reference), R2 (reference of R), Ap (append of Lk
        and b), Mg (left outer merge of Lk and b), Tc (calculated table on Lk). I is an included reference of Lk."""
        self.assertTrue(controller.create_query_from_script("Lk", numbers_script("1, 2, 3")), controller.statusMessage)
        lk_id = self.source_id(controller, "Lk")
        self.import_csv(controller, self.write_csv("b.csv", "A\n1\n2\n3\n4\n"))
        b_id = self.source_id(controller, "b")

        def saved(name: str, sources: list[str], candidate, definition: dict) -> str:
            self.assertTrue(controller._create_saved_query(
                name, sources, candidate, definition, {"A": "decimal_number"},
            ), controller.statusMessage)
            return self.source_id(controller, name)

        ids = {"Lk": lk_id, "b": b_id}
        ids["R"] = saved("R", [lk_id], controller._loaded_candidates[lk_id],
                         {"operation": "reference", "source_ids": [lk_id]})
        ids["R2"] = saved("R2", [ids["R"]], controller._loaded_candidates[ids["R"]],
                          {"operation": "reference", "source_ids": [ids["R"]]})
        ids["I"] = saved("I", [lk_id], controller._loaded_candidates[lk_id],
                         {"operation": "reference", "source_ids": [lk_id]})
        ids["Ap"] = saved("Ap", [lk_id, b_id],
                          append_candidates([controller._loaded_candidates[lk_id], controller._loaded_candidates[b_id]]),
                          {"operation": "append", "source_ids": [lk_id, b_id]})
        ids["Mg"] = saved("Mg", [lk_id, b_id], merge_candidates(
            controller._loaded_candidates[lk_id], controller._loaded_candidates[b_id],
            left_keys=["A"], right_keys=["A"], join_kind="left_outer", right_name="b",
        ), {"operation": "merge", "source_ids": [lk_id, b_id], "left_keys": ["A"], "right_keys": ["A"],
            "join_kind": "left_outer", "right_name": "b"})
        self.assertTrue(self.create_calculated_table(controller, lk_id, "A", "Tc"), controller.statusMessage)
        ids["Tc"] = self.source_id(controller, "Tc")
        for label in ("R", "R2", "Ap", "Mg", "Tc"):
            source = next(item for item in controller._project["data_sources"] if item["id"] == ids[label])
            source["include_in_report_refresh"] = False
        return ids

    def edit_script_action(self, controller: StudioController, ids: dict[str, str], new_script: str):
        """Advanced Editor Done for the script query Lk: the staged state takes the new script, as the editor leaves it."""

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            state = dialog._query_states[ids["Lk"]]
            state["m_script"] = new_script
            state["source_record"]["m_script"] = new_script
            state["is_script_changed"] = True
            candidate = evaluate_m_query(new_script, ids["Lk"], str(state["name"]))
            candidate.set_source_identity(ids["Lk"])
            state["source_candidate"] = candidate
            state["source_column_types"] = source_column_types(candidate)
            state["preview_candidate"] = apply_transformations(
                candidate, validate_steps(state["steps"]),
                parameters=dialog._parameter_values(), initial_types=dict(state["source_column_types"]),
            )
            if dialog._active_query_id == ids["Lk"]:
                dialog._source_candidate = candidate
                dialog._preview_candidate = state["preview_candidate"]
            for parent_id in (ids["Lk"], ids["R"], ids["R2"]):
                self.refresh_dependents(controller, dialog, parent_id)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        return action

    def check_script_expected_and_reopened(self, controller: StudioController, ids: dict[str, str],
                                          expected: dict[str, list[int]], name: str) -> None:
        for label, want in expected.items():
            self.assertEqual(self.values(controller, ids[label]), want, f"committed {label}")
        reopened = self.save_and_reopen(controller, name)
        for label, want in expected.items():
            self.assertEqual(self.values(reopened, ids[label]), want, f"reopened {label}")

    def test_script_edit_of_a_parent_recomputes_excluded_dependents_of_every_kind(self) -> None:
        controller = self.controller()
        ids = self.make_script_parent_dependents(controller)
        self.assertTrue(self.run_session(controller, self.edit_script_action(controller, ids, numbers_script("7, 8"))),
                        controller.statusMessage)
        self.check_script_expected_and_reopened(controller, ids, {
            "Lk": [7, 8], "R": [7, 8], "R2": [7, 8], "I": [7, 8], "Ap": [7, 8, 1, 2, 3, 4], "Mg": [7, 8], "Tc": [7, 8],
        }, "fault-f2-script.npa")

    def test_unchanged_script_keeps_excluded_dependents_as_they_were(self) -> None:
        controller = self.controller()
        ids = self.make_script_parent_dependents(controller)
        self.assertTrue(self.run_session(controller, self.edit_script_action(controller, ids, numbers_script("1, 2, 3"))),
                        controller.statusMessage)
        self.check_script_expected_and_reopened(controller, ids, {
            "Lk": [1, 2, 3], "R": [1, 2, 3], "R2": [1, 2, 3], "I": [1, 2, 3], "Ap": [1, 2, 3, 1, 2, 3, 4],
            "Mg": [1, 2, 3], "Tc": [1, 2, 3],
        }, "fault-f2-unchanged.npa")

    # ---- review G1: two sessions; an excluded dependent's saved input follows the parent's edit ----

    def make_g1_dependents(self, controller: StudioController) -> dict[str, str]:
        """a = CSV 1..5 with no steps; b = CSV 100. Excluded and without steps: X (reference of a), X2 (reference of X),
        Ap (append of a and b), Mg (left outer merge of a and b), Tc (calculated table on a). K (reference of b) is
        excluded too and no edit reaches it."""
        self.import_csv(controller, self.write_csv("a.csv", "A\n1\n2\n3\n4\n5\n"))
        a_id = self.source_id(controller, "a")
        self.import_csv(controller, self.write_csv("b.csv", "A\n100\n"))
        b_id = self.source_id(controller, "b")

        def saved(name: str, sources: list[str], candidate, definition: dict) -> str:
            self.assertTrue(controller._create_saved_query(
                name, sources, candidate, definition, {"A": "decimal_number"},
            ), controller.statusMessage)
            return self.source_id(controller, name)

        ids = {"a": a_id, "b": b_id}
        ids["X"] = saved("X", [a_id], controller._loaded_candidates[a_id],
                         {"operation": "reference", "source_ids": [a_id]})
        ids["X2"] = saved("X2", [ids["X"]], controller._loaded_candidates[ids["X"]],
                          {"operation": "reference", "source_ids": [ids["X"]]})
        ids["Ap"] = saved("Ap", [a_id, b_id],
                          append_candidates([controller._loaded_candidates[a_id], controller._loaded_candidates[b_id]]),
                          {"operation": "append", "source_ids": [a_id, b_id]})
        ids["Mg"] = saved("Mg", [a_id, b_id], merge_candidates(
            controller._loaded_candidates[a_id], controller._loaded_candidates[b_id],
            left_keys=["A"], right_keys=["A"], join_kind="left_outer", right_name="b",
        ), {"operation": "merge", "source_ids": [a_id, b_id], "left_keys": ["A"], "right_keys": ["A"],
            "join_kind": "left_outer", "right_name": "b"})
        self.assertTrue(self.create_calculated_table(controller, a_id, "A", "Tc"), controller.statusMessage)
        ids["Tc"] = self.source_id(controller, "Tc")
        ids["K"] = saved("K", [b_id], controller._loaded_candidates[b_id],
                         {"operation": "reference", "source_ids": [b_id]})
        for label in ("X", "X2", "Ap", "Mg", "Tc", "K"):
            source = next(item for item in controller._project["data_sources"] if item["id"] == ids[label])
            source["include_in_report_refresh"] = False
        return ids

    def editor_input_rows(self, dialog: TransformDataDialog, query_id: str) -> list[int]:
        """Select a query in the session as the user does, and read the rows its editor shows as input."""
        dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
        return [int(Decimal(str(row["A"]))) for row in dialog._source_candidate.rows]

    def check_g1(self, controller: StudioController, ids: dict[str, str],
                 expected: dict[str, list[int]], name: str) -> None:
        for label, want in expected.items():
            self.assertEqual(self.values(controller, ids[label]), want, f"committed {label}")
        reopened = self.save_and_reopen(controller, name)
        for label, want in expected.items():
            self.assertEqual(self.values(reopened, ids[label]), want, f"reopened {label}")

    def run_g1_second_session(self, controller: StudioController, ids: dict[str, str], label: str,
                              expected_input: list[int]) -> None:
        """Session 2: the editor's input for the kind must be the parent's current rows; then add A > 0 and Close & Apply."""
        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.assertEqual(self.editor_input_rows(dialog, ids[label]), expected_input, f"session 2 input {label}")
            self.set_steps(dialog, ids[label], [GREATER_THAN_0])
            self.assertEqual(
                [int(Decimal(str(row["A"]))) for row in dialog._preview_candidate.rows], expected_input,
                f"session 2 preview {label}",
            )
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, action), controller.statusMessage)

    def first_session_filters_a(self, ids: dict[str, str]):
        return self.then(self.parent_step(ids["a"], [self.LESS_THAN_3]))

    def test_g1_reference_recomputes_input_across_two_sessions(self) -> None:
        controller = self.controller()
        ids = self.make_g1_dependents(controller)
        self.assertTrue(self.run_session(controller, self.first_session_filters_a(ids)), controller.statusMessage)
        self.run_g1_second_session(controller, ids, "X", [1, 2])
        self.check_g1(controller, ids, {"a": [1, 2], "X": [1, 2], "b": [100]}, "g1-reference.npa")

    def test_g1_reference_of_reference_recomputes_input_across_two_sessions(self) -> None:
        controller = self.controller()
        ids = self.make_g1_dependents(controller)
        self.assertTrue(self.run_session(controller, self.first_session_filters_a(ids)), controller.statusMessage)
        self.run_g1_second_session(controller, ids, "X2", [1, 2])
        self.check_g1(controller, ids, {"X": [1, 2], "X2": [1, 2]}, "g1-ref-of-ref.npa")

    def test_g1_append_recomputes_input_across_two_sessions(self) -> None:
        controller = self.controller()
        ids = self.make_g1_dependents(controller)
        self.assertTrue(self.run_session(controller, self.first_session_filters_a(ids)), controller.statusMessage)
        self.run_g1_second_session(controller, ids, "Ap", [1, 2, 100])
        self.check_g1(controller, ids, {"Ap": [1, 2, 100]}, "g1-append.npa")

    def test_g1_merge_recomputes_input_across_two_sessions(self) -> None:
        controller = self.controller()
        ids = self.make_g1_dependents(controller)
        self.assertTrue(self.run_session(controller, self.first_session_filters_a(ids)), controller.statusMessage)
        self.run_g1_second_session(controller, ids, "Mg", [1, 2])
        self.check_g1(controller, ids, {"Mg": [1, 2]}, "g1-merge.npa")

    def test_g1_calculated_table_recomputes_input_across_two_sessions(self) -> None:
        controller = self.controller()
        ids = self.make_g1_dependents(controller)
        self.assertTrue(self.run_session(controller, self.first_session_filters_a(ids)), controller.statusMessage)
        self.run_g1_second_session(controller, ids, "Tc", [1, 2])
        self.check_g1(controller, ids, {"Tc": [1, 2]}, "g1-calc.npa")

    def test_excluded_query_not_reached_by_an_edit_keeps_its_input_across_two_sessions(self) -> None:
        controller = self.controller()
        ids = self.make_g1_dependents(controller)
        self.assertTrue(self.run_session(controller, self.first_session_filters_a(ids)), controller.statusMessage)

        def second(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.assertEqual(self.editor_input_rows(dialog, ids["K"]), [100], "session 2 input K")
            self.set_steps(dialog, ids["a"], [self.LESS_THAN_3, GREATER_THAN_0])
            self.assertEqual(self.editor_input_rows(dialog, ids["K"]), [100], "session 2 input K after a edit")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, second), controller.statusMessage)
        self.check_g1(controller, ids, {"a": [1, 2], "K": [100], "X": [1, 2], "b": [100]}, "g1-keep.npa")


if __name__ == "__main__":
    unittest.main()
