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

import openpyxl

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from PySide6.QtWidgets import QApplication

from analytics_studio.file_import import IMPORT_RULES_CURRENT, parse_file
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


if __name__ == "__main__":
    unittest.main()
