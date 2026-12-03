"""FB3: a script STEP whose result changes on every run is refused in the editor, never accepted and then lost.

A script step is accepted only when a second evaluation gives the same table. A volatile call (Number.Random,
Number.RandomBetween, Text.NewGuid) differs between two runs, so Done refuses it, the text stays in the editor and
nothing is stored. A volatile value that happens to repeat (Number.Random with a fixed random source) is applied.
DateTime.LocalNow is refused by the M engine (it reads the clock), so its own refusal text is shown.
A script QUERY (kind m_query) is not a script step and keeps working with Number.Random.

Both entry points are exercised offscreen: the main window (StudioController.power_query_m_editor_dialog) and the
Transform window's Advanced Editor (TransformDataDialog._open_advanced_editor). No modal dialog opens: QMessageBox is
patched to fail and the controller's QTimer is patched, so no timer can queue a dialog.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import PowerQueryMEditorDialog

VOLATILE_REFUSAL = "This script gives a different result each time it runs. It cannot be used as an applied step."
CSV_TEXT = "Region,Product,Units,Price\nNorth,Pen,2,1.5\nSouth,Pen,5,1.5\nNorth,Ink,1,12\n"
VOLATILE_SCRIPTS = {
    "Number.Random": ("number", "Number.Random()"),
    "Number.RandomBetween": ("number", "Number.RandomBetween(1, 100)"),
    "Text.NewGuid": ("text", "Text.NewGuid()"),
}


def step_script(query: str, expression: str, column_type: str) -> str:
    return (
        f'let\n    Source = #"{query}",\n'
        f'    Added = Table.AddColumn(Source, "V", each {expression}, type {column_type})\n'
        "in\n    Added"
    )


class Fb3Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["FB3 volatile script tests"])

    def setUp(self) -> None:
        # No modal dialog and no queued dialog: any call fails the test instead of blocking the run.
        for name in ("question", "warning", "critical", "information", "exec"):
            patcher = patch.object(QMessageBox, name, side_effect=AssertionError(f"unexpected QMessageBox.{name}"))
            patcher.start()
            self.addCleanup(patcher.stop)
        timer = patch("analytics_studio.controller.QTimer", MagicMock(name="QTimer"))
        self.timer = timer.start()
        self.addCleanup(timer.stop)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.source_path = self.root / "Sales.csv"
        self.source_path.write_text(CSV_TEXT, encoding="utf-8")

    def tearDown(self) -> None:
        for widget in list(QApplication.topLevelWidgets()):
            if isinstance(widget, QDialog) and widget.isVisible():
                widget.reject()
        self.app.processEvents()

    def controller(self, name: str) -> StudioController:
        controller = StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))
        self.assertTrue(controller._commit_import(self.source_path, parse_file(self.source_path)))
        return controller

    def source_record(self, controller: StudioController) -> dict:
        return next(item for item in controller._project["data_sources"] if item.get("id") == controller._active_source_id)

    def run_main_window_editor(self, controller: StudioController, script: str, *, press_done: bool = True) -> tuple[bool, dict]:
        """Paste the script into the main-window Advanced Editor, preview it, then press Done (or Cancel)."""
        seen: dict = {}

        class PastedEditor(PowerQueryMEditorDialog):
            def exec(self) -> int:
                self.editor.setPlainText(script)
                self._preview_query()
                seen["preview_status"] = self.status_label.text()
                if press_done:
                    self._accept_query()
                seen["done_enabled"] = self.done_button.isEnabled()
                seen["text"] = self.editor.toPlainText()
                seen["accepted"] = self.result() == QDialog.DialogCode.Accepted
                return self.result()

        with patch("analytics_studio.controller.PowerQueryMEditorDialog", PastedEditor):
            returned = controller.power_query_m_editor_dialog()
        return returned, seen

    def assert_refused_and_kept(self, returned: bool, seen: dict, script: str, status: str) -> None:
        self.assertFalse(returned)
        self.assertFalse(seen["accepted"], "the editor accepted a refused script step")
        self.assertFalse(seen["done_enabled"])
        self.assertEqual(seen["text"], script, "the typed script was lost")
        self.assertEqual(seen["preview_status"], status)
        self.assertNotIn("no longer matches", seen["preview_status"])


class MainWindowVolatileStepTests(Fb3Base):
    def test_volatile_script_steps_are_refused_in_the_editor_and_the_text_is_kept(self) -> None:
        for name, (column_type, expression) in VOLATILE_SCRIPTS.items():
            with self.subTest(name=name):
                controller = self.controller(f"{name.replace('.', '_')}.ini")
                script = step_script(controller._active_model_table_name(), expression, column_type)
                returned, seen = self.run_main_window_editor(controller, script)
                self.assert_refused_and_kept(returned, seen, script, VOLATILE_REFUSAL)
                self.assertEqual(self.source_record(controller).get("transform_steps", []), [])

    def test_local_now_and_date_of_local_now_are_refused_with_the_engine_text_and_the_text_is_kept(self) -> None:
        for expression in ("DateTime.LocalNow()", "DateTime.Date(DateTime.LocalNow())"):
            with self.subTest(expression=expression):
                controller = self.controller(f"clock_{len(expression)}.ini")
                script = step_script(controller._active_model_table_name(), expression, "datetime")
                returned, seen = self.run_main_window_editor(controller, script)
                self.assertFalse(returned)
                self.assertFalse(seen["accepted"])
                self.assertEqual(seen["text"], script, "the typed script was lost")
                self.assertFalse(seen["done_enabled"])
                self.assertNotEqual(seen["preview_status"], "")
                self.assertNotIn("no longer matches", seen["preview_status"])
                self.assertEqual(self.source_record(controller).get("transform_steps", []), [])

    def test_stable_script_step_is_accepted_and_stored(self) -> None:
        controller = self.controller("stable.ini")
        # Table.ReverseRows has no step mapping, so the whole script is one m_script step (as in test_m_script_step).
        query = controller._active_model_table_name()
        script = (
            f'let\n    Source = #"{query}",\n    Reversed = Table.ReverseRows(Source),\n'
            '    Added = Table.AddColumn(Reversed, "V", each [Units] * [Price], type number)\nin\n    Added'
        )
        returned, seen = self.run_main_window_editor(controller, script)
        self.assertTrue(returned)
        self.assertTrue(seen["accepted"])
        steps = self.source_record(controller)["transform_steps"]
        self.assertEqual([step["op"] for step in steps], ["m_script"])
        self.assertEqual([float(row["V"]) for row in controller._rows], [12.0, 7.5, 3.0])

    def test_volatile_value_that_repeats_is_applied_not_lost(self) -> None:
        # The engine's random source fixed to one value: two runs agree, so the step is stored and commit matches.
        controller = self.controller("repeats.ini")
        script = step_script(controller._active_model_table_name(), "Number.Random()", "number")
        with patch("analytics_studio.m_engine.number.random.random", return_value=0.5):
            returned, seen = self.run_main_window_editor(controller, script)
        self.assertTrue(returned)
        self.assertEqual(self.source_record(controller)["transform_steps"][0]["script"], script)
        self.assertEqual({row["V"] for row in controller._rows}, {0.5})

    def test_stored_volatile_script_step_still_opens_and_keeps_its_text(self) -> None:
        controller = self.controller("stored.ini")
        script = step_script(controller._active_model_table_name(), "Number.Random()", "number")
        record = self.source_record(controller)
        record["transform_steps"] = [{"op": "m_script", "script": script, "source_binding": "Source"}]
        shown: dict = {}

        class OpenedEditor(PowerQueryMEditorDialog):
            def exec(self) -> int:
                shown["text"] = self.editor.toPlainText()
                shown["status"] = self.status_label.text()
                shown["done_enabled"] = self.done_button.isEnabled()
                return QDialog.DialogCode.Rejected

        with patch("analytics_studio.controller.PowerQueryMEditorDialog", OpenedEditor):
            returned = controller.power_query_m_editor_dialog()
        self.assertFalse(returned)
        self.assertEqual(shown["text"], script)
        self.assertEqual(shown["status"], VOLATILE_REFUSAL)
        self.assertFalse(shown["done_enabled"])

    def test_script_query_with_number_random_keeps_working(self) -> None:
        controller = self.controller("query.ini")
        self.assertTrue(controller.create_query_from_script(
            "Rand", "let S = #table(type table [A = number], {{Number.Random()}, {Number.Random()}}) in S"
        ), controller.statusMessage)
        query = next(item for item in controller._project["data_sources"] if item.get("name") == "Rand")
        self.assertEqual(query.get("kind"), "m_query")
        self.assertEqual(len(query.get("transform_steps", [])), 0)
        self.assertEqual(len(controller._rows), 2)


class TransformWindowVolatileStepTests(Fb3Base):
    """The Transform window's Advanced Editor: the same editor Done gate, so a refused step leaves the steps unchanged."""

    def source(self) -> ImportCandidate:
        return parse_file(self.source_path)

    def test_volatile_step_from_transform_window_is_refused_and_steps_unchanged(self) -> None:
        dialog = TransformDataDialog(self.source(), query_name="Sales")
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        seen: dict = {}

        class PastedEditor(PowerQueryMEditorDialog):
            def exec(self) -> int:
                self.editor.setPlainText(step_script("Sales", "Number.Random()", "number"))
                self._preview_query()
                self._accept_query()
                seen["status"] = self.status_label.text()
                seen["text"] = self.editor.toPlainText()
                seen["accepted"] = self.result() == QDialog.DialogCode.Accepted
                return self.result()

        steps_before = list(dialog._steps or [])
        with patch("analytics_studio.local_table_dialogs.PowerQueryMEditorDialog", PastedEditor):
            dialog._open_advanced_editor()
        self.assertFalse(seen["accepted"])
        self.assertEqual(seen["status"], VOLATILE_REFUSAL)
        self.assertIn("Number.Random()", seen["text"])
        self.assertEqual(dialog._steps or [], steps_before)
        self.assertIsNone(dialog._query_states.get(dialog._active_query_id, {}).get("m_script"))


if __name__ == "__main__":
    unittest.main()
