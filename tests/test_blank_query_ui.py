"""Get Data > Other > Blank Query: the Advanced Editor creates a query from a pasted script (S2a).

Offscreen, through the real StudioController. The editor's exec() is replaced by a driver that types, pauses,
and presses a button, so no dialog is ever shown. Screenshots are written only when ANALYTICS_STUDIO_SHOT_DIR is set.
"""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.data_sources import DATA_SOURCE_CATALOG
from analytics_studio.m_engine import budget as B
from analytics_studio.power_query_m import BLANK_QUERY_TEMPLATE, PowerQueryMEditorDialog

GOOD = 'let Source = #table(type table [A = text, B = number], {{"x", 1}, {"y", 2}}) in Source'
BAD_SYNTAX = "let Source = in Source"
REFUSALS = {
    "syntax error": BAD_SYNTAX,
    "unbound name": "let S = Foo in S",
    "File.Contents": 'let S = File.Contents("x") in S',
    "not a table": "let S = 1 in S",
    "deeply nested": "let S = " + "(" * 3000 + "1" + ")" * 3000 + " in S",
    "5000-digit number": (
        "let S = #table(type table [A = number], {{" + "9" * 5000 + "}}) in S"
    ),
}
BUDGET_SCRIPT = "let x = #table({\"a\"}, List.Transform({1..3000}, each {_})) in x"
SHOT_DIR = os.environ.get("ANALYTICS_STUDIO_SHOT_DIR", "")


def save_shot(dialog: PowerQueryMEditorDialog, name: str) -> None:
    if not SHOT_DIR:
        return
    dialog.show()
    QApplication.processEvents()
    dialog.grab().save(str(Path(SHOT_DIR) / name))
    dialog.hide()


class BlankQueryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def run_blank(self, controller, *, text=None, pause=True, action="done", shot=None):
        """Open Blank Query, type text, pause, then press action. Returns (result, seen)."""
        seen: dict = {}

        def fake_exec(dialog):
            seen["dialog"] = dialog
            seen["initial"] = dialog.editor.toPlainText()
            if text is not None:
                dialog.editor.setPlainText(text)
            if pause:
                dialog._evaluation_timer.timeout.emit()
            seen["done_enabled"] = dialog.done_button.isEnabled()
            seen["status"] = dialog.status_label.text()
            if shot:
                save_shot(dialog, shot)
            if action == "done":
                dialog.done_button.click()
            elif action == "enter":
                QTest.keyClick(dialog, Qt.Key.Key_Return)
            elif action == "cancel":
                dialog.cancel_button.click()
            elif action == "esc":
                dialog.keyPressEvent(
                    QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
                )
            if dialog.result() != QDialog.DialogCode.Accepted:
                dialog.reject()
            return dialog.result()

        with patch.object(PowerQueryMEditorDialog, "exec", fake_exec), \
                patch("analytics_studio.power_query_m.QMessageBox.question",
                      return_value=QMessageBox.StandardButton.Yes), \
                patch("analytics_studio.power_query_m.QMessageBox.critical"), \
                patch("analytics_studio.power_query_m.QMessageBox.warning"):
            result = controller.blank_query_dialog()
        return result, seen

    @staticmethod
    def table_names(controller) -> list[str]:
        return [table["name"] for table in controller._project["model"]["tables"]]

    # 1. catalog entry and the connector route
    def test_catalog_entry_is_implemented_and_opens_the_editor(self) -> None:
        entry = next(item for item in DATA_SOURCE_CATALOG if item["id"] == "other_blank_query")
        self.assertEqual(entry["name"], "Blank Query")
        self.assertTrue(entry["implemented"])

        controller = self.controller()
        seen: dict = {}

        def fake_exec(dialog):
            seen["dialog"] = dialog
            return QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", fake_exec):
            self.assertFalse(controller.connectDataSource("other_blank_query"))
        dialog = seen["dialog"]
        self.assertTrue(dialog._whole_query)
        self.assertEqual(dialog.editor.toPlainText(), BLANK_QUERY_TEMPLATE)
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertEqual(dialog.windowTitle(), "Advanced Editor")
        self.assertIn("can read CSV files you choose. It cannot read other queries yet.", dialog.help_label.text())
        self.assertEqual(self.table_names(controller), [])

    # 2. paste, Done: a table with typed columns and rows
    def test_pasted_script_done_creates_table_with_types_and_rows(self) -> None:
        controller = self.controller()
        result, seen = self.run_blank(controller, text=GOOD, shot="blank_good_preview.png")
        self.assertTrue(result)
        self.assertTrue(seen["done_enabled"])
        self.assertEqual(self.table_names(controller), ["Query1"])
        source = controller._project["data_sources"][-1]
        self.assertEqual(source["kind"], "m_query")
        self.assertEqual(source["m_script"], GOOD)
        table = controller._project["model"]["tables"][-1]
        self.assertEqual(table["column_types"], {"A": "text", "B": "decimal_number"})
        rows = controller._loaded_candidates[table["source_id"]].rows
        self.assertEqual([row["A"] for row in rows], ["x", "y"])
        self.assertEqual([float(row["B"]) for row in rows], [1.0, 2.0])

    # 3. refusals: Done disabled, a message, nothing raises, nothing created
    def test_each_refusal_disables_done_and_creates_nothing(self) -> None:
        for index, (label, script) in enumerate(REFUSALS.items()):
            with self.subTest(refusal=label):
                controller = self.controller(f"refusal-{index}.ini")
                before = deepcopy(controller._project)
                result, seen = self.run_blank(controller, text=script, shot="blank_refusal.png")
                self.assertFalse(result)
                self.assertFalse(seen["done_enabled"])
                self.assertTrue(seen["status"])
                self.assertFalse(seen["status"].startswith("✓"))
                self.assertEqual(controller._project, before)

    def test_budget_refusal_with_small_limit_disables_done_and_creates_nothing(self) -> None:
        controller = self.controller()
        before = deepcopy(controller._project)
        with patch.object(B, "STEP_BASE", 1000):
            result, seen = self.run_blank(controller, text=BUDGET_SCRIPT)
        self.assertFalse(result)
        self.assertFalse(seen["done_enabled"])
        self.assertTrue(seen["status"])
        self.assertFalse(seen["status"].startswith("✓"))
        self.assertEqual(controller._project, before)
        self.assertEqual(self.table_names(controller), [])

    # 4. Cancel and Esc after editing: nothing changes
    def test_cancel_after_editing_changes_nothing(self) -> None:
        controller = self.controller()
        before = deepcopy(controller._project)
        result, _ = self.run_blank(controller, text=GOOD, action="cancel")
        self.assertFalse(result)
        self.assertEqual(controller._project, before)

    def test_escape_after_editing_changes_nothing(self) -> None:
        controller = self.controller()
        before = deepcopy(controller._project)
        result, _ = self.run_blank(controller, text=GOOD, action="esc")
        self.assertFalse(result)
        self.assertEqual(controller._project, before)

    # 5. typing does not evaluate until the pause
    def test_typing_does_not_evaluate_until_the_pause(self) -> None:
        import analytics_studio.m_query_source as query_source

        controller = self.controller()
        original = query_source.evaluate_m_query
        seen: dict = {}

        def fake_exec(dialog):
            seen["open_calls"] = calls.call_count
            for step in range(1, 6):
                dialog.editor.setPlainText(GOOD[: len(GOOD) - 6 + step])
            seen["typed_calls"] = calls.call_count
            dialog._evaluation_timer.timeout.emit()
            seen["paused_calls"] = calls.call_count
            dialog.reject()
            return dialog.result()

        with patch.object(query_source, "evaluate_m_query", wraps=original) as calls, \
                patch.object(PowerQueryMEditorDialog, "exec", fake_exec):
            controller.blank_query_dialog()
        self.assertEqual(seen["typed_calls"], seen["open_calls"])
        self.assertEqual(seen["paused_calls"], seen["open_calls"] + 1)

    # 6. edit after a good preview to a bad text, Enter at once: nothing is created
    def test_edit_to_bad_text_then_enter_creates_nothing(self) -> None:
        controller = self.controller()
        before = deepcopy(controller._project)
        seen: dict = {}

        def fake_exec(dialog):
            dialog.editor.setPlainText(GOOD)
            dialog._evaluation_timer.timeout.emit()
            seen["good_enabled"] = dialog.done_button.isEnabled()
            dialog.editor.setPlainText(BAD_SYNTAX)
            seen["bad_enabled"] = dialog.done_button.isEnabled()
            QTest.keyClick(dialog, Qt.Key.Key_Return)
            dialog.done_button.click()
            seen["accepted"] = dialog.result() == QDialog.DialogCode.Accepted
            dialog.reject()
            return dialog.result()

        with patch.object(PowerQueryMEditorDialog, "exec", fake_exec):
            self.assertFalse(controller.blank_query_dialog())
        self.assertTrue(seen["good_enabled"])
        self.assertFalse(seen["bad_enabled"])
        self.assertFalse(seen["accepted"])
        self.assertEqual(controller._project, before)

    # 7. names: Query1, Query2, and a taken name is skipped
    def test_names_run_from_query1_and_skip_taken_names(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Query1", GOOD))
        result, _ = self.run_blank(controller, text=GOOD)
        self.assertTrue(result)
        self.assertEqual(self.table_names(controller), ["Query1", "Query2"])

        fresh = self.controller("fresh.ini")
        result, _ = self.run_blank(fresh, text=GOOD)
        self.assertTrue(result)
        self.assertEqual(self.table_names(fresh), ["Query1"])
        result, _ = self.run_blank(fresh, text=GOOD)
        self.assertEqual(self.table_names(fresh), ["Query1", "Query2"])

    # 8. a large-data table loaded: refused before the editor opens
    def test_large_data_loaded_refuses_before_the_editor_opens(self) -> None:
        controller = self.controller()
        before = deepcopy(controller._project)
        with patch.object(controller, "_store_tables_loaded", return_value=True), \
                patch.object(PowerQueryMEditorDialog, "exec", autospec=True) as exec_mock:
            self.assertFalse(controller.connectDataSource("other_blank_query"))
            exec_mock.assert_not_called()
            # the guard inside the dialog method itself, reached without connectDataSource's own check
            self.assertFalse(controller.blank_query_dialog())
        exec_mock.assert_not_called()
        self.assertEqual(controller._status_message, controller._large_data_refusal("Import"))
        self.assertEqual(controller._project, before)


    # S2c. one evaluation from paste to create; the template is silent; refusal and refresh wording
    def test_paste_preview_done_and_create_evaluate_once(self) -> None:
        import analytics_studio.controller as controller_module
        import analytics_studio.m_query_source as query_source

        controller = self.controller()
        original = query_source.evaluate_m_query
        with patch.object(query_source, "evaluate_m_query", wraps=original) as calls, \
                patch.object(controller_module, "evaluate_m_query", new=calls):
            result, _ = self.run_blank(controller, text=GOOD)
        self.assertTrue(result)
        self.assertEqual(calls.call_count, 1)
        rows = controller._loaded_candidates[controller._project["model"]["tables"][-1]["source_id"]].rows
        self.assertEqual([row["A"] for row in rows], ["x", "y"])

    def test_edit_without_pause_then_done_never_reuses_the_stale_result(self) -> None:
        controller = self.controller()
        other = GOOD.replace('"x"', '"z"')

        def fake_exec(dialog):
            dialog.editor.setPlainText(GOOD)
            dialog._evaluation_timer.timeout.emit()
            dialog.editor.setPlainText(other)  # no pause: the GOOD result is stale
            dialog._accept_query()
            return dialog.result()

        with patch.object(PowerQueryMEditorDialog, "exec", fake_exec):
            self.assertTrue(controller.blank_query_dialog())
        source = controller._project["data_sources"][-1]
        self.assertEqual(source["m_script"], other)
        rows = controller._loaded_candidates[source["id"]].rows
        self.assertEqual([row["A"] for row in rows], ["z", "y"])

    def test_untouched_template_shows_no_status_and_done_stays_disabled(self) -> None:
        controller = self.controller()
        result, seen = self.run_blank(controller, text=None, pause=True, action="cancel")
        self.assertFalse(result)
        self.assertEqual(seen["status"], "")
        self.assertFalse(seen["done_enabled"])

    def test_refusal_wording_for_brackets_numbers_files_and_web(self) -> None:
        import analytics_studio.m_query_source as query_source
        from analytics_studio.transformations import TransformationError

        cases = {
            "deep": ("let S = " + "(" * 3000 + "1" + ")" * 3000 + " in S", query_source.READ_TOO_DEEP),
            "digits": (REFUSALS["5000-digit number"], query_source.READ_NUMBER_TOO_LONG),
            "File.Contents": (
                'let S = File.Contents("x") in S',
                'Reading a file is only supported with Csv.Document(File.Contents("path"), [...]), Excel.Workbook(File.Contents("path"), ...), Parquet.Document(File.Contents("path")), Json.Document(File.Contents("path")), Folder.Files("path") or Folder.Contents("path").',
            ),
            "Excel.Workbook": (
                'let S = Excel.Workbook("x") in S',
                'Reading an Excel workbook is only supported as Excel.Workbook(File.Contents("path"), ...).',
            ),
            "Web.Contents": (
                'let S = Web.Contents("http://example.invalid") in S',
                "Reading from the web inside a query is not supported yet. Use Get Data > Web.",
            ),
        }
        for label, (script, expected) in cases.items():
            with self.subTest(refusal=label):
                with self.assertRaises(TransformationError) as caught:
                    query_source.evaluate_m_query(script, "src", "Bad")
                self.assertEqual(str(caught.exception), expected)
        with patch.object(query_source, "unbound_names", side_effect=KeyError("x")):
            with self.assertRaises(TransformationError) as caught:
                query_source.evaluate_m_query("let S = 1 in S", "src", "Bad")
        self.assertEqual(str(caught.exception), query_source.READ_FAILED)

    def test_refresh_on_a_script_query_says_it_holds_its_own_data(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Query1", GOOD))
        controller.refresh_source()
        self.assertEqual(controller._status_message, "This query holds its own data; there is nothing to refresh.")


if __name__ == "__main__":
    unittest.main()
