"""PREVIEW2: a stale-preview note for saved references, appends and merges (read only; no UI, no Power BI).

The note only reads state. Each case runs through the real TransformDataDialog session and Close & Apply, and checks
that the note, has_pending_changes() and the committed rows match the rules. Tiny in-memory tables only.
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
from analytics_studio.local_table_dialogs import ManageQueryParametersDialog, TransformDataDialog
from analytics_studio.transformations import apply_transformations

MIN_PARAMETER = {"name": "Min", "type": "whole_number", "current_value": "3"}
FILTER_BY_MIN = {"op": "filter_rows", "column": "A", "operator": "greater_than", "parameter": "Min"}
LESS_THAN_5 = {"op": "filter_rows", "column": "A", "operator": "less_than", "value": "5"}
NOTE_FOR_P = "This preview has not been updated for changes to 'P'. It may differ from what Close & Apply stores."


def numbers_script(values: str) -> str:
    rows = ", ".join("{" + value.strip() + "}" for value in values.split(","))
    return f"let S = #table(type table [A = number], {{{rows}}}) in S"


class Preview2NoteTests(unittest.TestCase):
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

    # ---- fixture helpers (same style as tests/test_param2_session.py) ----

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def source_id(self, controller: StudioController, name: str) -> str:
        return next(
            str(item["id"]) for item in controller._project["data_sources"]
            if str(item.get("query_name", item.get("name", ""))) == name
        )

    def rows(self, controller: StudioController, source_id: str) -> list[int]:
        return [int(Decimal(str(row["A"]))) for row in controller._loaded_candidates[source_id].rows]

    def run_session(self, controller: StudioController, action, *, expect_apply: bool = True) -> bool:
        with patch.object(TransformDataDialog, "exec", new=action):
            ok = controller.transform_data_dialog()
        if expect_apply and not ok:
            self.fail(f"apply refused: {controller.statusMessage} | dialog warnings: {self.warned}")
        return ok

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

    def parent_step(self, query_id: str, steps: list[dict]):
        return lambda dialog: self.set_steps(dialog, query_id, steps)

    def set_min(self, value: str):
        def stage(dialog: TransformDataDialog) -> None:
            self.stage_parameters(dialog, [{**MIN_PARAMETER, "current_value": value}])
        return stage

    def switch_to(self, query_id: str):
        def switch(dialog: TransformDataDialog) -> None:
            dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
        return switch

    def note_state(self, dialog: TransformDataDialog) -> tuple[bool, str]:
        note = dialog.preview_stale_note
        return note.isVisibleTo(dialog), note.text()

    def observe(self, controller: StudioController, active_id: str | None, *steps, expect_apply: bool = True) -> dict:
        """Run steps in one session, end on active_id, and record the note and pending state before Close & Apply."""
        seen: dict = {}

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            if active_id is not None:
                dialog.query_list.setCurrentRow(dialog._query_order.index(active_id))
            for step in steps:
                step(dialog)
            if active_id is not None:
                dialog.query_list.setCurrentRow(dialog._query_order.index(active_id))
            seen["note"] = self.note_state(dialog)
            seen["pending"] = dialog.has_pending_changes()
            dialog._update_preview_stale_note()
            seen["note_again"] = self.note_state(dialog)
            seen["pending_again"] = dialog.has_pending_changes()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        seen["applied"] = self.run_session(controller, action, expect_apply=expect_apply)
        return seen

    def make_tree(self, controller: StudioController) -> dict[str, str]:
        """P = numbers 1..6 filtered by Min (3) = [4, 5, 6]; R = reference of P; G = reference of R (all saved)."""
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
        r_id = self.source_id(controller, "R")
        self.assertTrue(controller._create_saved_query(
            "G", [r_id], controller._loaded_candidates[r_id],
            {"operation": "reference", "source_ids": [r_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        return {"P": p_id, "R": r_id, "G": self.source_id(controller, "G")}

    # ---- the note appears only when an ancestor's preview really changed ----

    def test_parent_step_change_shows_note_on_reference(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)
        seen = self.observe(controller, ids["R"], self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]))
        self.assertEqual(seen["note"], (True, NOTE_FOR_P))
        self.assertEqual(seen["note_again"], (True, NOTE_FOR_P))
        self.assertEqual(self.rows(controller, ids["R"]), [4])  # Close & Apply stores the new rows

    def test_add_then_remove_parent_step_has_no_note(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)
        seen = self.observe(
            controller, ids["R"],
            self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]),
            self.parent_step(ids["P"], [FILTER_BY_MIN]),
        )
        self.assertEqual(seen["note"], (False, ""))
        self.assertEqual(seen["note_again"], (False, ""))

    def test_parameter_change_then_parent_step_shows_note(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)
        seen = self.observe(
            controller, ids["R"],
            self.set_min("2"),
            self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]),
        )
        self.assertEqual(seen["note"], (True, NOTE_FOR_P))

    def test_parameter_change_alone_shows_note(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)
        seen = self.observe(controller, ids["R"], self.set_min("2"))
        self.assertEqual(seen["note"], (True, NOTE_FOR_P))

    def test_note_is_not_shown_on_the_changed_parent_itself(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)
        seen = self.observe(controller, ids["P"], self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]))
        self.assertEqual(seen["note"], (False, ""))

    def test_unchanged_reference_has_no_note_after_switching_back_and_forth(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)
        seen = self.observe(controller, ids["R"], self.switch_to(ids["P"]), self.switch_to(ids["G"]))
        self.assertEqual(seen["note"], (False, ""))

    # ---- exclusion stops the walk ----

    def test_excluded_reference_has_no_note(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)

        def untick_r(dialog: TransformDataDialog) -> None:
            dialog.query_list.setCurrentRow(dialog._query_order.index(ids["R"]))
            dialog.query_refresh_included_checkbox.setChecked(False)

        seen = self.observe(controller, ids["R"], self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]), untick_r)
        self.assertEqual(seen["note"], (False, ""))

    def test_grandchild_behind_excluded_child_has_no_note(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)

        def untick_r(dialog: TransformDataDialog) -> None:
            dialog.query_list.setCurrentRow(dialog._query_order.index(ids["R"]))
            dialog.query_refresh_included_checkbox.setChecked(False)

        seen = self.observe(controller, ids["G"], self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]), untick_r)
        self.assertEqual(seen["note"], (False, ""))

    def test_excluded_active_query_has_no_note_and_ticking_back_shows_it(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)

        def box(query_id: str, checked: bool):
            def toggle(dialog: TransformDataDialog) -> None:
                dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
                dialog.query_refresh_included_checkbox.setChecked(checked)
            return toggle

        # Each part needs its own tree: a session commits P's change, so the next session would open on it.
        seen = self.observe(controller, ids["G"], self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]),
                            box(ids["G"], False))
        self.assertEqual(seen["note"], (False, ""))
        fresh = self.controller("fresh.ini")
        fresh_ids = self.make_tree(fresh)
        seen = self.observe(fresh, fresh_ids["G"], self.parent_step(fresh_ids["P"], [FILTER_BY_MIN, LESS_THAN_5]),
                            box(fresh_ids["G"], False), box(fresh_ids["G"], True))
        self.assertEqual(seen["note"], (True, NOTE_FOR_P))

    # ---- reference of reference, new queries, broken child, Apply unchanged ----

    def test_reference_of_reference_shows_note_naming_the_changed_ancestor(self) -> None:
        # R (the direct parent) still shows its session-open rows in the session, so the walk reaches P.
        controller = self.controller()
        ids = self.make_tree(controller)
        seen = self.observe(controller, ids["G"], self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]))
        self.assertEqual(seen["note"], (True, NOTE_FOR_P))

    def test_saved_append_shows_note_when_a_parent_changed(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)
        self.assertTrue(controller._create_saved_query(
            "A", [ids["P"], ids["R"]], controller._loaded_candidates[ids["P"]],
            {"operation": "append", "source_ids": [ids["P"], ids["R"]]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        a_id = self.source_id(controller, "A")
        seen = self.observe(controller, a_id, self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]))
        self.assertEqual(seen["note"], (True, NOTE_FOR_P))
        seen = self.observe(controller, a_id)
        self.assertEqual(seen["note"], (False, ""))

    def test_new_reference_has_no_note(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)

        def new_reference(dialog: TransformDataDialog) -> None:
            dialog.query_list.setCurrentRow(dialog._query_order.index(ids["R"]))
            dialog._create_reference_query()

        seen = self.observe(
            controller, None, self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]), new_reference,
        )
        self.assertEqual(seen["note"], (False, ""))

    def test_parent_step_plus_own_step_and_broken_child_keeps_wording(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)

        def break_r(dialog: TransformDataDialog) -> None:
            dialog._query_states[ids["R"]]["preview_error"] = "Column 'Missing' was not found."

        seen = self.observe(
            controller, ids["R"],
            self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]),
            break_r,
            expect_apply=False,
        )
        self.assertEqual(seen["note"], (True, NOTE_FOR_P))

    def test_note_does_not_change_pending_changes_or_commit(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)
        seen = self.observe(controller, ids["R"], self.parent_step(ids["P"], [FILTER_BY_MIN, LESS_THAN_5]))
        self.assertTrue(seen["pending"])
        self.assertEqual(seen["pending"], seen["pending_again"])
        self.assertEqual(self.rows(controller, ids["P"]), [4])
        self.assertEqual(self.rows(controller, ids["R"]), [4])

    def test_clean_session_has_no_pending_changes_and_no_note(self) -> None:
        controller = self.controller()
        ids = self.make_tree(controller)
        seen = self.observe(controller, ids["R"])
        self.assertFalse(seen["pending"])
        self.assertEqual(seen["note"], (False, ""))
        self.assertEqual(self.rows(controller, ids["R"]), [4, 5, 6])


if __name__ == "__main__":
    unittest.main()
