"""CALCERR1: calculated-column formulas refuse in plain sentences, never with a raw Python message."""

from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio.calculated_column_dialog import CalculatedColumnDialog
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.measures import MeasureError, evaluate_calculated_columns

RAW_MARKERS = (
    "Traceback",
    "unpack",
    "NoneType",
    "RecursionError",
    "Decimal(",
    "<class",
    "object at",
    "('",
    "(('",
    "KeyError",
    "IndexError",
    "AttributeError",
    "TypeError",
)

TEXT_RESULT = "A calculated column can only return numbers or True/False for now."


class CalculatedColumnRawErrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source_path = self.root / "Sales.csv"
        self.source_path.write_text(
            "Amount,Name,Qty\n10,Alpha,2\n-5,Beta,0\n,Gamma,4\n", encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def loaded_controller(self) -> StudioController:
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        controller = StudioController(self.app, settings)
        self.assertTrue(controller._commit_import(
            self.source_path, parse_file(self.source_path)
        ))
        return controller

    def assertPlainSentence(self, message: str) -> None:
        self.assertTrue(message, "expected a refusal sentence")
        self.assertTrue(message.endswith("."), message)
        for marker in RAW_MARKERS:
            self.assertNotIn(marker, message)

    def assertSaveRefuses(self, formula: str, expected: str | None = None) -> None:
        controller = self.loaded_controller()
        before = copy.deepcopy(controller._project)
        with patch.object(QMessageBox, "warning", return_value=0):
            message = controller.save_calculated_column("Probe", formula)
        self.assertPlainSentence(message)
        if expected is not None:
            self.assertEqual(message, expected)
        self.assertEqual(controller.statusMessage, f"Could not update calculated column: {message}")
        self.assertEqual(controller._project, before, "a refused formula must leave the project unchanged")
        validated = controller.validate_calculated_column("Probe", formula)
        self.assertEqual(validated, message)

    def test_if_with_text_results_refuses_in_plain_sentence(self) -> None:
        self.assertSaveRefuses('IF(Sales[Amount] < 0, "Credit", "Invoice")', TEXT_RESULT)

    def test_switch_with_text_results_refuses_in_plain_sentence(self) -> None:
        self.assertSaveRefuses('SWITCH(TRUE(), Sales[Amount] < 0, "Credit", "Invoice")', TEXT_RESULT)

    def test_bare_text_literal_refuses_in_plain_sentence(self) -> None:
        self.assertSaveRefuses('"hello"', TEXT_RESULT)

    def test_text_concatenation_refuses_in_plain_sentence(self) -> None:
        self.assertSaveRefuses('"a" & "b"')

    def test_text_concatenation_with_column_refuses_in_plain_sentence(self) -> None:
        self.assertSaveRefuses('Sales[Name] & "x"')

    def test_var_block_refuses_in_plain_sentence(self) -> None:
        self.assertSaveRefuses("VAR a = 1 RETURN a", "VAR is not supported in calculated columns for now.")

    def test_var_block_with_text_refuses_in_plain_sentence(self) -> None:
        self.assertSaveRefuses('VAR a = "x" RETURN a')

    def test_in_operator_refuses_in_plain_sentence(self) -> None:
        self.assertSaveRefuses("Sales[Amount] IN {1, 2}", "IN is not supported in calculated columns for now.")

    def test_table_constructor_refuses_in_plain_sentence(self) -> None:
        self.assertSaveRefuses("{1, 2, 3}", "Table constructors ({...}) are not supported in calculated columns.")

    def test_deeply_nested_parentheses_refuse_in_plain_sentence(self) -> None:
        formula = "(" * 300 + "1" + ")" * 300
        self.assertSaveRefuses(formula, "This formula is nested too deeply for a calculated column.")

    def test_nested_formula_refuses_in_dialog_with_plain_sentence(self) -> None:
        dialog = CalculatedColumnDialog([])
        dialog.name_edit.setText("Deep")
        dialog.expression_edit.setPlainText("(" * 300 + "1" + ")" * 300)
        dialog._accept_column()
        self.assertEqual(
            dialog.error_label.text(),
            "This formula is nested too deeply for a calculated column.",
        )
        self.assertNotEqual(dialog.result(), dialog.DialogCode.Accepted)

    def test_text_formula_in_dialog_is_accepted_then_refused_by_controller(self) -> None:
        dialog = CalculatedColumnDialog([])
        dialog.name_edit.setText("Label")
        dialog.expression_edit.setPlainText('IF(Sales[Amount] < 0, "Credit", "Invoice")')
        dialog._accept_column()
        self.assertEqual(dialog.error_label.text(), "")
        self.assertPlainSentence(
            self.loaded_controller().save_calculated_column("Label", dialog._accepted_column["expression"])
        )

    def test_refresh_of_stored_text_formula_refuses_in_plain_sentence(self) -> None:
        # Project open only checks the saved shape, so a stored text formula reaches refresh.
        stored = [{"name": "Label", "expression": 'IF(Sales[Amount] < 0, "Credit", "Invoice")'}]
        headers, rows = ["Amount", "Name", "Qty"], [{"Amount": "10", "Name": "Alpha", "Qty": "2"}]
        with self.assertRaises(MeasureError) as caught:
            evaluate_calculated_columns(stored, rows, headers, "Sales")
        self.assertPlainSentence(str(caught.exception))
        self.assertEqual(str(caught.exception), TEXT_RESULT)

    def test_refresh_of_stored_var_formula_refuses_in_plain_sentence(self) -> None:
        stored = [{"name": "Probe", "expression": "VAR a = 1 RETURN a"}]
        with self.assertRaises(MeasureError) as caught:
            evaluate_calculated_columns(stored, [{"Amount": "10"}], ["Amount"], "Sales")
        self.assertPlainSentence(str(caught.exception))

    def test_existing_refusal_wording_is_unchanged(self) -> None:
        # A text column read in a comparison already refused cleanly; the wording stays.
        with self.assertRaises(MeasureError) as caught:
            evaluate_calculated_columns(
                [{"name": "Probe", "expression": 'Sales[Name] = "Alpha"'}],
                [{"Amount": "10", "Name": "Alpha", "Qty": "2"}],
                ["Amount", "Name", "Qty"],
                "Sales",
            )
        self.assertEqual(
            str(caught.exception),
            "Column 'Name' contains a non-numeric value at row 1.",
        )

    def test_numeric_and_boolean_formulas_still_save(self) -> None:
        controller = self.loaded_controller()
        self.assertEqual(controller.save_calculated_column("Double", "Sales[Amount] * 2"), "")
        self.assertEqual(controller.save_calculated_column("Flag", "Sales[Amount] < 0"), "")


if __name__ == "__main__":
    unittest.main()
