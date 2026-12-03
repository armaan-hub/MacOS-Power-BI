"""CC1: a Custom Column formula that draws a random value is refused in the dialog, never stored.

The Custom Column dialog (CustomColumnDialog, launched by TransformDataDialog._launch_custom_column_dialog) checks the
typed formula with TransformDataDialog._validate_custom_column_draft. A formula that calls a volatile function
(Number.Random, Text.NewGuid) gives a different value on each run, so the check refuses it with the same text the
Advanced Editor uses (VOLATILE_SCRIPT_REFUSAL), keeps the dialog open with its text, and stores nothing. A stable
formula is accepted, and a volatile step that is already stored still opens, can be edited and can be deleted.

Everything is offscreen: CustomColumnDialog.exec is replaced by a function that types the name and formula, presses OK
through the dialog's own _accept_column, and reports what happened. QMessageBox fails any call, so no window opens.
"""

from __future__ import annotations

import os
import tempfile
from copy import deepcopy
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import CustomColumnDialog, TransformDataDialog

VOLATILE_REFUSAL = "This script gives a different result each time it runs. It cannot be used as an applied step."
CSV_TEXT = "Product,Units\nWidget,2\npear,1\nberry,3\n"
VOLATILE_FORMULAS = (
    "Number.Random()",
    "Text.From(Number.Random())",
    "Text.NewGuid()",
    'if Number.Random() < 0.95 then "a" else "b"',
)
STABLE_FORMULA = 'if [Units] > 1 then "many" else "one"'


class Cc1Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["CC1 random custom column tests"])

    def setUp(self) -> None:
        # Any message box or modal call fails the test instead of blocking the run.
        for name in ("question", "warning", "critical", "information"):
            patcher = patch.object(QMessageBox, name, side_effect=AssertionError(f"unexpected QMessageBox.{name}"))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.source_path = Path(self.temp_dir.name) / "Products.csv"
        self.source_path.write_text(CSV_TEXT, encoding="utf-8")
        self.raw = parse_file(self.source_path)

    def tearDown(self) -> None:
        for widget in list(QApplication.topLevelWidgets()):
            if isinstance(widget, QDialog) and widget.isVisible():
                widget.reject()
        self.app.processEvents()

    def dialog(self, steps: list[dict] | None = None) -> TransformDataDialog:
        return TransformDataDialog(self.raw, steps=steps)

    def launch(self, dialog: TransformDataDialog, name: str, expression: str,
               editing_index: int | None = None) -> tuple[bool, dict]:
        """Open the real Custom Column dialog, type name and formula, press OK, and report what the dialog did."""
        seen: dict = {}

        def typed_exec(self_dialog: CustomColumnDialog) -> int:
            self_dialog.name_edit.setText(name)
            self_dialog.expression_edit.setPlainText(expression)
            self_dialog._accept_column()
            seen["accepted"] = self_dialog.result() == QDialog.DialogCode.Accepted
            seen["error"] = self_dialog.error_label.text()
            seen["error_shown"] = not self_dialog.error_label.isHidden()
            seen["expression_text"] = self_dialog.expression_edit.toPlainText()
            seen["still_open"] = self_dialog.isVisible() or not seen["accepted"]
            return self_dialog.result()

        with patch.object(CustomColumnDialog, "exec", typed_exec):
            returned = dialog._launch_custom_column_dialog(editing_index)
        return returned, seen

    def assert_refused_and_kept(self, dialog: TransformDataDialog, returned: bool, seen: dict,
                                expression: str, steps_before: list[dict]) -> None:
        self.assertFalse(returned)
        self.assertFalse(seen["accepted"], "the dialog accepted a volatile formula")
        self.assertTrue(seen["still_open"], "the dialog closed on a refused formula")
        self.assertTrue(seen["error_shown"])
        self.assertEqual(seen["error"], VOLATILE_REFUSAL)
        self.assertEqual(seen["expression_text"], expression, "the typed formula was lost")
        self.assertEqual(dialog._steps, steps_before, "a refused formula was stored")


