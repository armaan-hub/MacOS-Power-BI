"""S2b-2: the Advanced Editor edits an existing script query (offscreen, real dialogs, no windows, no Power BI).

The tests press Done and Close & Apply through the real controller, Transform Data dialog and Power Query editor.
Every file lives in a temporary folder; nothing here is large.
"""

from __future__ import annotations

import tempfile
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import PowerQueryMEditorDialog
from analytics_studio.query_engine import append_candidates
from analytics_studio.transformations import apply_transformations, validate_steps

ACCEPTED = QDialog.DialogCode.Accepted
REJECTED = QDialog.DialogCode.Rejected
RANDOM_SCRIPT = "let S = #table(type table [A = number], {{Number.Random()}}) in S"
TEXT_SCRIPT = 'let S = #table(type table [A = text], {{"x"}}) in S'
CSV_TEMPLATE = (
    'let\n    Source = Csv.Document(File.Contents("PATH"),[Delimiter=",", Columns=2, Encoding=65001, '
    'QuoteStyle=QuoteStyle.None]),\n'
    '    #"Promoted Headers" = Table.PromoteHeaders(Source, [PromoteAllScalars=true]),\n'
    '    #"Changed Type" = Table.TransformColumnTypes(#"Promoted Headers", {{"Count", Int64.Type}, {"Name", type text}})\n'
    'in\n    #"Changed Type"\n'
)


def numbers_script(values: str) -> str:
    rows = ", ".join("{" + value.strip() + "}" for value in values.split(","))
    return f"let S = #table(type table [A = number], {{{rows}}}) in S"


def csv_script(path: Path) -> str:
    return CSV_TEMPLATE.replace("PATH", str(path))


