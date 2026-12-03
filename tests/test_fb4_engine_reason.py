"""FB4: when the translator refuses a pasted step and the script fallback is refused by the engine too, the Advanced
Editor shows the translator's message (with line and column) and a second line with the engine's reason.

The status text is plain text (no HTML), the engine's text is one line (whitespace collapsed, at most 300 characters
with an ellipsis), no Python type name appears, and Done stays disabled. The same text shows in the preview and after
Done. The dialog is driven offscreen through the main window's Advanced Editor. No modal dialog opens: QMessageBox is
patched to fail and the controller's QTimer is patched.
"""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.power_query_m import PowerQueryMEditorDialog, parse_m_query_script
from analytics_studio.transformations import TransformationError, apply_transformations

CSV_TEXT = "Region,Product,Units,Price\nNorth,Pen,2,1.5\nSouth,Pen,5,1.5\nNorth,Ink,1,12\n"
TRANSLATOR_LINE = re.compile(
    r"^Table\.Buffer is not in the supported local M subset\. \(line 3, column \d+\)$"
)
CULTURE_ENGINE_REASON = "The culture argument is not supported by this engine yet."
ENGINE_PREFIX = "The query engine also refused it: "


def buffered_script(expression: str) -> str:
    """A query the translator refuses (Table.Buffer is outside the local subset) but the script step can run."""
    return (
        'let\n    Source = #"Sales",\n    Buf = Table.Buffer(Source),\n'
        f"    T = {expression}\nin\n    T"
    )


CULTURE_SCRIPT = buffered_script('Table.TransformColumnTypes(Buf, {{"Units", type number}}, "xx-NOPE")')
PLAIN_SCRIPT = buffered_script('Table.TransformColumnTypes(Buf, {{"Units", type number}})')
TRANSLATOR_ONLY_SCRIPT = 'let\n    Source = #"Sales",\n    T = Table.Buffer(Source\nin\n    T'


class Fb4Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["FB4 engine reason tests"])

    def setUp(self) -> None:
        for name in ("question", "warning", "critical", "information", "exec"):
            patcher = patch.object(QMessageBox, name, side_effect=AssertionError(f"unexpected QMessageBox.{name}"))
            patcher.start()
            self.addCleanup(patcher.stop)
        timer = patch("analytics_studio.controller.QTimer", MagicMock(name="QTimer"))
        timer.start()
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

    def run_editor(self, controller: StudioController, script: str) -> tuple[bool, dict]:
        """Paste the script into the main-window Advanced Editor, preview it, then press Done."""
        seen: dict = {}

        class PastedEditor(PowerQueryMEditorDialog):
            def exec(self) -> int:
                self.editor.setPlainText(script)
                self._preview_query()
                seen["preview_status"] = self.status_label.text()
                seen["preview_format"] = self.status_label.textFormat()
                seen["done_enabled_preview"] = self.done_button.isEnabled()
                self._accept_query()
                seen["done_status"] = self.status_label.text()
                seen["done_enabled"] = self.done_button.isEnabled()
                seen["text"] = self.editor.toPlainText()
                seen["accepted"] = self.result() == QDialog.DialogCode.Accepted
                return self.result()

        with patch("analytics_studio.controller.PowerQueryMEditorDialog", PastedEditor):
            returned = controller.power_query_m_editor_dialog()
        return returned, seen

    def assert_refused_and_kept(self, returned: bool, seen: dict, script: str) -> None:
        self.assertFalse(returned)
        self.assertFalse(seen["accepted"], "the editor accepted a refused script step")
        self.assertFalse(seen["done_enabled"])
        self.assertFalse(seen["done_enabled_preview"])
        self.assertEqual(seen["text"], script, "the typed script was lost")
        self.assertEqual(seen["done_status"], seen["preview_status"], "Done shows different text than the preview")

    def stored_steps(self, controller: StudioController) -> list:
        record = next(
            item for item in controller._project["data_sources"] if item.get("id") == controller._active_source_id
        )
        return record.get("transform_steps", [])