class VolatileNewCustomColumnTests(Cc1Base):
    def test_volatile_formulas_are_refused_with_the_dialog_kept_open(self) -> None:
        for expression in VOLATILE_FORMULAS:
            with self.subTest(expression=expression):
                dialog = self.dialog()
                before = list(dialog._steps)
                returned, seen = self.launch(dialog, "Draw", expression)
                self.assert_refused_and_kept(dialog, returned, seen, expression, before)
                dialog.deleteLater()

    def test_095_case_repeated_twenty_times_is_never_stored(self) -> None:
        expression = 'if Number.Random() < 0.95 then "a" else "b"'
        for repeat in range(20):
            with self.subTest(repeat=repeat):
                dialog = self.dialog()
                returned, seen = self.launch(dialog, "Pick", expression)
                self.assertFalse(returned)
                self.assertEqual(seen["error"], VOLATILE_REFUSAL)
                self.assertEqual(dialog._steps, [])
                dialog.deleteLater()

    def test_stable_formula_is_accepted_and_stored(self) -> None:
        dialog = self.dialog()
        returned, seen = self.launch(dialog, "Size", STABLE_FORMULA)
        self.assertTrue(returned)
        self.assertTrue(seen["accepted"])
        self.assertEqual(len(dialog._steps), 1)
        self.assertEqual(dialog._steps[0]["op"], "add_custom_column")
        self.assertEqual(dialog._steps[0]["name"], "Size")
        self.assertEqual(dialog._steps[0]["expression"], STABLE_FORMULA)
        self.assertEqual([row["Size"] for row in dialog._preview_candidate.rows], ["many", "one", "many"])
        dialog.deleteLater()


class StoredVolatileStepTests(Cc1Base):
    def stored_volatile(self) -> list[dict]:
        return [{"op": "add_custom_column", "name": "Draw", "expression": "Number.Random()", "output_type": "decimal_number"}]

    def test_stored_volatile_step_still_opens_and_can_be_edited_to_a_stable_formula(self) -> None:
        dialog = self.dialog(self.stored_volatile())
        self.assertEqual(len(dialog._steps), 1)
        dialog._select_step_row(0)  # the Applied Steps gear selects the row before it opens the dialog
        returned, seen = self.launch(dialog, "Draw", "[Units] * 2", editing_index=0)
        self.assertTrue(returned, seen)
        self.assertEqual(dialog._steps[0]["expression"], "[Units] * 2")
        self.assertNotIn("Number.Random", dialog._steps[0]["expression"])
        dialog.deleteLater()

    def test_stored_volatile_step_edit_to_another_volatile_formula_is_refused_and_unchanged(self) -> None:
        stored = self.stored_volatile()
        dialog = self.dialog(stored)
        dialog._select_step_row(0)
        returned, seen = self.launch(dialog, "Draw", "Text.NewGuid()", editing_index=0)
        self.assertFalse(returned)
        self.assertEqual(seen["error"], VOLATILE_REFUSAL)
        self.assertEqual(dialog._steps, stored, "the refused edit changed the stored step")
        dialog.deleteLater()

    def test_stored_volatile_step_can_be_deleted(self) -> None:
        dialog = self.dialog(self.stored_volatile())
        dialog._select_step_row(0)
        dialog._remove_step()
        self.assertEqual(dialog._steps, [])
        dialog.deleteLater()


