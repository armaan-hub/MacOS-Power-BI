"""UX1.10: the Custom Column dialog shows the syntax error with its place, marks it, defaults the name and says why
"Add column" is disabled. Synthetic data only; runs offscreen."""

from __future__ import annotations

import unittest

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QTextCharFormat
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from analytics_studio.app_theme import LIGHT_TOKENS
from analytics_studio.local_table_dialogs import CustomColumnDialog
from analytics_studio.m_custom_column import compile_m_formula, evaluate_m_formula

OK_TEXT = "No syntax errors have been detected."
BROKEN = 'if [Rate] = (null) then "0%" else "5%'
FIXED = BROKEN + '"'


def _discard(dialog: CustomColumnDialog) -> None:
    dialog.hide()
    dialog.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()


class TestUX110CustomColumnErrors(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls) -> None:
        for widget in list(QApplication.topLevelWidgets()):
            widget.close()
        cls.app.processEvents()

    def setUp(self) -> None:
        self.dialog = CustomColumnDialog(["Rate", "Qty"])
        self.dialog.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        _discard(self.dialog)
        self.app.processEvents()

    def _type(self, text: str) -> None:
        self.dialog.expression_edit.setFocus()
        QTest.keyClicks(self.dialog.expression_edit, text)
        self.app.processEvents()

    def test_default_name_is_custom_then_custom_one_when_taken(self) -> None:
        for columns, expected in [
            (["Rate"], "Custom"),
            (["Rate", "Custom"], "Custom.1"),
            (["Custom", "Custom.1"], "Custom.2"),
        ]:
            with self.subTest(columns=columns):
                dialog = CustomColumnDialog(columns)
                self.assertEqual(dialog.name_edit.text(), expected)
                _discard(dialog)

    def test_missing_quote_shows_red_message_with_place_and_marker(self) -> None:
        dialog = self.dialog
        dialog.expression_edit.setPlainText(BROKEN)
        self.app.processEvents()
        column = BROKEN.rindex('"') + 1
        status = dialog.syntax_status_label
        self.assertIn("Unterminated text literal", status.text())
        self.assertIn(f"(line 1, column {column})", status.text())
        self.assertIn(LIGHT_TOKENS["error"], status.styleSheet())

        selections = dialog.expression_edit.extraSelections()
        self.assertEqual(len(selections), 1)
        self.assertEqual(selections[0].cursor.selectionStart(), BROKEN.rindex('"'))
        self.assertEqual(
            selections[0].format.underlineStyle(), QTextCharFormat.UnderlineStyle.WaveUnderline
        )
        self.assertEqual(selections[0].format.underlineColor(), QColor(LIGHT_TOKENS["error"]))

        self.assertIsNotNone(dialog.show_error_button)
        self.assertFalse(dialog.show_error_button.isHidden())
        dialog.show_error_button.click()
        self.assertEqual(dialog.expression_edit.textCursor().position(), BROKEN.rindex('"'))

        self.assertFalse(dialog.save_button.isEnabled())
        self.assertFalse(dialog.save_reason_label.isHidden())
        self.assertEqual(dialog.save_reason_label.text(), "Fix the syntax error to add the column.")

    def test_fixing_the_quote_clears_the_error_and_enables_add(self) -> None:
        dialog = self.dialog
        dialog.expression_edit.setPlainText(BROKEN)
        self.app.processEvents()
        dialog.expression_edit.setPlainText(FIXED)
        self.app.processEvents()
        self.assertEqual(dialog.syntax_status_label.text(), OK_TEXT)
        self.assertEqual(dialog.expression_edit.extraSelections(), [])
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertTrue(dialog.save_reason_label.isHidden())
        self.assertTrue(dialog.show_error_button.isHidden())

    def test_empty_name_and_duplicate_name_say_why_add_is_disabled(self) -> None:
        dialog = self.dialog
        dialog.expression_edit.setPlainText(FIXED)
        self.app.processEvents()
        dialog.name_edit.setText("")
        self.app.processEvents()
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertFalse(dialog.save_reason_label.isHidden())
        self.assertEqual(dialog.save_reason_label.text(), "Enter a column name.")
        dialog.name_edit.setText("Rate")
        self.app.processEvents()
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertEqual(dialog.save_reason_label.text(), "A column with this name already exists.")
        dialog.name_edit.setText("Rate 2")
        self.app.processEvents()
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertTrue(dialog.save_reason_label.isHidden())

    def test_formulas_power_bi_accepts_compile_and_evaluate_like_the_engine(self) -> None:
        rows = [{"Rate": None}, {"Rate": 0}, {"Rate": 4}]
        cases = [
            ('if [Rate] = null then "0%" else "5%"', ["0%", "5%", "5%"]),
            ('if [Rate] = (null) then "0%" else "5%"', ["0%", "5%", "5%"]),
            ("if ([Rate] = null) then 0 else 1", [0, 1, 1]),
            ('if [Rate] <> null and [Rate] > 0 then "yes" else "no"', ["no", "no", "yes"]),
            ("[Rate] ?? 0", [0, 0, 4]),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                dialog = CustomColumnDialog(["Rate"])
                dialog.expression_edit.setPlainText(formula)
                self.app.processEvents()
                self.assertTrue(dialog.save_button.isEnabled(), dialog.syntax_status_label.text())
                compiled = compile_m_formula(formula)
                self.assertEqual([evaluate_m_formula(compiled, row) for row in rows], expected)
                _discard(dialog)

    def test_typing_a_pair_inserts_the_closer_and_typing_the_closer_steps_over_it(self) -> None:
        dialog = self.dialog
        cases = [('"', '"', '"'), ("(", ")", ")"), ("[", "]", "]"), ("{", "}", "}")]
        for opener, closer, typed_closer in cases:
            with self.subTest(opener=opener):
                dialog.expression_edit.setPlainText("")
                self._type(opener)
                self.assertEqual(dialog.expression_edit.toPlainText(), opener + closer)
                self.assertEqual(dialog.expression_edit.textCursor().position(), 1)
                self._type("x")
                self.assertEqual(dialog.expression_edit.toPlainText(), opener + "x" + closer)
                dialog.expression_edit.setPlainText("")
                self._type(opener)
                self._type(typed_closer)
                self.assertEqual(dialog.expression_edit.toPlainText(), opener + closer)
                self.assertEqual(dialog.expression_edit.textCursor().position(), 2)

    def test_backspace_after_an_opener_removes_the_pair(self) -> None:
        dialog = self.dialog
        for opener, closer in [('"', '"'), ("(", ")"), ("[", "]"), ("{", "}")]:
            with self.subTest(opener=opener):
                dialog.expression_edit.setPlainText("")
                self._type(opener)
                QTest.keyClick(dialog.expression_edit, Qt.Key.Key_Backspace)
                self.app.processEvents()
                self.assertEqual(dialog.expression_edit.toPlainText(), "")


if __name__ == "__main__":
    unittest.main()
