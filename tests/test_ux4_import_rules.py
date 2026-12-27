"""UX4.1: the import-rules version (a table keeps the rules it was imported under) and what rules 2 changes.

Rules 2 (a NEW import): grouped numbers ("1,234.50") are numbers; a repeated header is Name, Name_1, Name_2; a column with
no value is ``any``. Rules 1 (a source record without ``import_rules``) is today's behaviour forever, so opening, refreshing
and re-applying an old project never re-types a column. Real StudioController and real dialogs, offscreen, synthetic files only.

Power BI rules named here:
- grouped numbers: tests/pq_audit1_answers.json key 275 (Number.FromText("1,234.5") = 1234.5, measured) and
  tests/pq_convert_answers.json '1,000' and '1,000.50' (numbers, measured);
- repeated header: tests/pq_promote_headers_answers.json h0128 (`a`, `a_1`, measured);
- a column of only nulls typed any: Power Query's type detection, from docs, not measured;
- `12,50` stays text under en-US and Excel ISO text dates stay date: from docs, not measured.
"""

from __future__ import annotations

import json
import os
import shutil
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
from analytics_studio.file_import import IMPORT_RULES_CURRENT, parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_values import is_cell_error
from analytics_studio.project import (
    MAX_FORMAT_VERSION,
    UnsupportedProjectVersion,
    validate_project,
)
from analytics_studio.transformations import apply_transformations, infer_column_types
from transfer_sweep import Harness

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class ImportRulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.harness = Harness()
        self.addCleanup(self.temp_dir.cleanup)

    # ------------------------------------------------------------------ helpers
    def _csv(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def _load(self, path: Path, kind: str = "csv") -> StudioController:
        controller = self.harness.controller()
        seen = self.harness.run(controller, path, kind=kind, action="load")
        self.assertTrue(seen.get("result"), self.harness.messages)
        return controller

    @staticmethod
    def _table(controller: StudioController):
        table = controller._project["model"]["tables"][0]
        candidate = controller._loaded_candidates[table["source_id"]]
        return table, list(candidate.headers), candidate

    def _old_project(self) -> tuple[StudioController, Path]:
        """The synthetic rules-1 project (written by fix37 code) opened in a fresh controller, with its csv beside it."""
        project = self.root / "ux4_rules1_project.npa"
        shutil.copy(FIXTURES / "ux4_rules1_project.npa", project)
        shutil.copy(FIXTURES / "ux4_rules1_source.csv", self.root / "ux4_rules1_source.csv")
        controller = self.harness.controller()
        with patch("analytics_studio.controller.QMessageBox.critical", new=self._no_box):
            self.assertTrue(controller.open_project_path(project), controller.statusMessage)
        return controller, project

    @staticmethod
    def _no_box(_parent, title, text, *args, **kwargs):
        raise AssertionError(f"{title}: {text}")

    def _apply_in_editor(self, controller: StudioController, mutate=lambda dialog: None) -> tuple[bool, list[str]]:
        source_id = controller._project["data_sources"][0]["id"]
        seen: dict = {}

        def run(dialog: TransformDataDialog) -> int:
            dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
            self.app.processEvents()
            mutate(dialog)
            seen["ops"] = [step["op"] for step in dialog._steps]
            seen["headers"] = list(dialog._current_candidate.headers) if hasattr(dialog, "_current_candidate") else None
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        with (
            patch.object(TransformDataDialog, "exec", new=run),
            patch("analytics_studio.controller.QMessageBox.critical", new=self._no_box),
            patch("analytics_studio.controller.QMessageBox.warning", new=self._no_box),
        ):
            applied = controller.transform_data_dialog()
        return bool(applied), seen["ops"]

    # ------------------------------------------------------------------ A: grouped numbers, rules 2
    def test_a_new_csv_import_reads_grouped_numbers_as_numbers_and_records_rules_2(self) -> None:
        path = self._csv(
            "grouped.csv",
            'Region,Amount,Plain\nN,"1,234.50",1\nS,"2,000.00",2\nE,350.25,3\n',
        )
        controller = self._load(path)
        table, _headers, _candidate = self._table(controller)
        self.assertEqual(table["column_types"]["Amount"], "decimal_number")  # measured: tests/pq_audit1_answers.json key 275
        source = controller._project["data_sources"][0]
        self.assertEqual(source["import_rules"], IMPORT_RULES_CURRENT)
        raw = controller._raw_candidates[source["id"]]
        self.assertEqual(raw.import_rules, IMPORT_RULES_CURRENT)
        self.assertEqual(controller._project["format_version"], 99)  # rules 2 is written at 99 (UX4.7 moved the newest readable version to 100)

    def test_a_decimal_comma_column_stays_text_under_rules_2(self) -> None:
        # DT-010 KEPT (from docs, not measured): under en-US `12,50` is not a decimal.
        path = self._csv("decimal_comma.csv", 'Region,Amount\nN,"12,50"\nS,"7,25"\n')
        controller = self._load(path)
        self.assertEqual(self._table(controller)[0]["column_types"]["Amount"], "text")

    def test_infer_column_types_rules_1_keeps_grouped_text_and_rules_2_reads_it(self) -> None:
        rows = [{"A": "1,234.50"}, {"A": "2,000.00"}]
        self.assertEqual(infer_column_types(["A"], rows)["A"], "text")
        self.assertEqual(infer_column_types(["A"], rows, import_rules=2)["A"], "decimal_number")
        whole = [{"A": "1,234"}, {"A": "20,000"}]
        self.assertEqual(infer_column_types(["A"], whole)["A"], "text")
        self.assertEqual(infer_column_types(["A"], whole, import_rules=2)["A"], "whole_number")

    def test_changed_type_to_number_converts_grouped_text_for_every_table(self) -> None:
        # Measured: tests/pq_audit1_answers.json key 275 (Number.FromText("1,234.5") = 1234.5). It replaces an error cell by the
        # measured value; it does not re-type a column on open, so it holds for rules 1 as well.
        candidate = parse_file(self._csv("g.csv", 'A\n"1,234.50"\n"20,000"\n'))
        self.assertEqual(candidate.import_rules, 1)
        step = {"op": "transform_column_types", "columns": [["A", "decimal_number"]]}
        converted = apply_transformations(candidate, [step], initial_types={"A": "text"})
        self.assertEqual([str(row["A"]) for row in converted.rows], ["1234.50", "20000"])
        self.assertFalse(any(is_cell_error(row["A"]) for row in converted.rows))

    def test_transform_data_on_a_new_csv_import_uses_rules_2_and_records_them(self) -> None:
        path = self._csv("tr.csv", 'Region,Amount,Name,Name,Blank\nA,"1,234.50",x,y,\nB,"2,000.00",x,y,\n')
        controller = self.harness.controller()

        def accept(dialog, seen):
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

        seen = self.harness.run(controller, path, kind="csv", action="transform", editor=accept)
        steps = next(iter(seen["queries"].values()))["steps"]
        changed = dict(map(tuple, next(s for s in steps if s["op"] == "transform_column_types")["columns"]))
        self.assertEqual(changed["Amount"], "decimal_number")  # measured: key 275
        self.assertEqual(changed["Blank"], "any")
        source = controller._project["data_sources"][0]
        self.assertEqual(source["import_rules"], IMPORT_RULES_CURRENT)
        self.assertEqual(controller._project["model"]["tables"][0]["column_types"]["Amount"], "decimal_number")
        self.assertEqual(controller._project["format_version"], 99)  # rules 2 is written at 99 (UX4.7 moved the newest readable version to 100)
        self.assertEqual(self._table(controller)[1], ["Region", "Amount", "Name", "Name_1", "Blank"])

    # ------------------------------------------------------------------ A: a saved (rules 1) project never re-types
    def test_old_project_opens_with_text_amount_and_the_old_header_name(self) -> None:
        controller, _project = self._old_project()
        table, headers, candidate = self._table(controller)
        self.assertEqual(table["column_types"]["Amount"], "text")
        self.assertEqual(headers, ["Region", "Amount", "Name", "Name_2", "Blank"])
        self.assertEqual(table["column_types"]["Blank"], "text")
        self.assertEqual(candidate.import_rules, 1)
        self.assertNotIn("import_rules", controller._project["data_sources"][0])

    def test_old_project_refresh_keeps_the_rules_1_types(self) -> None:
        controller, project = self._old_project()
        source_csv = self.root / "ux4_rules1_source.csv"
        source_csv.write_text(source_csv.read_text(encoding="utf-8") + 'West,"9,999.00",g,h,\n', encoding="utf-8")
        controller.refresh_all_sources()
        self.app.processEvents()
        table, headers, candidate = self._table(controller)
        self.assertEqual(len(candidate.rows), 4)  # the refresh read the new row
        self.assertEqual(table["column_types"]["Amount"], "text")
        self.assertEqual(headers[3], "Name_2")
        self.assertNotIn("import_rules", controller._project["data_sources"][0])
        self.assertEqual(controller._project["format_version"], 95)

    def test_old_project_reapplied_in_transform_data_keeps_text_amount(self) -> None:
        controller, _project = self._old_project()
        applied, _ops = self._apply_in_editor(controller)
        self.assertTrue(applied, controller.statusMessage)
        table, headers, _candidate = self._table(controller)
        self.assertEqual(table["column_types"]["Amount"], "text")
        self.assertEqual(headers[3], "Name_2")
        self.assertNotIn("import_rules", controller._project["data_sources"][0])

    def test_old_project_saved_again_stays_format_95(self) -> None:
        controller, project = self._old_project()
        out = self.root / "again.npa"
        self.assertTrue(controller._save_to(out), controller.statusMessage)
        document = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(document["format_version"], 95)
        self.assertNotIn("import_rules", document["data_sources"][0])

    def test_a_new_import_in_an_old_project_gets_rules_2_for_that_table_only(self) -> None:
        controller, _project = self._old_project()
        extra = self._csv("extra.csv", 'K,Amount\na,"1,500.00"\nb,"2,500.00"\n')
        seen = self.harness.run(controller, extra, kind="csv", action="load")
        self.assertTrue(seen.get("result"), self.harness.messages)
        by_name = {s["name"]: s for s in controller._project["data_sources"]}
        self.assertNotIn("import_rules", by_name["ux4_rules1_source.csv"])
        self.assertEqual(by_name["extra.csv"]["import_rules"], 2)
        types = {t["name"]: t["column_types"] for t in controller._project["model"]["tables"]}
        self.assertEqual(types["ux4_rules1_source"]["Amount"], "text")
        self.assertEqual(types["extra"]["Amount"], "decimal_number")
        self.assertEqual(controller._project["format_version"], 99)  # rules 2 is written at 99 (UX4.7 moved the newest readable version to 100)

    # ------------------------------------------------------------------ A: the version bump and the older build
    def test_saving_a_rules_2_project_writes_the_bumped_format_version(self) -> None:
        controller = self._load(self._csv("g.csv", 'A\n"1,000.00"\n"2,000.00"\n'))
        out = self.root / "new.npa"
        self.assertTrue(controller._save_to(out), controller.statusMessage)
        document = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(document["format_version"], 99)
        self.assertEqual(MAX_FORMAT_VERSION, 101)  # UX22.A3 raised the newest readable version
        self.assertEqual(document["data_sources"][0]["import_rules"], 2)

    def test_an_older_build_refuses_a_rules_2_project_with_its_newer_version_message(self) -> None:
        # The older build's check is `version > its MAX_FORMAT_VERSION` (project.py validate_project): a build whose maximum is
        # 98 refuses format 99 with UnsupportedProjectVersion, never reading the table again under the old rules.
        controller = self._load(self._csv("g.csv", 'A\n"1,000.00"\n"2,000.00"\n'))
        out = self.root / "new.npa"
        self.assertTrue(controller._save_to(out))
        document = json.loads(out.read_text(encoding="utf-8"))
        import analytics_studio.project as project_module

        with patch.object(project_module, "MAX_FORMAT_VERSION", 98):
            with self.assertRaises(UnsupportedProjectVersion) as caught:
                validate_project(document)
        self.assertIn("supports up to 98", str(caught.exception))

    def test_an_import_rules_value_on_the_wrong_kind_or_out_of_range_is_refused(self) -> None:
        controller = self._load(self._csv("g.csv", 'A\n"1,000.00"\n'))
        out = self.root / "new.npa"
        controller._save_to(out)
        document = json.loads(out.read_text(encoding="utf-8"))
        document["data_sources"][0]["import_rules"] = 7
        from analytics_studio.project import ProjectFileError

        with self.assertRaises(ProjectFileError):
            validate_project(document)

    # ------------------------------------------------------------------ B: repeated headers, rules 2
    def _promote_headers_names(self, controller: StudioController) -> list[str]:
        """The names the editor's Promoted Headers step gives: Close & Apply with no edit, then the model table's headers."""
        applied, ops = self._apply_in_editor(controller)
        self.assertTrue(applied, controller.statusMessage)
        return self._table(controller)[1]

    def test_repeated_headers_are_name_name_1_name_2_in_load_and_the_editor(self) -> None:
        # Measured: tests/pq_promote_headers_answers.json h0128 (`a`, `a_1`).
        text = "Name,Name,Name,Units\na0,b0,c0,0\na1,b1,c1,1\n"
        controller = self._load(self._csv("dup.csv", text))
        load_names = self._table(controller)[1]
        self.assertEqual(load_names, ["Name", "Name_1", "Name_2", "Units"])
        editor_names = self._promote_headers_names(controller)
        self.assertEqual(editor_names, load_names)

    def test_repeated_headers_in_an_excel_import_follow_rules_2(self) -> None:
        path = self.root / "dup.xlsx"
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Sales"
        sheet.append(["Name", "Name", "Units"])
        sheet.append(["a", "b", 1])
        book.save(path)
        controller = self._load(path, "excel")
        load_names = self._table(controller)[1]
        self.assertEqual(load_names, ["Name", "Name_1", "Units"])
        self.assertEqual(self._promote_headers_names(controller), load_names)

    def test_the_old_project_editor_keeps_the_rules_1_promoted_name(self) -> None:
        # Rules 1: Load `Name_2`; the editor's Promoted Headers step on the raw rows is `Name.1` (DT-006 as it was).
        candidate = parse_file(FIXTURES / "ux4_rules1_source.csv")
        self.assertEqual(candidate.headers[3], "Name_2")
        raw = parse_file(FIXTURES / "ux4_rules1_source.csv", options={"has_header": False})
        promoted = apply_transformations(raw, [{"op": "promote_headers"}])
        self.assertEqual(promoted.headers[3], "Name.1")
        raw2 = parse_file(FIXTURES / "ux4_rules1_source.csv", options={"has_header": False}, import_rules=2)
        self.assertEqual(apply_transformations(raw2, [{"op": "promote_headers"}]).headers[3], "Name_1")

    def test_the_large_file_store_path_follows_the_record_rules(self) -> None:
        import threading

        from analytics_studio.store.large_import import run_large_import

        text = "Name,Name,Amount,Gap\n" + "".join(f'a{i},b{i},"{i + 1},000.50",\n' for i in range(5))
        path = self._csv("big.csv", text)
        controller = self.harness.controller()
        with patch.object(controller, "_effective_app_data_dir", lambda: str(self.root / "appdata")):
            project_store = controller._ensure_project_store()
        self.addCleanup(controller._close_project_store)
        for rules, headers, amount, gap in (
            (1, ["Name", "Name_2", "Amount", "Gap"], "text", "text"),
            (2, ["Name", "Name_1", "Amount", "Gap"], "decimal_number", "any"),
        ):
            with project_store.job():
                result = run_large_import(
                    project_store.store, path, "csv", {}, source_id=f"src_rules_{rules}",
                    import_rules=rules, cancel_event=threading.Event(),
                )
            self.assertEqual(list(result.headers), headers)
            self.assertEqual(result.model_types["Amount"], amount)  # measured: key 275 / '1,000.50' (rules 2 only)
            self.assertEqual(result.model_types["Gap"], gap)
            self.assertEqual(result.import_rules, rules)

        # the record: a rules-2 large table writes import_rules and the bumped version; rules 1 writes neither
        with project_store.job():
            result2 = run_large_import(
                project_store.store, path, "csv", {}, source_id="src_rules_commit",
                import_rules=2, cancel_event=threading.Event(),
            )
        with patch("analytics_studio.controller.QMessageBox.critical", new=self._no_box):
            self.assertTrue(controller._commit_store_import(path, result2, project_store), controller.statusMessage)
        self.assertEqual(controller._project["data_sources"][0]["import_rules"], 2)
        self.assertEqual(controller._project["format_version"], 99)  # rules 2 is written at 99 (UX4.7 moved the newest readable version to 100)

    # ------------------------------------------------------------------ C: a column with no value is any
    def test_an_all_blank_column_is_any_under_rules_2_and_text_under_rules_1(self) -> None:
        # From docs, not measured: Power Query's detection types a column of only nulls `any` (DT-008).
        rows = [{"A": "x", "B": ""}, {"A": "y", "B": None}]
        self.assertEqual(infer_column_types(["A", "B"], rows)["B"], "text")
        self.assertEqual(infer_column_types(["A", "B"], rows, import_rules=2)["B"], "any")
        controller = self._load(self._csv("blank.csv", "A,B\nx,\ny,\n"))
        table, _headers, _candidate = self._table(controller)
        self.assertEqual(table["column_types"], {"A": "text", "B": "any"})

    def test_an_all_blank_column_is_listed_as_any_and_visuals_using_it_do_not_crash(self) -> None:
        controller = self._load(self._csv("gap.csv", "Region,Amount,Gap\nN,1,\nS,2,\n"))
        self.assertIn({"column": "Gap", "type": "any"}, controller.columnTypes)  # the field list reads this (FieldIcon: any = text icon)
        built = {}
        for kind, wells in (
            ("bar", [("X-axis", "Gap"), ("Y-axis", "Amount")]),   # the column on the Axis
            ("bar", [("X-axis", "Region"), ("Y-axis", "Gap")]),   # the column in Values
            ("table", [("Fields", "Region"), ("Fields", "Gap")]),
            ("card", [("Fields", "Gap")]),
        ):
            title = f"{kind}_{len(built)}"
            controller.add_visual(kind, title, 10, 10, 300, 200)
            controller.selectVisual(title)
            for well, field in wells:
                controller.add_field_to_well(well, field)
            built[title] = kind
        controller._refresh_report()
        self.app.processEvents()
        for title, kind in built.items():
            if kind == "bar":
                self.assertIsInstance(controller.visualSeries(title), list)
            elif kind == "table":
                self.assertIsInstance(controller.visualTableData(title), dict)
            else:
                self.assertIsInstance(controller.visualCardData(title), dict)


if __name__ == "__main__":
    unittest.main()
