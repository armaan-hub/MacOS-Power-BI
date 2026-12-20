"""Advanced Editor for a query that is one script step (B2a).

A query that is exactly one ``m_script`` step with source binding ``Source`` opens editable from the formula bar's
Advanced Editor (TransformDataDialog) and from the main window (StudioController). Its text is the stored script with
the current query name on the Source line; Done checks the text as a script and stores it as typed. Every other
shape with a script step is read only (a mixed query), and the probe name never reaches the user.
"""

from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import (
    SCRIPT_SOURCE_MESSAGE,
    SCRIPT_WITH_OTHER_STEPS_MESSAGE,
    PowerQueryMEditorDialog,
    PowerQueryMScriptError,
    m_compatibility_issues,
    script_only_query,
    script_with_source_name,
    steps_to_m_script,
)
from analytics_studio.power_query_step_names import carry_step_metadata

PROBE = "__PowerQueryMCompatibilityProbe__"
SALES = 'let\n    Source = #"Sales",\n    Kept = Table.SelectRows(Source, each [Amount] <> "2")\nin\n    Kept'
SALES_COMMENTED = (
    'let\n    // keep this comment\n    Source = #"regions"  // the old name\n,\n'
    '    Kept = Table.SelectRows(Source, each [Amount] <> "2")  /* keep */\nin\n    Kept'
)
# UX7.3: Table.ReverseRows alone is now the Reverse Rows step; wrapped in Table.Buffer it stays one m_script step (expectation change).
REGIONS = (
    'let\n    Source = #"regions",\n    Rev = Table.Buffer(Table.ReverseRows(Source)),\n'
    '    Kept = Table.SelectRows(Rev, each [Revenue] <> "20")\nin\n    Kept'
)
REGIONS_ONE_CALL = (
    'let\n    Source = #"regions",\n'
    '    Kept = Table.SelectRows(Source, each [Revenue] <> "20")\nin\n    Kept'
)
REGIONS_FILTER_12 = REGIONS_ONE_CALL.replace('"20"', '"12"')
REMOVE_REGION = {"op": "remove_column", "column": "Region"}


def script_step(text: str) -> dict:
    return {"op": "m_script", "script": text, "source_binding": "Source"}


def make_source() -> ImportCandidate:
    rows = [
        {"Region": "East", "Amount": "1"},
        {"Region": "West", "Amount": "2"},
        {"Region": "East", "Amount": "3"},
    ]
    return ImportCandidate("inline", ["Region", "Amount"], rows, {}, [])


def visible_texts(dialog: QWidget, editor_text: str = "") -> list[str]:
    """Every label, tooltip, placeholder, status, title and the editor text under ``dialog``."""
    texts = [editor_text] if editor_text else []
    for widget in [dialog, *dialog.findChildren(QWidget)]:
        for attribute in ("text", "toolTip", "placeholderText", "windowTitle"):
            getter = getattr(widget, attribute, None)
            if callable(getter):
                try:
                    value = getter()
                except TypeError:
                    continue
                if isinstance(value, str):
                    texts.append(value)
    return texts


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def editor(self, text: str = SALES, query_name: str = "Sales", **kwargs) -> PowerQueryMEditorDialog:
        dialog = PowerQueryMEditorDialog(
            make_source(), [script_step(text)], query_name, script_only=True, **kwargs
        )
        self.addCleanup(dialog.deleteLater)
        return dialog

    def transform_dialog(self, steps: list[dict], query_name: str = "Sales") -> TransformDataDialog:
        dialog = TransformDataDialog(make_source(), steps=steps, query_name=query_name)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def open_advanced(self, dialog: TransformDataDialog, action) -> PowerQueryMEditorDialog:
        """Open the Advanced Editor from the main window; ``action(editor)`` runs in place of exec."""
        captured: list[PowerQueryMEditorDialog] = []

        def run(editor: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            captured.append(editor)
            action(editor)
            return QDialog.DialogCode.Accepted if editor.result() else QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=run):
            dialog._open_advanced_editor()
        return captured[0]


