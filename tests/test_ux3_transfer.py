"""UX3.1: data-transfer fixes found by tools/transfer_sweep.py. Real StudioController and real dialogs, offscreen,
synthetic files in a temp folder only.

Power BI behaviour named in these tests is "from docs, not measured" (the Power BI answer check on the VM is parked).
"""

from __future__ import annotations

import copy
import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import openpyxl

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.transformations import apply_transformations
from transfer_sweep import Harness


class TransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.harness = Harness()
        self.addCleanup(self.temp_dir.cleanup)

    # ------------------------------------------------------------------ files
    def _xlsx(self, name: str, rows: list[list]) -> Path:
        path = self.root / name
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Sales"
        for row in rows:
            sheet.append(row)
        book.save(path)
        return path

    def _csv(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def _sales(self, kind: str) -> Path:
        if kind == "excel":
            return self._xlsx("sales.xlsx", [["Region", "Units", "Amount"]] + [[f"R{i % 3}", i + 1, float(i * 10)] for i in range(6)])
        return self._csv("sales.csv", "Region,Units,Amount\n" + "".join(f"R{i % 3},{i + 1},{i * 10}\n" for i in range(6)))

    def _load(self, path: Path, kind: str, **kwargs) -> StudioController:
        controller = self.harness.controller()
        self.harness.run(controller, path, kind=kind, action="load", **kwargs)
        return controller

    @staticmethod
    def _table(controller: StudioController):
        table = controller._project["model"]["tables"][0]
        candidate = controller._loaded_candidates[table["source_id"]]
        return table, list(candidate.headers), candidate.rows

    # ------------------------------------------------------------------ editor helpers
    def _edit_and_apply(self, controller: StudioController, mutate) -> tuple[bool, list[str]]:
        """Open Transform Data on the one loaded query, run mutate(dialog), Close & Apply. Returns (applied, steps listed)."""
        source_id = controller._project["data_sources"][0]["id"]
        seen: dict = {}

        def run(dialog: TransformDataDialog) -> int:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
            self.app.processEvents()
            mutate(dialog)
            seen["ops"] = [step["op"] for step in dialog._steps]
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        with (
            patch.object(TransformDataDialog, "exec", new=run),
            patch("analytics_studio.controller.QMessageBox.critical", new=self._no_box),
            patch("analytics_studio.controller.QMessageBox.warning", new=self._no_box),
        ):
            applied = controller.transform_data_dialog()
        return bool(applied), seen["ops"]

    @staticmethod
    def _no_box(_parent, title, text, *args, **kwargs):
        raise AssertionError(f"{title}: {text}")

    @staticmethod
    def _delete(op: str):
        def mutate(dialog: TransformDataDialog) -> None:
            index = next(i for i, step in enumerate(dialog._steps) if step["op"] == op)
            dialog._select_step_row(index)
            dialog._remove_step()
        return mutate

    def _reopen(self, controller: StudioController) -> StudioController:
        target = self.root / f"{id(controller)}.npa"
        self.assertTrue(controller._save_to(target))
        reopened = StudioController()
        with patch.object(StudioController, "_confirm_replace_project", return_value=True):
            self.assertTrue(reopened.open_project_path(target))
        return reopened

    # ------------------------------------------------------------------ B2: header names of an import
    def test_blank_header_cell_is_column2_in_load_and_transform_excel_and_csv(self) -> None:
        cases = {
            "excel": self._xlsx("blank.xlsx", [["Region", None, "Units"]] + [[f"R{i}", f"x{i}", i] for i in range(3)]),
            "csv": self._csv("blank.csv", "Region,,Units\nR0,x0,0\nR1,x1,1\nR2,x2,2\n"),
        }
        for kind, path in cases.items():
            with self.subTest(kind=kind):
                loaded = self._load(path, kind)
                self.assertEqual(self._table(loaded)[1], ["Region", "Column2", "Units"])
                seen = self.harness.run(self.harness.controller(), path, kind=kind, action="transform")
                self.assertEqual(next(iter(seen["queries"].values()))["headers"], ["Region", "Column2", "Units"])

    def test_merged_header_cell_second_column_is_column2(self) -> None:
        path = self.root / "merged.xlsx"
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Sales"
        sheet.append(["Region and product", None])
        sheet.append(["North", "P1"])
        sheet.merge_cells("A1:B1")
        book.save(path)
        self.assertEqual(self._table(self._load(path, "excel"))[1], ["Region and product", "Column2"])

    def test_duplicate_header_is_name_dot_1_in_load_and_the_same_as_transform(self) -> None:
        cases = {
            "excel": self._xlsx("dup.xlsx", [["Name", "Name", "Units"]] + [[f"a{i}", f"b{i}", i] for i in range(3)]),
            "csv": self._csv("dup.csv", "Name,Name,Units\na0,b0,0\na1,b1,1\na2,b2,2\n"),
        }
        for kind, path in cases.items():
            with self.subTest(kind=kind):
                loaded = self._table(self._load(path, kind))[1]
                seen = self.harness.run(self.harness.controller(), path, kind=kind, action="transform")
                transformed = next(iter(seen["queries"].values()))["headers"]
                self.assertEqual(loaded, ["Name", "Name.1", "Units"])
                self.assertEqual(loaded, transformed)

    def test_a_headerless_csv_is_column1_and_other_file_kinds_keep_their_names(self) -> None:
        headerless = parse_file(self._csv("nohdr.csv", "a,b\n1,2\n"), options={"has_header": False})
        self.assertEqual(headerless.headers, ["Column1", "Column2"])  # Csv.Document names them Column1.. (from docs, not measured)
        from analytics_studio.file_import import parse_file as parse

        json_path = self.root / "rows.json"
        json_path.write_text('[{"": 1, "b": 2}]', encoding="utf-8")
        self.assertEqual(parse(json_path).headers, ["Column 1", "b"])  # JSON keeps this app's name (not part of UX3.1)

    def test_clean_import_with_no_edit_still_closes_and_applies(self) -> None:
        for kind in ("excel", "csv"):
            with self.subTest(kind=kind):
                controller = self._load(self._sales(kind), kind)
                applied, ops = self._edit_and_apply(controller, lambda dialog: None)
                self.assertTrue(applied, controller.statusMessage)
                self.assertEqual(ops, ["promote_headers", "transform_column_types"])
                source = controller._project["data_sources"][0]
                self.assertEqual(source["transform_steps"], [])  # unchanged import steps store the plain form again
                self.assertFalse(source["parser_options"].get("raw_rows"))


if __name__ == "__main__":
    unittest.main()
