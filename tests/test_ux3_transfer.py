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

    # ------------------------------------------------------------------ B1: import steps of a Load query
    def test_delete_changed_type_after_load_applies_and_types_follow_excel_and_csv(self) -> None:
        for kind in ("excel", "csv"):
            with self.subTest(kind=kind):
                controller = self._load(self._sales(kind), kind)
                _table, headers, rows = self._table(controller)
                applied, ops = self._edit_and_apply(controller, self._delete("transform_column_types"))
                self.assertTrue(applied, controller.statusMessage)
                self.assertEqual(ops, ["promote_headers"])
                table, new_headers, new_rows = self._table(controller)
                self.assertEqual(new_headers, headers)  # names stay: Promoted Headers is still there
                self.assertEqual(set(table["column_types"].values()), {"text"})  # no Changed Type step: text
                self.assertEqual(len(new_rows), len(rows))
                source = controller._project["data_sources"][0]
                self.assertEqual([s["op"] for s in source["transform_steps"]], ["promote_headers"])
                self.assertTrue(source["parser_options"].get("raw_rows") or source["parser_options"].get("has_header") is False)
                reopened = self._reopen(controller)
                reopened_table, reopened_headers, _rows = self._table(reopened)
                self.assertEqual(reopened_headers, headers)
                self.assertEqual(reopened_table["column_types"], table["column_types"])

    def test_delete_changed_type_then_promoted_headers_gives_column_n_names(self) -> None:
        for kind in ("excel", "csv"):
            with self.subTest(kind=kind):
                controller = self._load(self._sales(kind), kind)

                def mutate(dialog: TransformDataDialog) -> None:
                    self._delete("transform_column_types")(dialog)
                    self._delete("promote_headers")(dialog)

                applied, ops = self._edit_and_apply(controller, mutate)
                self.assertTrue(applied, controller.statusMessage)
                self.assertEqual(ops, [])
                _table, headers, rows = self._table(controller)
                self.assertEqual(headers, ["Column1", "Column2", "Column3"])  # the raw rows (from docs, not measured)
                self.assertEqual(len(rows), 7)  # the header row is now a data row

    def test_edit_changed_type_after_load_applies_and_the_model_column_follows(self) -> None:
        for kind in ("excel", "csv"):
            with self.subTest(kind=kind):
                controller = self._load(self._sales(kind), kind)

                def mutate(dialog: TransformDataDialog) -> None:
                    index = next(i for i, s in enumerate(dialog._steps) if s["op"] == "transform_column_types")
                    edited = copy.deepcopy(dialog._steps[index])
                    edited["columns"] = [[n, "text" if n == "Units" else t] for n, t in edited["columns"]]
                    dialog._steps[index] = edited
                    dialog._preview_candidate = apply_transformations(
                        dialog._source_candidate, dialog._steps, parameters=dialog._parameter_values(),
                        initial_types=dialog._active_source_types(),
                    )

                applied, _ops = self._edit_and_apply(controller, mutate)
                self.assertTrue(applied, controller.statusMessage)
                table, _headers, _rows = self._table(controller)
                self.assertEqual(table["column_types"]["Units"], "text")
                self.assertEqual(table["column_types"]["Amount"], "whole_number")

    def test_move_a_user_step_above_changed_type_after_load_applies(self) -> None:
        for kind in ("excel", "csv"):
            with self.subTest(kind=kind):
                controller = self._load(self._sales(kind), kind)

                def mutate(dialog: TransformDataDialog) -> None:
                    self.assertTrue(dialog._add_step({"op": "sort_rows", "column": "Units", "direction": "desc"}))
                    dialog._select_step_row(len(dialog._steps) - 1)
                    dialog._move_step(-1)

                applied, ops = self._edit_and_apply(controller, mutate)
                self.assertTrue(applied, controller.statusMessage)
                self.assertEqual(ops, ["promote_headers", "sort_rows", "transform_column_types"])
                _table, _headers, rows = self._table(controller)
                self.assertEqual([int(r["Units"]) for r in rows], [6, 5, 4, 3, 2, 1])

    # ------------------------------------------------------------------ B3: delimiter of a new CSV import
    def test_a_semicolon_csv_loads_with_its_columns_and_the_choice_is_kept(self) -> None:
        path = self._csv("semi.csv", "Region;Product;Amount\nNorth;P1;12,50\nSouth;P2;7,25\n")
        controller = self.harness.controller()
        seen = self.harness.run(controller, path, kind="csv", action="load")
        self.assertEqual(seen["nav_delimiter"], ";")
        _table, headers, rows = self._table(controller)
        self.assertEqual(headers, ["Region", "Product", "Amount"])
        self.assertEqual(len(rows), 2)
        source = controller._project["data_sources"][0]
        self.assertEqual(source["parser_options"]["delimiter"], ";")  # stored, so Refresh reads it the same way
        path.write_text("Region;Product;Amount\nNorth;P1;12,50\nSouth;P2;7,25\nEast;P3;1,00\n", encoding="utf-8")
        controller.refresh_all_sources()
        for _ in range(40):
            self.app.processEvents()
        self.assertEqual(len(controller._rows), 3)

    def test_detect_csv_delimiter(self) -> None:
        from analytics_studio.file_import import detect_csv_delimiter

        cases = {
            "comma": ("a,b,c\n1,2,3\n4,5,6\n", ","),
            "semicolon": ("a;b;c\n1;2;3\n", ";"),
            "tab": ("a\tb\n1\t2\n", "\t"),
            "pipe": ("a|b|c|d\n1|2|3|4\n", "|"),
            "semicolon with commas in quoted text": ('name;note\nAda;"x, y, z"\nLin;"p, q"\n', ";"),
            "comma with a semicolon inside text": ('name,note\nAda,"x; y"\nLin,"p; q"\n', ","),
            "one column": ("name\nAda\nLin\n", ","),
            "blank lines ignored": ("a;b\n\n1;2\n\n", ";"),
            "uneven counts fall back to comma": ("a;b\n1;2;3\n", ","),
        }
        for name, (text, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(detect_csv_delimiter(self._csv("sniff.csv", text)), expected)
        self.assertEqual(detect_csv_delimiter(self.root / "missing.csv"), ",")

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