class ScriptOnlyPredicateTests(_Base):
    def test_predicate_is_exactly_one_script_step_bound_to_source(self) -> None:
        self.assertTrue(script_only_query([script_step(SALES)]))
        self.assertFalse(script_only_query([script_step(SALES), REMOVE_REGION]))
        self.assertFalse(script_only_query([REMOVE_REGION]))
        self.assertFalse(script_only_query([{**script_step(SALES), "source_binding": "Other"}]))
        self.assertFalse(script_only_query([]))

    def test_script_with_a_non_reference_source_is_read_only_with_one_issue(self) -> None:
        other = 'let\n    Source = Table.FromRows({}),\n    Kept = Source\nin\n    Kept'
        issues = m_compatibility_issues([script_step(other)], query_name="Sales")
        self.assertEqual(issues, [{"step": 1, "operation": "m_script", "message": SCRIPT_SOURCE_MESSAGE}])

    def test_script_with_a_plain_reference_has_no_issue(self) -> None:
        self.assertEqual(m_compatibility_issues([script_step(SALES)], query_name="Sales"), [])

    def test_mixed_query_gives_one_issue_on_the_script(self) -> None:
        for steps in ([REMOVE_REGION, script_step(SALES)], [script_step(SALES), REMOVE_REGION]):
            issues = m_compatibility_issues(steps, query_name="Sales")
            self.assertEqual(len(issues), 1)
            self.assertEqual(issues[0]["message"], SCRIPT_WITH_OTHER_STEPS_MESSAGE)
            self.assertEqual(issues[0]["step"], [s["op"] for s in steps].index("m_script") + 1)

    def test_steps_to_m_script_refuses_a_script_that_follows_other_steps(self) -> None:
        with self.assertRaises(PowerQueryMScriptError):
            steps_to_m_script([REMOVE_REGION, script_step(SALES)], "Sales")

    def test_single_script_renders_as_typed_with_the_current_name(self) -> None:
        self.assertEqual(steps_to_m_script([script_step(SALES)], "Sales"), SALES)
        self.assertEqual(
            steps_to_m_script([script_step(SALES)], "areas"),
            SALES.replace('#"Sales"', '#"areas"', 1),
        )

    def test_script_with_source_name_changes_only_the_reference(self) -> None:
        renamed = script_with_source_name(SALES_COMMENTED, "Source", "areas")
        self.assertEqual(renamed, SALES_COMMENTED.replace('#"regions"', '#"areas"', 1))
        self.assertEqual(script_with_source_name(SALES_COMMENTED, "Source", "regions"), SALES_COMMENTED)
        no_reference = 'let\n    Source = Table.FromRows({})\nin\n    Source'
        self.assertEqual(script_with_source_name(no_reference, "Source", "areas"), no_reference)