class FormulaBarEditTests(Cc1Base):
    """The Applied Steps formula bar edits a step's M expression, so it must refuse a random draw too."""

    def bar_edit(self, dialog: TransformDataDialog, old: str, new: str) -> None:
        dialog._select_step_row(0)
        dialog._refresh_formula_bar()
        self.assertIn(old, dialog.formula_bar.text())
        dialog.formula_bar.setText(dialog.formula_bar.text().replace(old, new))
        dialog._apply_formula_bar()

    def test_formula_bar_volatile_edit_is_refused_and_not_stored(self) -> None:
        stored = [{"op": "add_custom_column", "name": "Draw", "expression": "[Product]", "output_type": "text"}]
        dialog = self.dialog(stored)
        before = deepcopy(dialog._steps)
        self.bar_edit(dialog, "[Product]", "Text.From(Number.Random())")
        self.assertEqual(dialog._steps, before, "the formula bar stored a random draw")
        self.assertEqual(dialog.error_label.text(), VOLATILE_REFUSAL)
        dialog.deleteLater()

    def test_formula_bar_stable_edit_is_stored(self) -> None:
        dialog = self.dialog([
            {"op": "add_custom_column", "name": "Draw", "expression": "[Product]", "output_type": "text"},
        ])
        self.bar_edit(dialog, "[Product]", "Text.Upper([Product])")
        self.assertEqual(dialog._steps[0]["expression"], "Text.Upper([Product])")
        dialog.deleteLater()


class RandomStepPresentTests(Cc1Base):
    """A random step already in the list must not refuse other steps: only the step being added or edited is checked."""

    def steps_with_random(self) -> list[dict]:
        return [
            {"op": "add_custom_column", "name": "Draw", "expression": "Number.Random()", "output_type": "decimal_number"},
            {"op": "add_custom_column", "name": "Size", "expression": "[Units] * 2", "output_type": "decimal_number"},
        ]

    def test_stable_add_is_accepted_when_a_random_step_is_present(self) -> None:
        dialog = self.dialog(self.steps_with_random())
        returned, seen = self.launch(dialog, "Tag", 'if [Units] > 1 then "many" else "one"')
        self.assertTrue(returned, seen)
        self.assertEqual(len(dialog._steps), 3)
        self.assertEqual(dialog._steps[-1]["name"], "Tag")
        dialog.deleteLater()

    def test_stable_edit_of_another_step_is_accepted_when_a_random_step_is_present(self) -> None:
        dialog = self.dialog(self.steps_with_random())
        dialog._select_step_row(1)
        returned, seen = self.launch(dialog, "Size", "[Units] + 1", editing_index=1)
        self.assertTrue(returned, seen)
        self.assertEqual(dialog._steps[1]["expression"], "[Units] + 1")
        self.assertEqual(dialog._steps[0]["expression"], "Number.Random()")
        dialog.deleteLater()

    def test_stable_update_button_is_accepted_when_a_random_step_is_present(self) -> None:
        dialog = self.dialog(self.steps_with_random())
        dialog._select_step_row(1)
        self.assertTrue(dialog.update_button.isEnabled())
        dialog.custom_expression_edit.setPlainText("[Units] + 3")
        dialog.update_button.click()
        self.assertEqual(dialog._steps[1]["expression"], "[Units] + 3")
        self.assertEqual(dialog._steps[0]["expression"], "Number.Random()")
        dialog.deleteLater()

    def test_random_update_button_is_refused_and_not_stored(self) -> None:
        dialog = self.dialog(self.steps_with_random())
        dialog._select_step_row(1)
        self.assertTrue(dialog.update_button.isEnabled())
        before = deepcopy(dialog._steps)
        dialog.custom_expression_edit.setPlainText('if Number.Random() < 0.95 then "a" else "b"')
        dialog.update_button.click()
        self.assertEqual(dialog._steps, before, "the Update button stored a random draw")
        self.assertEqual(dialog.error_label.text(), VOLATILE_REFUSAL)
        dialog.deleteLater()

    def test_random_add_after_a_random_step_is_still_refused(self) -> None:
        dialog = self.dialog(self.steps_with_random())
        before = deepcopy(dialog._steps)
        returned, seen = self.launch(dialog, "Pick", "Number.Random()")
        self.assertFalse(returned)
        self.assertEqual(seen["error"], VOLATILE_REFUSAL)
        self.assertEqual(dialog._steps, before)
        dialog.deleteLater()

    def test_stable_formula_bar_edit_is_accepted_when_a_random_step_is_present(self) -> None:
        # The stable step comes first: the M text of a step after a Number.Random column has no inferred type (an
        # existing limit of the formula bar), so the bar shows this step only when it sits before the random one.
        steps = [
            {"op": "add_custom_column", "name": "Label", "expression": "[Product]", "output_type": "text"},
            {"op": "add_custom_column", "name": "Draw", "expression": "Number.Random()", "output_type": "decimal_number"},
        ]
        dialog = self.dialog(steps)
        dialog._select_step_row(0)
        dialog._refresh_formula_bar()
        text = dialog.formula_bar.text()
        self.assertIn("[Product]", text)
        dialog.formula_bar.setText(text.replace("[Product]", "Text.Upper([Product])"))
        dialog._apply_formula_bar()
        self.assertEqual(dialog._steps[0]["expression"], "Text.Upper([Product])")
        self.assertEqual(dialog._steps[1]["expression"], "Number.Random()")
        self.assertEqual(dialog.error_label.text(), "")
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()