class EngineReasonTests(Fb4Base):
    def test_culture_refusal_shows_translator_line_and_engine_reason_at_preview_and_done(self) -> None:
        controller = self.controller("culture.ini")
        returned, seen = self.run_editor(controller, CULTURE_SCRIPT)
        self.assert_refused_and_kept(returned, seen, CULTURE_SCRIPT)
        first, second = seen["preview_status"].split("\n")
        self.assertRegex(first, TRANSLATOR_LINE)
        self.assertEqual(second, ENGINE_PREFIX + CULTURE_ENGINE_REASON)
        self.assertEqual(seen["preview_format"], Qt.TextFormat.PlainText)
        self.assertEqual(self.stored_steps(controller), [])

    def test_translator_only_refusal_has_no_engine_line(self) -> None:
        controller = self.controller("translator_only.ini")
        returned, seen = self.run_editor(controller, TRANSLATOR_ONLY_SCRIPT)
        self.assert_refused_and_kept(returned, seen, TRANSLATOR_ONLY_SCRIPT)
        self.assertNotIn(ENGINE_PREFIX, seen["preview_status"])
        self.assertNotIn("\n", seen["preview_status"])

    def test_multi_line_engine_message_is_one_plain_line(self) -> None:
        controller = self.controller("multi_line.ini")
        engine_message = "First line\n\n  second   line\r\nthird\tpart"
        with patch(
            "analytics_studio.power_query_m.apply_transformations",
            side_effect=TransformationError(engine_message),
        ):
            returned, seen = self.run_editor(controller, PLAIN_SCRIPT)
        self.assert_refused_and_kept(returned, seen, PLAIN_SCRIPT)
        first, second = seen["preview_status"].split("\n")
        self.assertRegex(first, TRANSLATOR_LINE)
        self.assertEqual(second, ENGINE_PREFIX + "First line second line third part")

    def test_oversized_engine_message_is_capped_at_300_characters_with_an_ellipsis(self) -> None:
        controller = self.controller("oversized.ini")
        engine_message = "alpha beta " * 400  # about 4400 characters
        with patch(
            "analytics_studio.power_query_m.apply_transformations",
            side_effect=TransformationError(engine_message),
        ):
            returned, seen = self.run_editor(controller, PLAIN_SCRIPT)
        self.assert_refused_and_kept(returned, seen, PLAIN_SCRIPT)
        second = seen["preview_status"].split("\n")[1]
        self.assertTrue(second.startswith(ENGINE_PREFIX))
        reason = second[len(ENGINE_PREFIX):]
        self.assertLessEqual(len(reason), 300)
        self.assertEqual(len(reason), 300)
        self.assertTrue(reason.endswith("…"))
        self.assertTrue(reason.startswith("alpha beta alpha beta"))
        self.assertNotIn("  ", reason)

    def test_engine_text_with_markup_is_shown_literally(self) -> None:
        controller = self.controller("markup.ini")
        engine_message = "<b>Bold</b> &amp; <i>x</i> <a href='x'>link</a>"
        with patch(
            "analytics_studio.power_query_m.apply_transformations",
            side_effect=TransformationError(engine_message),
        ):
            returned, seen = self.run_editor(controller, PLAIN_SCRIPT)
        self.assert_refused_and_kept(returned, seen, PLAIN_SCRIPT)
        self.assertEqual(seen["preview_format"], Qt.TextFormat.PlainText)
        self.assertTrue(seen["preview_status"].endswith(ENGINE_PREFIX + engine_message))

    def test_internal_engine_error_shows_no_python_type_name(self) -> None:
        controller = self.controller("internal.ini")
        with patch(
            "analytics_studio.m_script_step.evaluate",
            side_effect=KeyError("secret detail"),
        ):
            returned, seen = self.run_editor(controller, PLAIN_SCRIPT)
        self.assert_refused_and_kept(returned, seen, PLAIN_SCRIPT)
        first, second = seen["preview_status"].split("\n")
        self.assertRegex(first, TRANSLATOR_LINE)
        self.assertEqual(second, ENGINE_PREFIX + "Internal evaluation error.")
        self.assertNotIn("KeyError", seen["preview_status"])
        self.assertNotIn("secret", seen["preview_status"])


class EngineWordingTests(Fb4Base):
    def test_type_names_read_in_words_on_the_editor_line_only(self) -> None:
        controller = self.controller("wording.ini")
        engine_message = "Value 'abc' for decimal_number and whole_number are not supported by this engine yet."
        with patch(
            "analytics_studio.power_query_m.apply_transformations",
            side_effect=TransformationError(engine_message),
        ):
            returned, seen = self.run_editor(controller, PLAIN_SCRIPT)
        self.assert_refused_and_kept(returned, seen, PLAIN_SCRIPT)
        second = seen["preview_status"].split("\n")[1]
        self.assertEqual(
            second,
            ENGINE_PREFIX + "Value 'abc' for decimal number and whole number are not supported by this engine yet.",
        )

    def test_store_cell_message_keeps_the_type_name(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        path = Path(temp_dir.name) / "Sales.csv"
        path.write_text("Region,Product\nabc,Pen\n", encoding="utf-8")
        steps = parse_m_query_script(
            'let\n    Source = #"Sales",\n    T = Table.TransformColumnTypes(Source, {{"Region", type number}})\nin\n    T',
            "Sales",
        )[1]
        table = apply_transformations(parse_file(path), steps)
        cell = table.rows[0]["Region"]
        self.assertEqual(cell.message, "Cannot convert value 'abc' in row 1 of column 'Region' to decimal_number.")


if __name__ == "__main__":
    unittest.main()