class ScriptOnlyDialogTests(_Base):
    def test_one_script_step_opens_editable_from_both_entry_points(self) -> None:
        dialog = self.editor()
        self.assertFalse(dialog.editor.isReadOnly())
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertEqual(dialog.editor.toPlainText(), SALES)

        transform = self.transform_dialog([script_step(SALES)])
        flags: list[tuple[bool, bool]] = []

        def check(editor: PowerQueryMEditorDialog) -> None:
            flags.append((editor.editor.isReadOnly(), editor.done_button.isEnabled()))
            editor._accept_query()

        self.open_advanced(transform, check)
        self.assertEqual(flags, [(False, True)])

    def test_unchanged_done_keeps_steps_and_metadata_equal(self) -> None:
        transform = self.transform_dialog([script_step(SALES)])
        transform._step_metadata = [{"name": "Small", "description": "keep"}]
        before = copy.deepcopy(transform._steps), copy.deepcopy(transform._step_metadata)
        self.open_advanced(transform, lambda editor: editor._accept_query())
        self.assertEqual((transform._steps, transform._step_metadata), before)

    def test_edit_filter_value_updates_rows_and_keeps_name_and_description(self) -> None:
        transform = self.transform_dialog([script_step(SALES)])
        transform._step_metadata = [{"name": "Small", "description": "keep"}]
        captured = self.open_advanced(
            transform,
            lambda editor: (
                editor.editor.setPlainText(SALES.replace('"2"', '"3"')),
                editor._accept_query(),
            ),
        )
        self.assertEqual([row["Amount"] for row in captured.candidate.rows], ["1", "2"])
        self.assertEqual(transform._steps, [script_step(SALES.replace('"2"', '"3"'))])
        self.assertEqual(transform._step_metadata, [{"name": "Small", "description": "keep"}])

    def test_refusals_leave_the_dialog_without_a_result(self) -> None:
        cases = {
            "syntax": SALES.replace("<> \"2\")", "<> )"),
            "unknown column": SALES.replace("[Amount]", "[Missing]"),
            "unbound name": SALES.replace('"2"', "Nope"),
            "other query": SALES.replace('#"Sales"', '#"Other"'),
            "first binding renamed": SALES.replace("Source =", "Src ="),
            "empty text": "",
        }
        for label, text in cases.items():
            with self.subTest(label):
                dialog = self.editor()
                dialog.editor.setPlainText(text)
                self.assertFalse(dialog.done_button.isEnabled())
                self.assertIsNone(dialog.steps)
                dialog._accept_query()
                self.assertEqual(dialog.result(), 0)
                self.assertIsNone(dialog.script)

    def test_syntax_and_unbound_errors_show_line_and_column(self) -> None:
        dialog = self.editor()
        dialog.editor.setPlainText(SALES.replace("<> \"2\")", "<> )"))
        self.assertRegex(dialog.status_label.text(), r"syntax error.* \(line 3, column \d+\)$")
        dialog.editor.setPlainText(SALES.replace('"2"', "Nope"))
        self.assertRegex(dialog.status_label.text(), r"refers to Nope.* \(line 3, column \d+\)$")
        dialog.editor.setPlainText(SALES.replace("[Amount]", "[Missing]"))
        self.assertNotIn("(line", dialog.status_label.text())

    def test_other_query_in_the_source_line_is_refused_with_the_current_name(self) -> None:
        dialog = self.editor()
        dialog.editor.setPlainText(SALES.replace('#"Sales"', '#"Other"'))
        self.assertIn("The Source line must read this query (Sales)", dialog.status_label.text())

    def test_rename_and_duplicate_show_the_new_source_name(self) -> None:
        for name in ("areas", "regions copy"):
            with self.subTest(name):
                dialog = self.editor(SALES_COMMENTED, query_name=name)
                shown = dialog.editor.toPlainText()
                self.assertEqual(shown, SALES_COMMENTED.replace('#"regions"', f'#"{name}"', 1))
                self.assertTrue(dialog.done_button.isEnabled())
                dialog._accept_query()
                self.assertEqual(dialog.steps, [script_step(shown.strip())])

    def test_name_with_quotes_round_trips(self) -> None:
        name = 'My "Q" 1'
        dialog = self.editor(SALES, query_name=name)
        self.assertIn('Source = #"My ""Q"" 1"', dialog.editor.toPlainText())
        self.assertTrue(dialog.done_button.isEnabled())
        dialog._accept_query()
        self.assertIn('Source = #"My ""Q"" 1"', dialog.steps[0]["script"])

    def test_project_parameter_is_fine_but_a_script_reading_it_is_refused(self) -> None:
        dialog = self.editor(parameters={"Threshold": "2"})
        self.assertTrue(dialog.done_button.isEnabled())
        dialog.editor.setPlainText(SALES.replace('"2"', "Threshold"))
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertIn("refers to Threshold", dialog.status_label.text())
        self.assertRegex(dialog.status_label.text(), r"\(line 3, column \d+\)$")

    def test_cancel_after_editing_changes_nothing(self) -> None:
        dialog = self.editor()
        dialog.editor.setPlainText(SALES.replace('"2"', '"3"'))
        with patch.object(PowerQueryMEditorDialog, "_confirm_discard", return_value=True):
            dialog.request_cancel()
        self.assertEqual(dialog.result(), 0)
        self.assertIsNone(dialog.script)

    def test_mixed_queries_are_read_only_with_steps_unchanged(self) -> None:
        cases = {
            "before": ([REMOVE_REGION, script_step(SALES)], 'let\n    Source = #"Sales"\nin\n    Source'),
            "after": ([script_step(SALES), REMOVE_REGION], 'let\n    Source = #"Sales"\nin\n    Source'),
        }
        for label, (steps, expected_code) in cases.items():
            with self.subTest(label):
                transform = self.transform_dialog(steps)
                original = copy.deepcopy(transform._steps)
                captured = self.open_advanced(transform, lambda editor: None)
                self.assertTrue(captured.editor.isReadOnly())
                self.assertFalse(captured.done_button.isEnabled())
                text = captured.editor.toPlainText()
                shown_code = text.split("/* Not shown in M yet:")[0].strip()
                self.assertEqual(shown_code, expected_code.strip())
                self.assertIn(SCRIPT_WITH_OTHER_STEPS_MESSAGE, text)
                self.assertEqual(transform._steps, original)

    def test_probe_name_appears_on_no_label_tooltip_or_message(self) -> None:
        dialog = self.editor()
        texts = visible_texts(dialog, dialog.editor.toPlainText())
        dialog.editor.setPlainText(SALES.replace('"2"', "Nope"))
        texts += visible_texts(dialog, dialog.editor.toPlainText())

        mixed = self.transform_dialog([script_step(SALES), REMOVE_REGION])
        captured = self.open_advanced(mixed, lambda editor: None)
        texts += visible_texts(captured, captured.editor.toPlainText())
        mixed.step_list.setCurrentRow(mixed.step_list.count() - 1)
        texts += visible_texts(mixed, captured.editor.toPlainText())
        self.assertTrue(all(PROBE not in text for text in texts))