class DrawCheckOnlyWhenNeededTests(Cc1Base):
    """The draw check runs only when the counter moved; the normal (nothing random) case runs no extra application."""

    def no_draw_check(self):
        return patch.object(
            TransformDataDialog, "_steps_draw_random",
            side_effect=AssertionError("the draw check ran for a step that draws nothing"),
        )

    def test_stable_add_runs_no_extra_draw_check(self) -> None:
        dialog = self.dialog()
        with self.no_draw_check():
            returned, seen = self.launch(dialog, "Size", STABLE_FORMULA)
        self.assertTrue(returned, seen)
        dialog.deleteLater()

    def test_stable_formula_bar_edit_runs_no_extra_draw_check(self) -> None:
        dialog = self.dialog([
            {"op": "add_custom_column", "name": "Label", "expression": "[Product]", "output_type": "text"},
        ])
        dialog._select_step_row(0)
        dialog._refresh_formula_bar()
        dialog.formula_bar.setText(dialog.formula_bar.text().replace("[Product]", "Text.Upper([Product])"))
        with self.no_draw_check():
            dialog._apply_formula_bar()
        self.assertEqual(dialog._steps[0]["expression"], "Text.Upper([Product])")
        dialog.deleteLater()

    def test_stable_update_button_runs_no_extra_draw_check(self) -> None:
        dialog = self.dialog([
            {"op": "add_custom_column", "name": "Label", "expression": "[Product]", "output_type": "text"},
        ])
        dialog._select_step_row(0)
        dialog.custom_expression_edit.setPlainText("Text.Upper([Product])")
        with self.no_draw_check():
            dialog.update_button.click()
        self.assertEqual(dialog._steps[0]["expression"], "Text.Upper([Product])")
        dialog.deleteLater()


class SparseHelperFormulaBarTests(Cc1Base):
    """A formula-bar edit after a removed sparse helper must check the edited step at its new index."""

    def test_random_formula_bar_edit_after_sparse_helper_is_refused(self) -> None:
        steps = [
            {"op": "m_sparse_boundary_helper", "name": "FilterNullAndWhitespace"},
            {"op": "remove_sparse_top_rows"},
        ]
        dialog = self.dialog(steps)
        before = deepcopy(dialog._steps)
        dialog._select_step_row(1)
        dialog.formula_bar.setText('Table.AddColumn(Source, "R", each Text.From(Number.Random()), type text)')
        dialog._apply_formula_bar()
        self.assertEqual(dialog._steps, before, "a random formula after a removed sparse helper was stored")
        self.assertEqual(dialog.error_label.text(), VOLATILE_REFUSAL)
        dialog.deleteLater()