class S2b2ScriptEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.warned: list[str] = []
        self.queued: list = []
        self.file_answers: list[str] = []
        self.file_asked: list = []
        for target in (
            "analytics_studio.controller.QMessageBox",
            "analytics_studio.local_table_dialogs.QMessageBox",
            "analytics_studio.power_query_m.QMessageBox",
        ):
            patcher = patch(target)  # a modal message box must never block a test run
            box = patcher.start()
            box.warning.side_effect = lambda *args: self.warned.append(str(args[-1]))
            self.addCleanup(patcher.stop)
        timer_patcher = patch("analytics_studio.controller.QTimer")  # the queued editor call runs in run_session
        timer = timer_patcher.start()
        timer.singleShot.side_effect = lambda _ms, callback: self.queued.append(callback)
        self.addCleanup(timer_patcher.stop)
        chooser_patcher = patch("analytics_studio.power_query_m.QFileDialog")
        chooser = chooser_patcher.start()
        chooser.getOpenFileName.side_effect = self._answer_file_dialog
        self.addCleanup(chooser_patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _answer_file_dialog(self, *args):
        self.file_asked.append(args)
        if not self.file_answers:
            raise AssertionError("the file chooser opened when it should not")
        return self.file_answers.pop(0), ""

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

    def save_and_reopen(self, controller: StudioController, name: str) -> StudioController:
        path = self.root / name
        self.assertTrue(controller._save_to(path), controller.statusMessage)
        reopened = self.controller("reopened-" + name + ".ini")
        self.assertTrue(reopened.open_project_path(path), reopened.statusMessage)
        return reopened

    def base_query(self, controller: StudioController, name: str = "Base", values: str = "1, 2") -> str:
        self.assertTrue(controller.create_query_from_script(name, numbers_script(values)), controller.statusMessage)
        return self.source_id(controller, name)

    def run_session(
        self,
        controller: StudioController,
        query_id: str,
        *,
        entry: str = "transform",
        script: str | None = None,
        editor_edit=None,
        before_editor=None,
        after_editor=None,
        apply: bool = True,
    ) -> tuple[bool, dict]:
        """Open the Advanced Editor from an entry point, press Done, then Close & Apply (or Discard).

        ``entry`` "transform" presses the Transform window's Advanced Editor; "main" calls the main window's command.
        ``editor_edit(editor)`` may change the text or choose files; otherwise ``script`` replaces the text.
        """
        seen: dict = {}

        def editor_exec(editor):
            seen["editor"] = editor
            seen["stored_text"] = editor.editor.toPlainText()
            if editor_edit is not None:
                editor_edit(editor)
            elif script is not None:
                editor.editor.setPlainText(script)
                editor._preview_query()
            if editor.done_button.isEnabled():
                editor._accept_query()  # Done
            seen["done_message"] = editor.status_label.text()
            return ACCEPTED if editor.result() == QDialog.DialogCode.Accepted else REJECTED

        def transform_exec(dialog):
            seen["transform"] = dialog
            if before_editor is not None:
                before_editor(dialog)
            if entry == "transform":
                dialog._open_advanced_editor()
            # entry "none": no editor, only the Transform window's own actions (refreshes, switching)
            while self.queued:
                self.queued.pop(0)()
            if after_editor is not None:
                after_editor(dialog)
            if apply:
                dialog._accept_candidate()
                return ACCEPTED if dialog.result() == QDialog.DialogCode.Accepted else REJECTED
            dialog.reject()
            return REJECTED

        with patch.object(PowerQueryMEditorDialog, "exec", new=editor_exec), \
                patch.object(TransformDataDialog, "exec", new=transform_exec):
            controller._active_source_id = query_id
            if entry == "main":
                ok = controller.power_query_m_editor_dialog()
            else:
                ok = controller.transform_data_dialog()
        return ok, seen

    def refresh_query(self, dialog: TransformDataDialog, query_id: str) -> None:
        dialog._switch_query(dialog._query_order.index(query_id))
        self.assertTrue(dialog._refresh_source_preview(), dialog.error_label.text())

    def edit_and_apply(self, controller: StudioController, query_id: str, script: str, **kwargs) -> dict:
        ok, seen = self.run_session(controller, query_id, script=script, **kwargs)
        self.assertTrue(ok, f"apply refused: {controller.statusMessage} | warnings: {self.warned}")
        return seen

    def set_steps(self, dialog: TransformDataDialog, query_id: str, steps: list) -> None:
        """Give a script query its button steps, as a saved query has them (the steps run after the script)."""
        state = dialog._query_states[query_id]
        valid = validate_steps(steps)
        dialog._steps = deepcopy(valid)
        dialog._preview_candidate = apply_transformations(
            state["source_candidate"], valid, initial_types=dict(state["source_column_types"]),
        )
        dialog._save_active_query_state()
        state["original_steps"] = deepcopy(valid)

    # 1. Both entry points open the stored text; unchanged Done changes nothing and the project stays clean.
    def test_both_entry_points_open_the_stored_text_and_unchanged_done_changes_nothing(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        stored = self.record(controller, query_id)["m_script"]
        for entry in ("transform", "main"):
            with self.subTest(entry=entry):
                before = deepcopy(controller._project)
                dirty_before = controller.dirty
                ok, seen = self.run_session(controller, query_id, entry=entry)
                self.assertEqual(seen["stored_text"], stored)
                self.assertTrue(seen["editor"]._whole_query)
                self.assertEqual(seen["editor"].windowTitle(), "Advanced Editor")
                self.assertEqual(controller._project, before)
                self.assertEqual(controller.dirty, dirty_before)
                self.assertTrue(ok, controller.statusMessage)

    # 2. A value change reaches the table, a reference, an append and measures; save, reopen and Refresh agree.
    def test_value_change_reaches_table_reference_append_and_measures_after_save_reopen_and_refresh(self) -> None:
        controller = self.controller()
        alpha_id = self.base_query(controller, "Alpha", "1, 2")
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
        self.assertTrue(controller.create_measure("AlphaSum", "SUM(Alpha[A])"), controller.statusMessage)
        self.assertTrue(controller.create_measure("BothSum", "SUM(Both[A])"), controller.statusMessage)
        self.edit_and_apply(controller, alpha_id, numbers_script("5, 6, 7"))

        def check(c: StudioController) -> None:
            alpha, ref, both = (self.source_id(c, n) for n in ("Alpha", "AlphaRef", "Both"))
            self.assertEqual(self.rows(c, alpha), [{"A": 5}, {"A": 6}, {"A": 7}])
            self.assertEqual(self.rows(c, ref), [{"A": 5}, {"A": 6}, {"A": 7}])
            self.assertEqual(self.rows(c, both), [{"A": 5}, {"A": 6}, {"A": 7}, {"A": 10}])
            self.assertEqual(c._preview_measure_expression("Probe", "[AlphaSum]"), "18")
            self.assertEqual(c._preview_measure_expression("Probe", "[BothSum]"), "28")

        check(controller)
        reopened = self.save_and_reopen(controller, "value.aproj")
        check(reopened)
        reopened.refresh_all_sources()
        check(reopened)

    # 3. Change then Discard: old script, old files and old rows.
    def test_discard_keeps_old_script_and_rows(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        before = deepcopy(controller._project)
        rows_before = self.rows(controller, query_id)
        ok, _seen = self.run_session(controller, query_id, script=numbers_script("8, 9"), apply=False)
        self.assertFalse(ok)
        self.assertEqual(self.record(controller, query_id)["m_script"], before["data_sources"][-1]["m_script"])
        self.assertEqual(controller._project, before)
        self.assertEqual(self.rows(controller, query_id), rows_before)

    # 4. Add and reorder are allowed.
    def test_adding_and_reordering_columns_is_allowed(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        self.edit_and_apply(controller, query_id, "let S = #table(type table [B = number, A = number], {{3, 1}}) in S")
        self.assertEqual(self.rows(controller, query_id), [{"B": 3, "A": 1}])

    # 4b. Remove, rename and retype are refused by name; nothing changes.
    def test_removing_renaming_or_retyping_a_column_is_refused_by_name(self) -> None:
        cases = {
            "remove": ("let S = #table(type table [B = number], {{1}}) in S", "removes or renames 'A'"),
            "rename": ("let S = #table(type table [Z = number], {{1}}) in S", "removes or renames 'A'"),
            "retype": (TEXT_SCRIPT, "changes the type of 'A'"),
        }
        for label, (script, expected) in cases.items():
            with self.subTest(change=label):
                controller = self.controller(f"{label}.ini")
                query_id = self.base_query(controller)
                before = deepcopy(controller._project)
                ok, seen = self.run_session(controller, query_id, script=script, apply=False)
                self.assertIn(expected, seen["done_message"])
                self.assertFalse(ok)
                self.assertEqual(controller._project, before)

    # 5. An added column with a calculated column's or a measure's name is refused; the session stays intact.
    def test_added_column_named_like_a_calculated_column_or_measure_is_refused_and_session_stays(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        self.assertEqual(controller.save_calculated_column("Dup", "[A] * 2"), "", controller.statusMessage)
        self.assertTrue(controller.create_measure("Total", "SUM(Base[A])"), controller.statusMessage)
        before = deepcopy(controller._project)
        for script, word in (
            ("let S = #table(type table [A = number, dup = number], {{1, 2}}) in S", "Dup".casefold()),
            ("let S = #table(type table [A = number, total = number], {{1, 2}}) in S", "total"),
        ):
            with self.subTest(added=word):
                seen_states: dict = {}

                def snapshot(dialog) -> None:
                    seen_states["state"] = deepcopy(dialog._query_states[query_id]["m_script"])

                ok, seen = self.run_session(
                    controller, query_id, script=script, apply=False, after_editor=snapshot,
                )
                self.assertIn("same name as a calculated column or a measure", seen["done_message"])
                self.assertEqual(controller._project, before)
                self.assertEqual(seen_states["state"], seen["stored_text"])
                self.assertFalse(seen["transform"]._query_states[query_id].get("is_script_changed"))
        # the session is intact: a clean Close & Apply still works
        self.assertTrue(self.run_session(controller, query_id, editor_edit=lambda e: None)[0])

    # 6. A sort step on top survives the edit.
    def test_sort_step_on_top_survives_the_edit(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        sort_steps = [{"op": "sort_rows", "column": "A", "direction": "asc"}]
        before_editor = lambda dialog: self.set_steps(dialog, query_id, sort_steps)  # noqa: E731
        self.edit_and_apply(controller, query_id, numbers_script("3, 1, 2"), before_editor=before_editor)
        self.assertEqual(self.rows(controller, query_id), [{"A": 1}, {"A": 2}, {"A": 3}])
        self.assertEqual(self.record(controller, query_id).get("transform_steps"), sort_steps)

    # 6b. A step the new script breaks refuses the edit.
    def test_step_that_the_new_script_breaks_refuses_the_edit(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        sort_steps = [{"op": "sort_rows", "column": "A", "direction": "asc"}]
        before = deepcopy(controller._project)
        ok, seen = self.run_session(
            controller, query_id, script="let S = #table(type table [B = number], {{1}}) in S",
            before_editor=lambda dialog: self.set_steps(dialog, query_id, sort_steps), apply=False,
        )
        self.assertIn("cannot run on the new script", seen["done_message"])
        self.assertEqual(controller._project, before)

    # 7. Identical output with new text is stored.
    def test_identical_output_with_new_text_is_stored(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        refactored = "let\n    S = #table(type table [A = number], {{1}, {2}})\nin\n    S"
        self.edit_and_apply(controller, query_id, refactored)
        controller = self.save_and_reopen(controller, "identical.aproj")
        self.assertEqual(self.record(controller, self.source_id(controller, "Base"))["m_script"], refactored)
        self.assertEqual(self.rows(controller, self.source_id(controller, "Base")), [{"A": 1}, {"A": 2}])

    # 8. A renamed query keeps its saved name for its script; the new rows are committed.
    def test_renamed_query_evaluates_with_its_saved_name_and_commits(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)

        def rename(dialog) -> None:
            dialog.query_name_edit.setText("Renamed")
            dialog._save_active_query_state()

        self.edit_and_apply(controller, query_id, numbers_script("5, 6"), before_editor=rename)
        self.assertEqual(self.rows(controller, query_id), [{"A": 5}, {"A": 6}])
        self.assertEqual(self.record(controller, query_id).get("query_name"), "Renamed")

    # 9. Number.Random: the editor's rows are the rows that commit.
    def test_number_random_script_commits_the_rows_the_session_shows(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Rand", RANDOM_SCRIPT), controller.statusMessage)
        query_id = self.source_id(controller, "Rand")
        new_script = "let S = #table(type table [A = number], {{Number.Random()}, {Number.Random()}}) in S"
        seen = self.edit_and_apply(controller, query_id, new_script)
        shown = seen["transform"]._query_states[query_id]["source_candidate"].rows
        self.assertEqual(len(self.rows(controller, query_id)), 2)
        self.assertEqual([dict(row) for row in shown], self.rows(controller, query_id))
        self.assertEqual(self.record(controller, query_id)["m_script"], new_script)

    # 10. Duplicate, then edit the copy: the original stays as it was.
    def test_duplicate_then_edit_the_copy_leaves_the_original_alone(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        original_script = self.record(controller, query_id)["m_script"]
        original_rows = self.rows(controller, query_id)
        copy_ids: list[str] = []

        def duplicate(dialog) -> None:
            dialog._duplicate_selected_query()
            copy_ids.append(dialog._active_query_id)

        ok, seen = self.run_session(
            controller, query_id, script=numbers_script("7, 8"), before_editor=duplicate,
        )
        self.assertTrue(ok, controller.statusMessage)
        copy = self.record(controller, copy_ids[0])
        self.assertEqual(copy["m_script"], numbers_script("7, 8"))
        self.assertEqual(self.record(controller, query_id)["m_script"], original_script)
        self.assertEqual(self.rows(controller, query_id), original_rows)

    # 10b. Edit, then duplicate: the copy takes the edited script.
    def test_edit_then_duplicate_copies_the_edited_script(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        ok, seen = self.run_session(
            controller, query_id, script=numbers_script("4, 5"),
            after_editor=lambda dialog: dialog._duplicate_selected_query(),
        )
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.record(controller, query_id)["m_script"], numbers_script("4, 5"))
        copies = [
            item for item in controller._project["data_sources"]
            if item.get("kind") == "m_query" and str(item["id"]) != query_id
        ]
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0]["m_script"], numbers_script("4, 5"))

    # 11. Switch to another query and back before Close & Apply, then Refresh: the new rows show.
    def test_switching_queries_and_refresh_keep_the_new_rows(self) -> None:
        controller = self.controller()
        query_id = self.base_query(controller)
        self.assertTrue(controller.create_query_from_script("Other", TEXT_SCRIPT), controller.statusMessage)
        other_id = self.source_id(controller, "Other")
        controller._active_source_id = query_id
        seen_rows: dict = {}

        def switch_and_refresh(dialog) -> None:
            dialog._switch_query(dialog._query_order.index(other_id))
            dialog._switch_query(dialog._query_order.index(query_id))
            self.assertTrue(dialog._refresh_source_preview(), dialog.error_label.text())
            seen_rows["preview"] = [dict(row) for row in dialog._query_states[query_id]["preview_candidate"].rows]

        self.edit_and_apply(controller, query_id, numbers_script("5, 6"), after_editor=switch_and_refresh)
        self.assertEqual(seen_rows["preview"], [{"A": 5}, {"A": 6}])
        self.assertEqual(self.rows(controller, query_id), [{"A": 5}, {"A": 6}])

    # 12. A query that reads two parents, when the other parent has pending changes: refused at Done.
    def test_both_parents_with_pending_changes_are_refused_at_done(self) -> None:
        controller = self.controller()
        alpha_id = self.base_query(controller, "Alpha", "1, 2")
        self.assertTrue(controller.create_query_from_script("Beta", numbers_script("10")), controller.statusMessage)
        beta_id = self.source_id(controller, "Beta")
        combined = append_candidates([controller._loaded_candidates[alpha_id], controller._loaded_candidates[beta_id]])
        self.assertTrue(controller._create_saved_query(
            "Both", [alpha_id, beta_id], combined,
            {"operation": "append", "source_ids": [alpha_id, beta_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        before = deepcopy(controller._project)

        def make_beta_pending(dialog) -> None:
            dialog._query_states[beta_id]["is_script_changed"] = True

        ok, seen = self.run_session(
            controller, alpha_id, script=numbers_script("5, 6"), before_editor=make_beta_pending, apply=False,
        )
        self.assertEqual(seen["done_message"], "Apply the other changes first, then edit this script.")
        self.assertEqual(controller._project, before)

    # 13. File query: the editor opens without asking for the file; Change file, save, reopen and Refresh read it.
    def test_file_query_opens_without_asking_and_change_file_is_applied_after_reopen_and_refresh(self) -> None:
        first = self.root / "first.csv"
        second = self.root / "second.csv"
        first.write_bytes(b"Count,Name\n3,Anna\n12,Bo\n")
        second.write_bytes(b"Count,Name\n7,Cy\n")
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script(
            "Files", csv_script(first), files={str(first): str(first)},
        ), controller.statusMessage)
        query_id = self.source_id(controller, "Files")
        ok, seen = self.run_session(controller, query_id)
        self.assertEqual(self.file_asked, [])
        self.assertEqual(seen["editor"].done_button.isEnabled(), True)
        self.assertEqual(self.rows(controller, query_id)[0]["Name"], "Anna")

        self.file_answers.append(str(second))
        self.edit_and_apply(controller, query_id, csv_script(first), editor_edit=lambda e: e._choose_query_file())
        stored = self.record(controller, query_id)["files"]
        self.assertEqual(stored, [{"script_path": str(first), "path": str(second.resolve())}])

        def check(c: StudioController) -> None:
            self.assertEqual([row["Name"] for row in self.rows(c, self.source_id(c, "Files"))], ["Cy"])

        check(controller)
        reopened = self.save_and_reopen(controller, "files.aproj")
        check(reopened)
        reopened.refresh_all_sources()
        check(reopened)

    def test_refused_file_keeps_done_disabled(self) -> None:
        first = self.root / "first.csv"
        bad = self.root / "bad.xlsx"
        first.write_bytes(b"Count,Name\n3,Anna\n")
        bad.write_bytes(b"not a csv")
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script(
            "Files", csv_script(first), files={str(first): str(first)},
        ), controller.statusMessage)
        query_id = self.source_id(controller, "Files")
        before = deepcopy(controller._project)
        self.file_answers.append(str(bad))

        def choose_bad(editor) -> None:
            editor._choose_query_file()
            self.assertFalse(editor.done_button.isEnabled())

        ok, seen = self.run_session(controller, query_id, editor_edit=choose_bad, apply=False)
        self.assertFalse(ok)
        self.assertEqual(controller._project, before)

    def test_script_reading_a_new_path_asks_for_it(self) -> None:
        first = self.root / "first.csv"
        second = self.root / "second.csv"
        first.write_bytes(b"Count,Name\n3,Anna\n")
        second.write_bytes(b"Count,Name\n9,Di\n")
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script(
            "Files", csv_script(first), files={str(first): str(first)},
        ), controller.statusMessage)
        query_id = self.source_id(controller, "Files")
        self.file_answers.append(str(second))

        def point_at_second(editor) -> None:
            editor.editor.setPlainText(csv_script(second))
            editor._preview_query()
            self.assertFalse(editor.done_button.isEnabled())
            self.assertEqual(editor._file_script_path, str(second))
            self.assertTrue(editor.choose_file_button.isVisibleTo(editor))
            editor._choose_query_file()

        self.edit_and_apply(controller, query_id, csv_script(second), editor_edit=point_at_second)
        self.assertEqual(self.record(controller, query_id)["files"], [{"script_path": str(second), "path": str(second.resolve())}])
        self.assertEqual([row["Name"] for row in self.rows(controller, query_id)], ["Di"])

    def test_path_no_longer_read_is_removed_from_files(self) -> None:
        first = self.root / "first.csv"
        first.write_bytes(b"Count,Name\n3,Anna\n")
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script(
            "Files", csv_script(first), files={str(first): str(first)},
        ), controller.statusMessage)
        query_id = self.source_id(controller, "Files")
        same_columns = "let S = #table(type table [Count = Int64.Type, Name = text], {{3, \"Anna\"}}) in S"
        self.edit_and_apply(controller, query_id, same_columns)
        self.assertNotIn("files", self.record(controller, query_id))
        self.assertEqual([row["Name"] for row in self.rows(controller, query_id)], ["Anna"])

    def test_files_only_change_is_applied_and_closing_without_apply_asks(self) -> None:
        first = self.root / "first.csv"
        second = self.root / "second.csv"
        first.write_bytes(b"Count,Name\n3,Anna\n")
        second.write_bytes(b"Count,Name\n7,Cy\n")
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script(
            "Files", csv_script(first), files={str(first): str(first)},
        ), controller.statusMessage)
        query_id = self.source_id(controller, "Files")
        asked: list = []

        def close_asks(dialog) -> None:
            self.assertTrue(dialog.has_pending_changes())
            with patch.object(TransformDataDialog, "_ask_pending_changes", new=lambda d: asked.append(1) or "cancel"):
                self.assertFalse(dialog.request_close())
            self.assertEqual(asked, [1])

        self.file_answers.append(str(second))
        before = deepcopy(controller._project)
        ok, _seen = self.run_session(
            controller, query_id, editor_edit=lambda e: e._choose_query_file(),
            after_editor=close_asks, apply=False,
        )
        self.assertFalse(ok)
        self.assertEqual(controller._project, before)

        self.file_answers.append(str(second))
        self.edit_and_apply(controller, query_id, csv_script(first), editor_edit=lambda e: e._choose_query_file())
        self.assertEqual([row["Name"] for row in self.rows(controller, query_id)], ["Cy"])


    # 14. Refresh the other parent of an append after a script edit on the first parent: the session survives.
    def test_refresh_other_parent_of_append_after_script_edit_keeps_the_session(self) -> None:
        controller = self.controller()
        alpha_id, beta_id, both_id = self.append_setup(controller)
        ok, _seen = self.run_session(
            controller, alpha_id, script=numbers_script("5, 6, 7"),
            after_editor=lambda d: self.refresh_query(d, beta_id),
        )
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.rows(controller, both_id), [{"A": 5}, {"A": 6}, {"A": 7}, {"A": 10}])

    # 15. Refresh the append itself after a script edit on one of its parents: the session survives.
    def test_refresh_append_after_script_edit_keeps_the_session(self) -> None:
        controller = self.controller()
        alpha_id, beta_id, both_id = self.append_setup(controller)
        ok, _seen = self.run_session(
            controller, alpha_id, script=numbers_script("5, 6, 7"),
            after_editor=lambda d: self.refresh_query(d, both_id),
        )
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.rows(controller, both_id), [{"A": 5}, {"A": 6}, {"A": 7}, {"A": 10}])

    # 16. Refresh both parents and the append with no script edit: Close & Apply still works.
    def test_refreshing_both_parents_and_the_append_without_an_edit_applies(self) -> None:
        controller = self.controller()
        alpha_id, beta_id, both_id = self.append_setup(controller)
        ok, _seen = self.run_session(
            controller, alpha_id, entry="none",
            after_editor=None,
            before_editor=lambda d: [self.refresh_query(d, q) for q in (alpha_id, beta_id, both_id)],
        )
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.rows(controller, both_id), [{"A": 1}, {"A": 2}, {"A": 10}])

    def append_setup(self, controller: StudioController) -> tuple[str, str, str]:
        alpha_id = self.base_query(controller, "Alpha", "1, 2")
        self.assertTrue(controller.create_query_from_script("Beta", numbers_script("10")), controller.statusMessage)
        beta_id = self.source_id(controller, "Beta")
        combined = append_candidates([controller._loaded_candidates[alpha_id], controller._loaded_candidates[beta_id]])
        self.assertTrue(controller._create_saved_query(
            "Both", [alpha_id, beta_id], combined,
            {"operation": "append", "source_ids": [alpha_id, beta_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        return alpha_id, beta_id, self.source_id(controller, "Both")

    # 17. A script edit that duplicates the one side of a relationship (a reference) is refused at Done, session intact.
    def test_script_edit_that_duplicates_a_relationship_key_is_refused_at_done(self) -> None:
        controller = self.controller()
        alpha_id = self.base_query(controller, "Alpha", "1, 2")
        self.assertTrue(controller._create_saved_query(
            "AlphaRef", [alpha_id], controller._loaded_candidates[alpha_id],
            {"operation": "reference", "source_ids": [alpha_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        ref_id = self.source_id(controller, "AlphaRef")
        self.assertTrue(controller.create_query_from_script("Other", numbers_script("1, 2")), controller.statusMessage)
        other_id = self.source_id(controller, "Other")
        relationship = controller._validate_relationship_candidate([{
            "relationship_version": 1, "id": "ref-other",
            "from": "AlphaRef[A]", "to": "Other[A]",
            "from_table_id": ref_id, "from_column": "A",
            "to_table_id": other_id, "to_column": "A",
            "cardinality": "one_to_many", "cross_filter_direction": "single", "is_active": True,
        }])
        controller._project["model"]["relationships"] = relationship
        before = deepcopy(controller._project)
        ok, seen = self.run_session(controller, alpha_id, script=numbers_script("1, 1"), apply=False)
        self.assertIn("no longer has unique values", seen["done_message"])
        self.assertEqual(controller._project, before)

    # 18. A script edit that makes a marked date table's dates repeat is refused at Done, session intact.
    def test_script_edit_that_repeats_a_marked_date_table_date_is_refused_at_done(self) -> None:
        controller = self.controller()
        dates = "let S = #table(type table [A = date], {{#date(2020, 1, 1)}, {#date(2020, 1, 2)}}) in S"
        self.assertTrue(controller.create_query_from_script("Days", dates), controller.statusMessage)
        days_id = self.source_id(controller, "Days")
        self.assertTrue(controller._create_saved_query(
            "DaysRef", [days_id], controller._loaded_candidates[days_id],
            {"operation": "reference", "source_ids": [days_id]}, {"A": "date"},
        ), controller.statusMessage)
        ref_id = self.source_id(controller, "DaysRef")
        table = next(t for t in controller._project["model"]["tables"] if t.get("source_id") == ref_id)
        table["date_column"] = "A"
        before = deepcopy(controller._project)
        repeated = "let S = #table(type table [A = date], {{#date(2020, 1, 1)}, {#date(2020, 1, 1)}}) in S"
        ok, seen = self.run_session(controller, days_id, script=repeated, apply=False)
        self.assertIn("duplicate dates", seen["done_message"])
        self.assertEqual(controller._project, before)

    # 19. A script edit that adds a column to an append's parent is refused at Done: the append needs the same columns.
    def test_adding_a_column_to_an_append_parent_is_no_longer_refused(self) -> None:
        # UX4.2 DT-014: an append of tables with different columns is valid (Table.Combine keeps every column, null where a table has none;
        # from docs, not measured), so the script that adds column B to one parent is accepted; it was refused with "An append needs
        # the same columns in the same order."
        controller = self.controller()
        alpha_id, beta_id, both_id = self.append_setup(controller)
        before = deepcopy(controller._project)
        ok, seen = self.run_session(
            controller, alpha_id, script="let S = #table(type table [A = number, B = number], {{1, 2}}) in S",
            apply=False,
        )
        self.assertEqual(seen["done_message"], "✓ The query returns a table.")
        self.assertEqual(controller._project, before)  # apply=False: nothing is staged

    # 20. Two CSV parents of an append, refreshed after their files change on disk, with no script edit: applies.
    def test_refreshing_both_file_parents_of_an_append_after_file_changes_applies(self) -> None:
        first = self.root / "fa.csv"
        second = self.root / "fb.csv"
        first.write_bytes(b"A\n1\n")
        second.write_bytes(b"A\n10\n")

        def one_column_csv(path: Path) -> str:
            return ('let S = Csv.Document(File.Contents("%s"),[Delimiter=",", Columns=1]), '
                    'P = Table.PromoteHeaders(S,[PromoteAllScalars=true]), '
                    'C = Table.TransformColumnTypes(P,{{"A", type number}}) in C') % path

        controller = self.controller()
        self.assertTrue(controller.create_query_from_script(
            "Alpha", one_column_csv(first), files={str(first): str(first)}), controller.statusMessage)
        alpha_id = self.source_id(controller, "Alpha")
        self.assertTrue(controller.create_query_from_script(
            "Beta", one_column_csv(second), files={str(second): str(second)}), controller.statusMessage)
        beta_id = self.source_id(controller, "Beta")
        combined = append_candidates([controller._loaded_candidates[alpha_id], controller._loaded_candidates[beta_id]])
        self.assertTrue(controller._create_saved_query(
            "Both", [alpha_id, beta_id], combined,
            {"operation": "append", "source_ids": [alpha_id, beta_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        both_id = self.source_id(controller, "Both")
        first.write_bytes(b"A\n2\n")
        second.write_bytes(b"A\n20\n")
        ok, _seen = self.run_session(
            controller, alpha_id, entry="none",
            before_editor=lambda d: (self.refresh_query(d, alpha_id), self.refresh_query(d, beta_id)),
        )
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.rows(controller, both_id), [{"A": 2}, {"A": 20}])

    # 21. Other parents of an append are not re-read: Beta keeps the rows the session holds.
    def append_with_beta(self, beta_kind: str) -> tuple[StudioController, str, str, str, list]:
        controller = self.controller(f"{beta_kind}.ini")
        alpha_id = self.base_query(controller, "Alpha", "1, 2")
        if beta_kind == "random":
            self.assertTrue(controller.create_query_from_script("Beta", RANDOM_SCRIPT), controller.statusMessage)
            beta_id = self.source_id(controller, "Beta")
        elif beta_kind == "reference":
            self.assertTrue(controller.create_query_from_script("Rand", RANDOM_SCRIPT), controller.statusMessage)
            rand_id = self.source_id(controller, "Rand")
            self.assertTrue(controller._create_saved_query(
                "Beta", [rand_id], controller._loaded_candidates[rand_id],
                {"operation": "reference", "source_ids": [rand_id]}, {"A": "decimal_number"},
            ), controller.statusMessage)
            beta_id = self.source_id(controller, "Beta")
        else:  # "csv" or "missing": a one-column CSV file query
            path = self.root / f"{beta_kind}.csv"
            path.write_bytes(b"A\n10\n")
            script = ('let S = Csv.Document(File.Contents("%s"),[Delimiter=",", Columns=1]), '
                      'P = Table.PromoteHeaders(S,[PromoteAllScalars=true]), '
                      'C = Table.TransformColumnTypes(P,{{"A", type number}}) in C') % path
            self.assertTrue(controller.create_query_from_script("Beta", script, files={str(path): str(path)}),
                            controller.statusMessage)
            beta_id = self.source_id(controller, "Beta")
        combined = append_candidates([controller._loaded_candidates[alpha_id], controller._loaded_candidates[beta_id]])
        self.assertTrue(controller._create_saved_query(
            "Both", [alpha_id, beta_id], combined,
            {"operation": "append", "source_ids": [alpha_id, beta_id]}, {"A": "decimal_number"},
        ), controller.statusMessage)
        both_id = self.source_id(controller, "Both")
        if beta_kind == "missing":
            (self.root / "missing.csv").unlink()
        return controller, alpha_id, beta_id, both_id, self.rows(controller, beta_id)

    def test_append_other_parent_random_keeps_its_rows_after_an_edit_on_the_other_parent(self) -> None:
        controller, alpha_id, beta_id, both_id, beta_before = self.append_with_beta("random")
        ok, _seen = self.run_session(controller, alpha_id, script=numbers_script("5, 6"))
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.rows(controller, beta_id), beta_before)
        self.assertEqual(self.rows(controller, both_id), [{"A": 5}, {"A": 6}] + beta_before)

    def test_append_other_parent_reference_applies_after_an_edit_on_the_other_parent(self) -> None:
        controller, alpha_id, beta_id, both_id, beta_before = self.append_with_beta("reference")
        ok, _seen = self.run_session(controller, alpha_id, script=numbers_script("5, 6"))
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.rows(controller, beta_id), beta_before)
        self.assertEqual(self.rows(controller, both_id), [{"A": 5}, {"A": 6}] + beta_before)

    def test_append_other_parent_csv_changed_on_disk_is_not_re_read_by_an_edit(self) -> None:
        controller, alpha_id, beta_id, both_id, beta_before = self.append_with_beta("csv")
        (self.root / "csv.csv").write_bytes(b"A\n99\n")
        ok, _seen = self.run_session(controller, alpha_id, script=numbers_script("5, 6"))
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.rows(controller, beta_id), beta_before)
        self.assertEqual(self.rows(controller, both_id), [{"A": 5}, {"A": 6}] + beta_before)

    def test_append_other_parent_with_missing_file_lets_the_edit_apply(self) -> None:
        controller, alpha_id, beta_id, both_id, beta_before = self.append_with_beta("missing")
        ok, seen = self.run_session(controller, alpha_id, script=numbers_script("5, 6"))
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(seen["done_message"], "✓ The query returns a table.")  # Done was not refused
        self.assertEqual(self.rows(controller, alpha_id), [{"A": 5}, {"A": 6}])
        self.assertEqual(self.rows(controller, beta_id), beta_before)
        self.assertEqual(self.rows(controller, both_id), [{"A": 5}, {"A": 6}] + beta_before)

    def test_refresh_preview_of_the_edited_parent_without_an_edit_leaves_the_other_parent(self) -> None:
        controller, alpha_id, beta_id, both_id, beta_before = self.append_with_beta("random")
        ok, _seen = self.run_session(
            controller, alpha_id, entry="none",
            before_editor=lambda d: self.refresh_query(d, alpha_id),
        )
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(self.rows(controller, beta_id), beta_before)


if __name__ == "__main__":
    unittest.main()