class _ControllerHelpers(_Base):
    def regions_controller(self) -> StudioController:
        controller = StudioController(self.app, self.settings)
        source = self.root / "regions.csv"
        source.write_text("Region,Revenue\nEast,12\nWest,20\nNorth,30\n", encoding="utf-8")
        self.assertTrue(controller._commit_import(source, parse_file(source)))
        return controller

    def stored(self, controller: StudioController) -> dict:
        return next(
            item for item in controller._project["data_sources"]
            if item["id"] == controller._active_source_id
        )

    def controller_edit(self, controller: StudioController, text: str | None) -> tuple[bool, str]:
        """Open the Advanced Editor from the main window, set ``text`` (None keeps it), press Done."""
        seen: list[str] = []

        def run(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            if text is not None:
                dialog.editor.setPlainText(text)
            dialog._accept_query()
            seen.append(dialog.status_label.text())
            return QDialog.DialogCode.Accepted if dialog.result() else QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=run):
            accepted = controller.power_query_m_editor_dialog()
        return accepted, seen[0]

class ScriptOnlyControllerTests(_ControllerHelpers):
    def create_script_query(self, controller: StudioController) -> None:
        accepted, status = self.controller_edit(controller, REGIONS)
        self.assertTrue(accepted, status)
        self.assertEqual([s["op"] for s in self.stored(controller)["transform_steps"]], ["m_script"])

    def test_unchanged_done_keeps_the_project_equal(self) -> None:
        controller = self.regions_controller()
        self.create_script_query(controller)
        before = copy.deepcopy(controller._project)
        accepted, status = self.controller_edit(controller, None)
        self.assertTrue(accepted, status)
        self.assertEqual(controller._project, before)

    def test_edit_close_apply_save_and_reopen_keep_the_name(self) -> None:
        controller = self.regions_controller()
        self.create_script_query(controller)
        self.stored(controller)["step_metadata"] = [{"name": "Kept rows", "description": "d"}]
        accepted, status = self.controller_edit(controller, REGIONS_FILTER_12)
        self.assertTrue(accepted, status)
        record = self.stored(controller)
        self.assertEqual([s["op"] for s in record["transform_steps"]], ["m_script"])
        self.assertIn('"12"', record["transform_steps"][0]["script"])
        self.assertEqual(record["m_script"].strip(), record["transform_steps"][0]["script"])
        self.assertEqual(record["step_metadata"], [{"name": "Kept rows", "description": "d"}])
        keys = set(record)

        project = self.root / "script-edit.npa"
        self.assertTrue(controller._save_to(project))
        reopened = StudioController(self.app, self.settings)
        self.assertTrue(reopened.open_project_path(project))
        reopened_record = next(
            item for item in reopened._project["data_sources"] if item["id"] == record["id"]
        )
        self.assertEqual(set(reopened_record), keys)
        self.assertEqual(reopened_record["transform_steps"], record["transform_steps"])
        self.assertEqual(reopened_record["m_script"], record["m_script"])

    def test_refusals_leave_the_stored_step_byte_identical(self) -> None:
        controller = self.regions_controller()
        self.create_script_query(controller)
        before = copy.deepcopy(self.stored(controller))
        cases = {
            "syntax": REGIONS.replace("Table.SelectRows(Rev", "Table.SelectRows(Rev,"),
            "unknown column": REGIONS.replace("[Revenue]", "[Missing]"),
            "unbound name": REGIONS.replace('"20"', "Nope"),
            "other query": REGIONS.replace('#"regions"', '#"other"'),
            "first binding renamed": REGIONS.replace("Source = ", "Src = ", 1),
            "empty": "",
        }
        for label, text in cases.items():
            with self.subTest(label):
                accepted, status = self.controller_edit(controller, text)
                self.assertFalse(accepted)
                self.assertTrue(status)
                self.assertEqual(self.stored(controller), before)

    def test_remove_the_only_unmapped_call_keeps_the_script_step(self) -> None:
        controller = self.regions_controller()
        self.create_script_query(controller)
        accepted, status = self.controller_edit(controller, REGIONS_ONE_CALL)
        self.assertTrue(accepted, status)
        self.assertEqual([s["op"] for s in self.stored(controller)["transform_steps"]], ["m_script"])

    def test_rename_shows_the_new_name_and_done_stores_it(self) -> None:
        controller = self.regions_controller()
        self.create_script_query(controller)
        table = next(
            item for item in controller._project["model"]["tables"]
            if item.get("id") == controller._active_source_id or item.get("source_id") == controller._active_source_id
        )
        table["name"] = "areas"
        shown: list[str] = []

        def run(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            shown.append(dialog.editor.toPlainText())
            shown.append(str(dialog.done_button.isEnabled()))
            dialog._accept_query()
            return QDialog.DialogCode.Accepted if dialog.result() else QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=run):
            self.assertTrue(controller.power_query_m_editor_dialog())
        self.assertIn('Source = #"areas",', shown[0])
        self.assertEqual(shown[1], "True")
        record = self.stored(controller)
        self.assertIn('Source = #"areas",', record["m_script"])
        self.assertEqual(record["transform_steps"][0]["script"], record["m_script"].strip())

    def test_cancel_after_editing_leaves_the_project_unchanged(self) -> None:
        controller = self.regions_controller()
        self.create_script_query(controller)
        before = copy.deepcopy(controller._project)

        def run(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            dialog.editor.setPlainText(REGIONS_ONE_CALL)
            with patch.object(PowerQueryMEditorDialog, "_confirm_discard", return_value=True):
                dialog.request_cancel()
            return QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=run):
            self.assertFalse(controller.power_query_m_editor_dialog())
        self.assertEqual(controller._project, before)

    def test_controller_open_shows_no_probe_name(self) -> None:
        controller = self.regions_controller()
        self.create_script_query(controller)
        texts: list[str] = []

        def run(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            texts.extend(visible_texts(dialog, dialog.editor.toPlainText()))
            return QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=run):
            controller.power_query_m_editor_dialog()
        self.assertTrue(texts)
        self.assertTrue(all(PROBE not in text for text in texts))


