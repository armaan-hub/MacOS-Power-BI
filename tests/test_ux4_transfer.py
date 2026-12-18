"""UX4.2: data-transfer sweep round 2 fixes (real controller and dialogs, offscreen, synthetic files in a temp folder).

Power BI rules named here (all from docs, not measured; the Power BI answer check on the VM is parked):
- an Excel cell formatted with a date and a time is a Date/Time value and the Date/Time column type (DT-013);
- Table.Combine / append keeps every column of every table and fills the missing ones with null (DT-014);
- From Text/CSV detects the file origin of a new file (1252 for a Western European file) (DT-015).
"""

from __future__ import annotations

import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import openpyxl

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from PySide6.QtWidgets import QApplication, QDialog, QToolButton

from analytics_studio.file_import import IMPORT_RULES_CURRENT, ImportCandidate, detect_csv_encoding, parse_file
from analytics_studio.local_table_dialogs import AppendQueriesDialog, TransformDataDialog
from analytics_studio.query_engine import QueryError, append_candidates, append_output_type
from transfer_sweep import Harness, tables


class TransferBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.harness = Harness()
        self.addCleanup(self.temp_dir.cleanup)

    def _datetime_book(self) -> Path:
        path = self.root / "events.xlsx"
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Events"
        sheet.append(["Name", "Stamp", "Day"])
        for i in range(4):
            sheet.append([f"e{i + 1}", datetime.datetime(2024, 3, i + 1, 9 + i, 30, 15), datetime.date(2024, 3, i + 1)])
        book.save(path)
        return path


class ExcelDateTimeTests(TransferBase):
    def test_a_new_import_keeps_the_time_of_a_date_time_cell_and_types_it_datetime(self) -> None:
        path = self._datetime_book()
        controller = self.harness.controller()
        seen = self.harness.run(controller, path, kind="excel", action="load")
        self.assertTrue(seen.get("result"), self.harness.messages)
        table = next(iter(tables(controller).values()))
        self.assertEqual(table["types"]["Stamp"], "datetime")
        self.assertEqual(table["rows"][0]["Stamp"], datetime.datetime(2024, 3, 1, 9, 30, 15))
        self.assertEqual(table["rows"][3]["Stamp"], datetime.datetime(2024, 3, 4, 12, 30, 15))
        self.assertEqual(table["types"]["Day"], "date")  # a date-only cell stays a date
        self.assertEqual(table["rows"][0]["Day"], datetime.date(2024, 3, 1))

    def test_rules_1_keeps_the_date_only_value_a_saved_project_was_read_with(self) -> None:
        path = self._datetime_book()
        legacy = parse_file(path, options={"sheet_name": "Events", "header_row": 1})  # import_rules defaults to 1
        self.assertEqual(legacy.rows[0]["Stamp"], datetime.date(2024, 3, 1))
        current = parse_file(path, options={"sheet_name": "Events", "header_row": 1}, import_rules=IMPORT_RULES_CURRENT)
        self.assertEqual(current.rows[0]["Stamp"], datetime.datetime(2024, 3, 1, 9, 30, 15))


