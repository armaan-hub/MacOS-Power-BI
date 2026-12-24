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
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import openpyxl

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_values import is_cell_error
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

    def test_duplicate_header_is_name_name_1_in_a_new_import(self) -> None:
        # UX4.1 (DT-006): a table imported by this build (import rules 2) names a repeated header Name, Name_1, the measured answer of
        # Table.PromoteHeaders (tests/pq_promote_headers_answers.json h0128: `a`, `a_1`). A project saved before keeps `Name_2` (rules 1,
        # tests/test_ux4_import_rules.py).
        cases = {
            "excel": self._xlsx("dup.xlsx", [["Name", "Name", "Units"]] + [[f"a{i}", f"b{i}", i] for i in range(3)]),
            "csv": self._csv("dup.csv", "Name,Name,Units\na0,b0,0\na1,b1,1\na2,b2,2\n"),
        }
        for kind, path in cases.items():
            with self.subTest(kind=kind):
                self.assertEqual(self._table(self._load(path, kind))[1], ["Name", "Name_1", "Units"])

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

    # ------------------------------------------------------------------ UX3.2: DT-002 an errored step is kept, not refused
    def _in_editor(self, controller: StudioController, mutate) -> dict:
        """Open Transform Data on the one loaded query and run mutate(dialog, seen); a Close & Apply refusal box is captured."""
        source_id = controller._project["data_sources"][0]["id"]
        seen: dict = {"boxes": []}

        def run(dialog: TransformDataDialog) -> int:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
            self.app.processEvents()
            mutate(dialog, seen)
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        def box(_parent, title, text, *args, **kwargs):
            seen["boxes"].append(text)

        with (
            patch.object(TransformDataDialog, "exec", new=run),
            patch("analytics_studio.local_table_dialogs.QMessageBox.warning", new=box),  # the same class the controller uses
            patch("analytics_studio.controller.QMessageBox.critical", new=self._no_box),
        ):
            seen["applied"] = bool(controller.transform_data_dialog())
        return seen

    def test_delete_promoted_headers_keeps_the_later_step_as_an_errored_step_and_close_and_apply_refuses(self) -> None:
        """From docs, not measured: Power BI lets the user delete a step a later step needs; the later step then shows the error."""
        for kind in ("excel", "csv"):
            with self.subTest(kind=kind):
                controller = self._load(self._sales(kind), kind)
                before_table, before_headers, before_rows = self._table(controller)
                before_steps = copy.deepcopy(controller._project["data_sources"][0]["transform_steps"])

                def mutate(dialog: TransformDataDialog, seen: dict) -> None:
                    self._delete("promote_headers")(dialog)
                    seen["ops"] = [step["op"] for step in dialog._steps]
                    seen["error"] = dialog._step_error
                    seen["label"] = dialog.error_label.text()
                    seen["label_visible"] = dialog.error_label.isVisibleTo(dialog)
                    dialog._select_step_row(0)
                    seen["preview_headers"] = list(dialog._selected_preview_candidate().headers)
                    seen["preview_text"] = str(dialog._selected_preview_candidate().rows[0]["Error"])
                    seen["row_tip"] = dialog.step_list.item(dialog._row_of_step(0)).toolTip()
                    dialog._accept_candidate()
                    seen["accepted"] = dialog.accepted_queries is not None

                seen = self._in_editor(controller, mutate)
                self.assertEqual(seen["ops"], ["transform_column_types"])  # the delete was not refused
                self.assertEqual(seen["error"][0], 0)
                self.assertIn("Region", seen["error"][1])
                self.assertIn("wasn't found", seen["label"])  # UX16.3 OI-308 (expectation change, listed apart)
                self.assertTrue(seen["label_visible"])
                self.assertEqual(seen["preview_headers"], ["Error"])  # the error text, not rows
                self.assertIn("Region", seen["preview_text"])
                self.assertIn("Region", seen["row_tip"])
                self.assertFalse(seen["accepted"])
                self.assertFalse(seen["applied"])
                self.assertEqual(len(seen["boxes"]), 1)
                self.assertIn("Changed Type", seen["boxes"][0])  # names the step
                self.assertIn("Nothing was changed", seen["boxes"][0])
                after_table, after_headers, after_rows = self._table(controller)  # nothing stored
                self.assertEqual(after_headers, before_headers)
                self.assertEqual(after_rows, before_rows)
                self.assertEqual(after_table["column_types"], before_table["column_types"])
                self.assertEqual(controller._project["data_sources"][0]["transform_steps"], before_steps)

    def test_deleting_the_errored_step_makes_the_query_apply_again(self) -> None:
        for kind in ("excel", "csv"):
            with self.subTest(kind=kind):
                controller = self._load(self._sales(kind), kind)

                def mutate(dialog: TransformDataDialog, seen: dict) -> None:
                    self._delete("promote_headers")(dialog)
                    self.assertIsNotNone(dialog._step_error)
                    self._delete("transform_column_types")(dialog)
                    seen["error"] = dialog._step_error
                    seen["ops"] = [step["op"] for step in dialog._steps]
                    dialog._accept_candidate()

                seen = self._in_editor(controller, mutate)
                self.assertIsNone(seen["error"])
                self.assertEqual(seen["ops"], [])
                self.assertTrue(seen["applied"], controller.statusMessage)
                self.assertEqual(seen["boxes"], [])
                _table, headers, rows = self._table(controller)
                self.assertEqual(headers, ["Column1", "Column2", "Column3"])
                self.assertEqual(len(rows), 7)

    def test_moving_promoted_headers_below_the_step_that_needs_it_shows_the_error_and_moving_back_fixes_it(self) -> None:
        controller = self._load(self._sales("csv"), "csv")

        def mutate(dialog: TransformDataDialog, seen: dict) -> None:
            dialog._select_step_row(next(i for i, s in enumerate(dialog._steps) if s["op"] == "promote_headers"))
            dialog._move_step(1)
            seen["ops"] = [step["op"] for step in dialog._steps]
            seen["error"] = dialog._step_error
            dialog._move_step(-1)
            seen["after_fix"] = dialog._step_error
            seen["fixed_ops"] = [step["op"] for step in dialog._steps]

        seen = self._in_editor(controller, mutate)
        self.assertEqual(seen["ops"], ["transform_column_types", "promote_headers"])  # the move was not refused
        self.assertEqual(seen["error"][0], 0)
        self.assertIsNone(seen["after_fix"])
        self.assertEqual(seen["fixed_ops"], ["promote_headers", "transform_column_types"])

    def test_the_red_error_label_follows_the_errored_step(self) -> None:
        """From docs, not measured: the label shows while a step is in error and is empty and hidden once no step is."""
        controller = self._load(self._sales("csv"), "csv")

        def label(dialog: TransformDataDialog) -> tuple[str, bool]:
            return dialog.error_label.text(), dialog.error_label.isVisibleTo(dialog)

        def mutate(dialog: TransformDataDialog, seen: dict) -> None:
            self._delete("promote_headers")(dialog)
            seen["shown"] = label(dialog)
            dialog._select_step_row(0)  # (c) selecting another step while the error remains keeps the error on screen
            dialog._select_step_row(dialog._row_of_step(len(dialog._steps) - 1))
            seen["after_select"] = label(dialog)
            self._delete("transform_column_types")(dialog)  # (a) deleting the errored step clears the label
            seen["after_delete"] = label(dialog)
            seen["error"] = dialog._step_error
            dialog._accept_candidate()  # (d) Close & Apply works again

        seen = self._in_editor(controller, mutate)
        self.assertIn("Changed Type", seen["shown"][0])
        self.assertTrue(seen["shown"][1])
        self.assertIn("Changed Type", seen["after_select"][0])
        self.assertTrue(seen["after_select"][1])
        self.assertEqual(seen["after_delete"], ("", False))
        self.assertIsNone(seen["error"])
        self.assertTrue(seen["applied"], controller.statusMessage)
        self.assertEqual(seen["boxes"], [])

    def test_the_red_error_label_goes_when_a_move_fixes_the_errored_step(self) -> None:
        controller = self._load(self._sales("csv"), "csv")

        def mutate(dialog: TransformDataDialog, seen: dict) -> None:
            dialog._select_step_row(next(i for i, s in enumerate(dialog._steps) if s["op"] == "promote_headers"))
            dialog._move_step(1)
            seen["shown"] = (dialog.error_label.text(), dialog.error_label.isVisibleTo(dialog))
            dialog._move_step(-1)  # (b) the move makes every step work again
            seen["after_fix"] = (dialog.error_label.text(), dialog.error_label.isVisibleTo(dialog))
            seen["error"] = dialog._step_error
            dialog._accept_candidate()

        seen = self._in_editor(controller, mutate)
        self.assertIn("has an error", seen["shown"][0])
        self.assertTrue(seen["shown"][1])
        self.assertEqual(seen["after_fix"], ("", False))
        self.assertIsNone(seen["error"])
        self.assertTrue(seen["applied"], controller.statusMessage)

    def test_a_new_step_that_fails_when_added_is_still_refused_and_not_kept(self) -> None:
        controller = self._load(self._sales("csv"), "csv")

        def mutate(dialog: TransformDataDialog, seen: dict) -> None:
            seen["added"] = dialog._add_step({"op": "sort_rows", "column": "Nope", "direction": "asc"})
            seen["error"] = dialog._step_error
            seen["ops"] = [step["op"] for step in dialog._steps]

        seen = self._in_editor(controller, mutate)
        self.assertFalse(seen["added"])
        self.assertIsNone(seen["error"])
        self.assertEqual(seen["ops"], ["promote_headers", "transform_column_types"])

    # ------------------------------------------------------------------ UX3.2: DT-004 thousands separators
    def _grouped_csv(self) -> Path:
        return self._csv(
            "grouped.csv",
            'Region,Units,Amount\nNorth,"1,000","1,234.50"\nSouth,"2,500","12,000"\nEast,3,"99.25"\nWest,"4,000","-1,500.75"\n',
        )

    def test_a_quoted_thousands_separator_column_loads_as_a_number(self) -> None:
        """Measured: Number.FromText("1,234.5") = 1234.5 (tests/pq_audit1_answers.json key 275); "1,000" is a number
        for the Change type step (tests/pq_convert_answers.json). Typing a column on Load is from docs, not measured."""
        controller = self._load(self._grouped_csv(), "csv")
        table, headers, rows = self._table(controller)
        self.assertEqual(headers, ["Region", "Units", "Amount"])
        self.assertEqual(table["column_types"]["Units"], "whole_number")
        self.assertEqual(table["column_types"]["Amount"], "decimal_number")
        self.assertEqual([r["Amount"] for r in rows], ["1,234.50", "12,000", "99.25", "-1,500.75"])  # the model keeps the cell text
        self.assertTrue(controller.create_measure("Total", "SUM(grouped[Amount])"), controller.statusMessage)
        self.assertEqual(controller._measure_values["Total"], "11,833")  # 1234.50 + 12000 + 99.25 - 1500.75

    def test_a_decimal_comma_column_is_not_read_as_thousands_on_load(self) -> None:
        """"12,50" stays text on Load (a European decimal would silently become 1250); from docs, not measured."""
        controller = self._load(self._csv("eu.csv", 'Region,Amount\nNorth,"12,50"\nSouth,"7,25"\n'), "csv")
        table, _headers, rows = self._table(controller)
        self.assertEqual(table["column_types"]["Amount"], "text")
        self.assertEqual([r["Amount"] for r in rows], ["12,50", "7,25"])

    def test_changed_type_converts_thousands_text_and_keeps_european_decimals_per_the_measured_answers(self) -> None:
        """Change type of text to number (tests/pq_convert_answers.json, measured): "1,000" 1000, "1,000.50" 1000.5,
        "12,34" 1234, "1.000,50" error."""
        cells = ["1,000", "1,000.50", "12,34", "1.000,50", "5"]
        candidate = ImportCandidate(kind="csv", headers=["v"], rows=[{"v": c} for c in cells], options={}, notices=[])
        step = {"op": "convert_type", "column": "v", "type": "decimal_number"}
        result = apply_transformations(candidate, [step], initial_types={"v": "text"})
        values = [row["v"] for row in result.rows]
        self.assertEqual(values[:3], [Decimal("1000"), Decimal("1000.50"), Decimal("1234")])
        self.assertTrue(is_cell_error(values[3]))
        self.assertEqual(values[4], Decimal("5"))

    def test_the_editor_changed_type_to_number_works_on_a_thousands_text_column(self) -> None:
        path = self._csv("raw.csv", 'Region,Amount\nNorth,"1,234.50"\nSouth,"12,000"\n')
        controller = self.harness.controller()
        self.harness.run(controller, path, kind="csv", action="load")

        def mutate(dialog: TransformDataDialog, seen: dict) -> None:
            self._delete("transform_column_types")(dialog)  # the Load type is gone: Amount is text again
            self.assertTrue(dialog._add_step({"op": "convert_type", "column": "Amount", "type": "decimal_number"}))
            seen["preview"] = [row["Amount"] for row in dialog._preview_candidate.rows]
            dialog._accept_candidate()

        seen = self._in_editor(controller, mutate)
        self.assertEqual(seen["preview"], [Decimal("1234.50"), Decimal("12000")])
        self.assertTrue(seen["applied"], controller.statusMessage)
        table, _headers, rows = self._table(controller)
        self.assertEqual(table["column_types"]["Amount"], "decimal_number")
        self.assertEqual([Decimal(str(r["Amount"])) for r in rows], [Decimal("1234.50"), Decimal("12000")])


if __name__ == "__main__":
    unittest.main()