SORT_AMOUNT = {"op": "sort_rows", "column": "Amount", "direction": "asc"}
FILTER_AMOUNT_3 = {"op": "filter_rows", "column": "Amount", "operator": "equals", "value": "3"}
REGION_SORT = {"op": "sort_rows", "column": "Revenue", "direction": "asc"}
REGION_REMOVE = {"op": "remove_column", "column": "Region"}
REGION_FILTER_30 = {"op": "filter_rows", "column": "Revenue", "operator": "equals", "value": "30"}
NAMED = {"name": "Cheapest first", "description": "d"}
UNBOUND_AFTER_BLANK_LINES = (
    '\n  \n   let\n    Source = #"Sales",\n    Kept = Table.SelectRows(Source, each [Amount] <> Nope)\nin\n    Kept'
)
BOUND_SAME_SPELLING = (
    'let\n    Source = #"Sales",\n    Inner = let Nope = "x" in Nope,\n'
    '    Kept = Table.SelectRows(Source, each [Amount] <> Nope)\nin\n    Kept'
)


class OrdinaryMetadataTests(_ControllerHelpers):
    """Names and descriptions of ordinary steps survive an accepted or unchanged Advanced Editor (both entry points)."""

    def test_dialog_unchanged_done_keeps_names_and_short_metadata(self) -> None:
        transform = self.transform_dialog([SORT_AMOUNT, REMOVE_REGION, FILTER_AMOUNT_3])
        transform._step_metadata = [dict(NAMED)]
        before = copy.deepcopy(transform._steps), copy.deepcopy(transform._step_metadata)
        self.open_advanced(transform, lambda editor: editor._accept_query())
        self.assertEqual((transform._steps, transform._step_metadata), before)

    def test_dialog_edited_text_keeps_the_sort_name_when_metadata_is_short(self) -> None:
        transform = self.transform_dialog([SORT_AMOUNT, REMOVE_REGION, FILTER_AMOUNT_3])
        transform._step_metadata = [dict(NAMED)]

        def edit(editor: PowerQueryMEditorDialog) -> None:
            editor.editor.setPlainText(editor.editor.toPlainText().replace('"3"', '"2"'))
            editor._accept_query()

        self.open_advanced(transform, edit)
        self.assertEqual(transform._steps[2]["value"], "2")
        self.assertEqual(transform._step_metadata, [dict(NAMED), {}, {}])

    def test_controller_unchanged_done_keeps_names_and_short_metadata(self) -> None:
        controller = self.regions_controller()
        record = self.stored(controller)
        record["transform_steps"] = [dict(step) for step in (REGION_SORT, REGION_REMOVE, REGION_FILTER_30)]
        record["step_metadata"] = [dict(NAMED)]
        before = copy.deepcopy(controller._project)
        accepted, status = self.controller_edit(controller, None)
        self.assertTrue(accepted, status)
        self.assertEqual(controller._project, before)

    def test_controller_edited_text_keeps_names_when_metadata_is_short(self) -> None:
        controller = self.regions_controller()
        record = self.stored(controller)
        record["transform_steps"] = [dict(step) for step in (REGION_SORT, REGION_REMOVE, REGION_FILTER_30)]
        record["step_metadata"] = [dict(NAMED)]
        def run(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            dialog.editor.setPlainText(dialog.editor.toPlainText().replace('each [Revenue] = 30)', 'each [Revenue] = 20)'))
            dialog._accept_query()
            return QDialog.DialogCode.Accepted if dialog.result() else QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=run):
            self.assertTrue(controller.power_query_m_editor_dialog())
        self.assertEqual(self.stored(controller)["step_metadata"], [dict(NAMED), {}, {}])
        self.assertEqual(self.stored(controller)["transform_steps"][2]["value"], "20")