class AppendDifferentColumnsTests(TransferBase):
    def _csv(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_append_unions_the_columns_and_fills_null(self) -> None:
        first = ImportCandidate("csv", ["Region", "Units"], [{"Region": "North", "Units": "1"}], {}, [])
        second = ImportCandidate("csv", ["Region", "Units", "Extra"], [{"Region": "East", "Units": "3", "Extra": "x"}], {}, [])
        result = append_candidates([first, second])
        self.assertEqual(result.headers, ["Region", "Units", "Extra"])
        self.assertEqual(result.rows, [{"Region": "North", "Units": "1", "Extra": None}, {"Region": "East", "Units": "3", "Extra": "x"}])
        # the other way round: the extra column of the first table is null in the rows of the second
        flipped = append_candidates([second, first])
        self.assertEqual(flipped.headers, ["Region", "Units", "Extra"])
        self.assertEqual(flipped.rows[1], {"Region": "North", "Units": "1", "Extra": None})

    def test_append_matches_columns_by_name_not_by_position(self) -> None:
        first = ImportCandidate("csv", ["id", "amount"], [{"id": "N1", "amount": "10"}], {}, [])
        second = ImportCandidate("csv", ["amount", "id"], [{"amount": "20", "id": "S1"}], {}, [])
        result = append_candidates([first, second])
        self.assertEqual(result.headers, ["id", "amount"])
        self.assertEqual(result.rows, [{"id": "N1", "amount": "10"}, {"id": "S1", "amount": "20"}])

    def test_identical_schemas_append_as_before(self) -> None:
        one = ImportCandidate("csv", ["a", "b"], [{"a": "1", "b": "2"}], {}, [])
        two = ImportCandidate("csv", ["a", "b"], [{"a": "3", "b": "4"}], {}, [])
        self.assertEqual(append_candidates([one, two]).rows, [{"a": "1", "b": "2"}, {"a": "3", "b": "4"}])
        with self.assertRaises(QueryError):
            append_candidates([one])

    def test_a_column_of_one_table_keeps_that_tables_type(self) -> None:
        self.assertEqual(append_output_type({"Units": "whole_number"}, {"Units": "whole_number", "Extra": "decimal_number"}, "Extra"), "decimal_number")
        self.assertEqual(append_output_type({"Units": "whole_number"}, {"Units": "text"}, "Units"), "text")
        self.assertEqual(append_output_type({"Units": "whole_number"}, {"Units": "whole_number"}, "Units"), "whole_number")

    def test_the_append_dialog_in_the_editor_creates_the_query_and_it_survives_refresh(self) -> None:
        controller = self.harness.controller()
        first = self._csv("first.csv", "Region,Units\nNorth,1\nSouth,2\n")
        second = self._csv("second.csv", "Region,Units,Extra\nEast,3,x\nWest,4,y\n")
        for path in (first, second):
            self.assertTrue(self.harness.run(controller, path, kind="csv", action="load").get("result"), self.harness.messages)
        ids = {name: table["source_id"] for name, table in tables(controller).items()}

        def accept_append(dialog: AppendQueriesDialog) -> QDialog.DialogCode:
            dialog.first_combo.setCurrentIndex(dialog.first_combo.findData(ids["first"]))
            dialog.second_combo.setCurrentIndex(dialog.second_combo.findData(ids["second"]))
            dialog.query_name_edit.setText("Appended")
            dialog._accept_query()
            self.assertEqual(dialog.error_label.text(), "")
            return QDialog.DialogCode.Accepted if dialog.candidate is not None else QDialog.DialogCode.Rejected

        def editor(dialog: TransformDataDialog) -> QDialog.DialogCode:
            button = dialog.findChild(QToolButton, "powerQueryAppendQueriesButton")
            with patch.object(AppendQueriesDialog, "exec", new=accept_append):
                button.click()
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=editor):
            self.assertTrue(controller.transform_data_dialog(), controller.statusMessage)
        appended = tables(controller)["Appended"]
        self.assertEqual(appended["headers"], ["Region", "Units", "Extra"])
        self.assertEqual([row["Extra"] for row in appended["rows"]], [None, None, "x", "y"])
        self.assertEqual(appended["types"]["Units"], "whole_number")
        controller.refresh_all_sources()
        self.app.processEvents()
        self.assertEqual(tables(controller)["Appended"]["headers"], ["Region", "Units", "Extra"])


class CsvFileOriginTests(TransferBase):
    def test_detect_csv_encoding(self) -> None:
        cases = {
            "ascii.csv": (b"A,B\n1,2\n", "utf-8-sig"),
            "utf8.csv": ("Name\nRen\u00e9\n".encode("utf-8"), "utf-8-sig"),
            "bom.csv": (b"\xef\xbb\xbfName\nx\n", "utf-8-sig"),
            "cp1252.csv": ("Name\nRen\u00e9\n".encode("cp1252"), "cp1252"),
            "utf16.csv": ("Name\nx\n".encode("utf-16"), "utf-16"),
        }
        for name, (blob, expected) in cases.items():
            path = self.root / name
            path.write_bytes(blob)
            self.assertEqual(detect_csv_encoding(path), expected, name)

    def test_a_windows_1252_file_loads_with_its_accents_and_the_origin_is_stored(self) -> None:
        path = self.root / "latin.csv"
        path.write_bytes("Name,City\nRen\u00e9,Z\u00fcrich\nJos\u00e9,M\u00e1laga\n".encode("cp1252"))
        controller = self.harness.controller()
        seen = self.harness.run(controller, path, kind="csv", action="load")
        self.assertTrue(seen.get("result"), (seen.get("nav_error"), self.harness.messages))
        table = next(iter(tables(controller).values()))
        self.assertEqual([row["Name"] for row in table["rows"]], ["Ren\u00e9", "Jos\u00e9"])
        self.assertEqual(controller._project["data_sources"][0]["parser_options"]["encoding"], "cp1252")

    def test_a_utf8_file_still_starts_with_utf8(self) -> None:
        path = self.root / "utf8.csv"
        path.write_text("Name,City\nRen\u00e9,Z\u00fcrich\n", encoding="utf-8")
        controller = self.harness.controller()
        self.assertTrue(self.harness.run(controller, path, kind="csv", action="load").get("result"))
        self.assertEqual(controller._project["data_sources"][0]["parser_options"]["encoding"], "utf-8-sig")


if __name__ == "__main__":
    unittest.main()