class UnboundPositionTests(_Base):
    def test_position_is_the_unbound_name_on_the_original_text(self) -> None:
        dialog = self.editor(UNBOUND_AFTER_BLANK_LINES)
        index = UNBOUND_AFTER_BLANK_LINES.index("Nope")
        line = UNBOUND_AFTER_BLANK_LINES[:index].count("\n") + 1
        column = index - (UNBOUND_AFTER_BLANK_LINES.rfind("\n", 0, index) + 1) + 1
        self.assertEqual(line, 5)
        self.assertIn("refers to Nope", dialog.status_label.text())
        self.assertTrue(dialog.status_label.text().endswith(f"(line {line}, column {column})"),
                        dialog.status_label.text())

    def test_position_ignores_a_bound_name_with_the_same_spelling(self) -> None:
        dialog = self.editor(BOUND_SAME_SPELLING)
        index = BOUND_SAME_SPELLING.rindex("Nope")
        line = BOUND_SAME_SPELLING[:index].count("\n") + 1
        column = index - (BOUND_SAME_SPELLING.rfind("\n", 0, index) + 1) + 1
        self.assertEqual(line, 4)
        self.assertTrue(dialog.status_label.text().endswith(f"(line {line}, column {column})"),
                        dialog.status_label.text())


class CarryMetadataTests(unittest.TestCase):
    def test_a_script_step_keeps_its_metadata_by_identity(self) -> None:
        self.assertEqual(
            carry_step_metadata(["Source"], ["m_script"], [{"name": "Keep"}], ["Source"], ["m_script"]),
            [{"name": "Keep"}],
        )
        self.assertEqual(
            carry_step_metadata(["Source"], ["m_script"], [{"name": "Keep"}], ["Source"], ["remove_column"]),
            [{}],
        )


if __name__ == "__main__":
    unittest.main()
