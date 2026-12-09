"""CSV1: a pasted query may read one CSV file that the user picks (File.Contents inside Csv.Document only).

Every file in these tests lives in a temporary folder; the file chooser is patched and never opens.
"""

from __future__ import annotations

import builtins
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio import m_query_source as query_source
from analytics_studio.controller import StudioController
from analytics_studio.m_query_source import FileChoiceNeeded, evaluate_m_query, read_query_file
from analytics_studio.power_query_m import PowerQueryMEditorDialog
from analytics_studio.project import ProjectFileError, validate_project
from analytics_studio.transformations import TransformationError

SHAPE = query_source.FILE_SHAPE_REFUSAL
BASE_HEAD = (
    'let\n    Source = Csv.Document(File.Contents("PATH"),[OPTIONS]),\n'
    '    #"Promoted Headers" = Table.PromoteHeaders(Source, [PromoteAllScalars=true]),\n'
    '    #"Changed Type" = Table.TransformColumnTypes(#"Promoted Headers", {{"Count", Int64.Type}, {"Name", type text}})\n'
    "in\n    #\"Changed Type\"\n"
)
COMMA_OPTIONS = 'Delimiter=",", Columns=2, Encoding=65001, QuoteStyle=QuoteStyle.None'


def head_script(path: str, options: str = COMMA_OPTIONS) -> str:
    return BASE_HEAD.replace("PATH", path).replace("OPTIONS", options)


class CsvFileTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        for target in ("analytics_studio.controller.QMessageBox", "analytics_studio.power_query_m.QMessageBox"):
            patcher = patch(target)  # no message box can block a test run
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))


class ReadAndTypeTests(CsvFileTestCase):
    def test_comma_semicolon_tab_and_1252_files_give_exact_rows_and_types(self) -> None:
        cases = {
            "comma": (b"Count,Name\n3,Anna\n12,Bo\n", ",", 65001, "Anna"),
            "semicolon": (b"Count;Name\n3;Anna\n12;Bo\n", ";", 65001, "Anna"),
            "tab": (b"Count\tName\n3\tAnna\n12\tBo\n", "\t", 65001, "Anna"),
            "1252": ("Count,Name\n3,Zo\xeb\n12,Bo\n".encode("cp1252"), ",", 1252, "Zo\u00eb"),
        }
        for label, (data, delimiter, encoding, first_name) in cases.items():
            with self.subTest(file=label):
                path = self.write(f"{label}.csv", data)
                options = f'Delimiter="{delimiter}", Columns=2, Encoding={encoding}, QuoteStyle=QuoteStyle.None'
                script = head_script(str(path), options)
                candidate = evaluate_m_query(
                    script, "src", "Q", files={str(path): read_query_file(str(path))},
                )
                self.assertEqual(candidate.headers, ["Count", "Name"])
                self.assertEqual([str(row["Count"]) for row in candidate.rows], ["3", "12"])
                self.assertEqual([row["Name"] for row in candidate.rows], [first_name, "Bo"])


class SafetyTests(CsvFileTestCase):
    def test_unchosen_path_is_never_opened(self) -> None:
        existing = self.write("secret.csv", b"Count,Name\n1,x\n")
        path = str(existing)
        scripts = {
            "direct": head_script(path),
            "try otherwise": f'let S = try Csv.Document(File.Contents("{path}"),[Delimiter=","]) otherwise null in S',
            "computed path": 'let S = Csv.Document(File.Contents("C:\\" & "x.csv"),[Delimiter=","]) in S',
            "Expression.Evaluate": f'let S = Expression.Evaluate("Csv.Document(File.Contents(\\"{path}\\"))") in S',
            "shadowed name": f'let File.Contents = (p) => p, S = Csv.Document(File.Contents("{path}"),[Delimiter=","]) in S',
            "#shared": f'let S = #shared[File.Contents]("{path}") in S',
        }
        for label, script in scripts.items():
            with self.subTest(read=label):
                opened = []
                real_open = builtins.open

                def spy(*args, **kwargs):
                    opened.append(str(args[0]) if args else "")
                    return real_open(*args, **kwargs)

                with patch("builtins.open", side_effect=spy), patch("io.open", side_effect=spy):
                    with self.assertRaises(TransformationError):
                        evaluate_m_query(script, "src", "Q")
                self.assertNotIn(path, opened)

    def test_unmapped_script_path_raises_file_choice_needed(self) -> None:
        path = str(self.write("a.csv", b"Count,Name\n1,x\n"))
        with self.assertRaises(FileChoiceNeeded) as caught:
            evaluate_m_query(head_script(path), "src", "Q")
        self.assertEqual(caught.exception.script_paths, (path,))
        self.assertEqual(str(caught.exception), f"This query reads {path}. Choose that file on this Mac.")

    def test_refused_shapes_show_the_shape_text(self) -> None:
        path = str(self.write("a.csv", b"Count,Name\n1,x\n"))
        shapes = {
            "variable path": f'let p = "" & "{path}", S = Csv.Document(File.Contents(p),[Delimiter=","]) in S',
            "empty path": 'let S = Csv.Document(File.Contents(""),[Delimiter=","]) in S',
            "no delimiter": f'let S = Csv.Document(File.Contents("{path}"),[Columns=2]) in S',
            "other delimiter": f'let S = Csv.Document(File.Contents("{path}"),[Delimiter=":"]) in S',
            "zero columns": f'let S = Csv.Document(File.Contents("{path}"),[Delimiter=",", Columns=0]) in S',
            "513 columns": f'let S = Csv.Document(File.Contents("{path}"),[Delimiter=",", Columns=513]) in S',
            "decimal columns": f'let S = Csv.Document(File.Contents("{path}"),[Delimiter=",", Columns=4.0]) in S',
            "other encoding": f'let S = Csv.Document(File.Contents("{path}"),[Delimiter=",", Encoding=1251]) in S',
            "other field": f'let S = Csv.Document(File.Contents("{path}"),[Delimiter=",", Quote=1]) in S',
            "bare File.Contents": f'let S = File.Contents("{path}") in S',
            "quoted name": f'let S = #"File.Contents"("{path}") in S',
            "let named Csv.Document": f'let Csv.Document = 1, S = File.Contents("{path}") in S',
            "record field named File.Contents": f'let S = [File.Contents = 1, X = File.Contents("{path}")] in S',
            "Csv.Document on text": f'let S = Csv.Document("a,b", [Delimiter=","]), F = File.Contents("{path}") in S',
        }
        for label, script in shapes.items():
            with self.subTest(shape=label):
                with self.assertRaises(TransformationError) as caught:
                    evaluate_m_query(script, "src", "Q", files={path: b"Count,Name\n1,x\n"})
                self.assertEqual(str(caught.exception), SHAPE)

    def test_one_argument_csv_document_reads_the_file(self) -> None:
        # FIX17: Csv.Document(File.Contents("path")) with no options record is accepted (c9_004 measured)
        path = str(self.write("a.csv", b"Count,Name\n1,x\n"))
        candidate = evaluate_m_query(f'let S = Csv.Document(File.Contents("{path}")) in S', "src", "Q", files={path: b"Count,Name\n1,x\n"})
        self.assertEqual(len(candidate.rows), 2)

    def test_excel_and_web_keep_their_own_refusals(self) -> None:
        # XL2c: a query may read an .xlsx through Excel.Workbook; bytes that are not a zip are refused by the container check
        path = str(self.write("a.csv", b"Count,Name\n1,x\n"))
        with self.assertRaises(TransformationError) as caught:
            evaluate_m_query(f'let S = Excel.Workbook(File.Contents("{path}")) in S', "src", "Q", files={path: b""})
        self.assertEqual(str(caught.exception), "This file is not an .xlsx workbook.")
        self.assertNotEqual(str(caught.exception), SHAPE)

    def test_quoted_and_byte_order_mark_files_now_run(self) -> None:
        # FILE1 (measured): a double quote and a byte-order mark are read by Csv.Document; they are no longer refused
        cases = {
            "double quote": b'Count,Name\n1,"x"\n',
            "utf-8 byte-order mark": b"\xef\xbb\xbfCount,Name\n1,x\n",
        }
        for label, data in cases.items():
            with self.subTest(file=label):
                path = str(self.write(f"{label.replace(' ', '_')}.csv", data))
                candidate = evaluate_m_query(head_script(path), "src", "Q", files={path: data})
                self.assertEqual(candidate.headers, ["Count", "Name"])
                self.assertEqual(len(candidate.rows), 1)

    def test_invalid_utf8_is_read_with_replacement_characters(self) -> None:
        # FILE1 (measured): invalid UTF-8 is read as U+FFFD, not refused
        data = b"Count,Name\n1,\xff\xfe\n"
        path = str(self.write("bad.csv", data))
        candidate = evaluate_m_query(head_script(path), "src", "Q", files={path: data})
        self.assertEqual(candidate.headers, ["Count", "Name"])

    def test_read_query_file_refuses_wrong_suffix_symlink_folder_missing_and_large(self) -> None:
        wrong = self.write("sheet.xlsx", b"PK")
        with self.assertRaisesRegex(TransformationError, "only read a .csv, .txt or .tsv"):
            read_query_file(str(wrong))
        link = self.root / "link.csv"
        os.symlink(wrong, link)
        with self.assertRaisesRegex(TransformationError, "only read a .csv, .txt or .tsv"):
            read_query_file(str(link))
        folder = self.root / "folder.csv"
        folder.mkdir()
        with self.assertRaisesRegex(TransformationError, "regular file"):
            read_query_file(str(folder))
        with self.assertRaisesRegex(TransformationError, "The file for this query is missing: "):
            read_query_file(str(self.root / "gone.csv"))
        big = self.write("big.csv", b"Count,Name\n1,x\n")
        with patch.object(query_source, "MAX_SOURCE_BYTES", 8):
            with self.assertRaisesRegex(TransformationError, "larger than"):
                read_query_file(str(big))
        self.assertEqual(read_query_file(str(big)), b"Count,Name\n1,x\n")

    def test_row_and_cell_pre_checks_refuse_before_reading(self) -> None:
        data = b"Count,Name\n1,a\n2,b\n3,c\n4,d\n"
        path = str(self.write("rows.csv", data))
        with patch.object(query_source, "MAX_DATA_ROWS", 2):
            with self.assertRaises(TransformationError) as caught:
                evaluate_m_query(head_script(path), "src", "Q", files={path: data})
            self.assertTrue(str(caught.exception).startswith("The table exceeds the"))
        with patch.object(query_source, "MAX_CELLS", 6):
            with self.assertRaises(TransformationError) as caught:
                evaluate_m_query(head_script(path), "src", "Q", files={path: data})
            self.assertTrue(str(caught.exception).startswith("The table exceeds the"))

    def test_a_value_that_cannot_convert_loads_as_a_blank_in_the_model(self) -> None:
        # FIX23 (Power BI, measured 2026-12-09): a cell that cannot convert is an error cell; it loads as blank and the row stays
        from analytics_studio.controller import _model_candidate_with_format_errors_as_blank
        data = b"Count,Name\nabc,x\n"
        path = str(self.write("conv.csv", data))
        candidate = evaluate_m_query(head_script(path), "src", "Q", files={path: data})
        self.assertEqual(len(candidate.rows), 1)
        self.assertEqual(_model_candidate_with_format_errors_as_blank(candidate).rows[0]["Count"], None)

    def test_file_bytes_are_solid_so_a_byte_order_mark_is_read(self) -> None:
        # FILE1: the bytes of a chosen file are a whole file; Csv.Document reads its byte-order mark (no refusal)
        data = b"\xef\xbb\xbfCount,Name\n1,x\n"
        path = str(self.write("bom.csv", data))
        candidate = evaluate_m_query(head_script(path), "src", "Q", files={path: data})
        self.assertEqual(candidate.headers, ["Count", "Name"])


class ProjectFormatTests(CsvFileTestCase):
    @staticmethod
    def document(files=None, version=95, kind="m_query") -> dict:
        from analytics_studio.project import new_project

        project = new_project("Format")
        source = {
            "id": "q1", "name": "Q", "query_name": "Q", "kind": kind,
            "m_script": 'let S = #table(type table [A = text], {{"x"}}) in S', "transform_steps": [],
        }
        if files is not None:
            source["files"] = files
        project["data_sources"] = [source]
        project["model"] = {
            "tables": [{"id": "q1", "name": "Q", "source_id": "q1", "column_types": {"A": "text"}}],
            "relationships": [],
        }
        project["format_version"] = version
        return project

    def test_format_94_documents_still_open_without_files(self) -> None:
        validate_project(self.document(version=94))

    def test_files_in_format_94_are_refused(self) -> None:
        files = [{"script_path": "C:\\a.csv", "path": "/tmp/a.csv"}]
        with self.assertRaisesRegex(ProjectFileError, "format version 95"):
            validate_project(self.document(files=files, version=94))

    def test_files_on_another_kind_or_malformed_entries_are_refused(self) -> None:
        with self.assertRaisesRegex(ProjectFileError, "Only a query written as a script"):
            validate_project(self.document(files=[{"script_path": "x", "path": "y"}], kind="inline"))
        bad = {
            "extra key": [{"script_path": "x", "path": "y", "extra": 1}],
            "duplicate script path": [{"script_path": "x", "path": "y"}, {"script_path": "x", "path": "z"}],
            "empty path": [{"script_path": "x", "path": ""}],
            "too many": [{"script_path": str(i), "path": "y"} for i in range(9)],
            "long path": [{"script_path": "x", "path": "y" * 1025}],
        }
        for label, files in bad.items():
            with self.subTest(files=label):
                with self.assertRaises(ProjectFileError):
                    validate_project(self.document(files=files))


class ControllerFileTests(CsvFileTestCase):
    def make_query(self, controller: StudioController, csv: Path, name: str = "Sales") -> str:
        script = head_script(str(csv))
        self.assertTrue(controller.create_query_from_script(name, script, files={str(csv): str(csv)}))
        return str(controller.activeTableId)

    def test_save_reopen_save_as_and_moved_project_keep_the_file(self) -> None:
        project_dir = self.root / "project"
        project_dir.mkdir()
        csv = self.write("project/data.csv", b"Count,Name\n3,Anna\n")
        controller = self.controller()
        source_id = self.make_query(controller, csv)
        project_path = project_dir / "one.aproj"
        self.assertTrue(controller._save_to(project_path))
        reopened = self.controller("reopened.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual(reopened._loaded_candidates[source_id].rows[0]["Name"], "Anna")

        other_dir = self.root / "other"
        other_dir.mkdir()
        self.assertTrue(reopened._save_to(other_dir / "two.aproj"))
        again = self.controller("again.ini")
        self.assertTrue(again.open_project_path(other_dir / "two.aproj"))
        self.assertEqual(again._loaded_candidates[source_id].rows[0]["Name"], "Anna")

        moved = self.root / "moved"
        shutil.move(str(project_dir), str(moved))
        moved_controller = self.controller("moved.ini")
        self.assertTrue(moved_controller.open_project_path(moved / "one.aproj"))
        self.assertEqual(moved_controller._loaded_candidates[source_id].rows[0]["Name"], "Anna")

    def test_missing_file_on_open_names_it_and_other_queries_load(self) -> None:
        csv = self.write("gone/data.csv", b"Count,Name\n3,Anna\n")
        controller = self.controller()
        source_id = self.make_query(controller, csv)
        self.assertTrue(controller.create_query_from_script("Other", query_text_script()))
        other_id = str(controller.activeTableId)
        project_path = self.root / "missing.aproj"
        self.assertTrue(controller._save_to(project_path))
        shutil.rmtree(self.root / "gone")
        reopened = self.controller("missing_reopen.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertIn("data.csv", reopened._source_load_errors[source_id])
        self.assertIn(other_id, reopened._loaded_candidates)
        self.assertEqual(reopened._project["data_sources"][0]["files"][0]["script_path"], str(csv))
        resave = self.root / "resaved.aproj"
        self.assertTrue(reopened._save_to(resave))
        self.assertIn(str(csv), resave.read_text(encoding="utf-8"))

    def test_refresh_all_reads_changed_rows_and_refused_refresh_keeps_data(self) -> None:
        csv = self.write("live.csv", b"Count,Name\n3,Anna\n")
        controller = self.controller()
        source_id = self.make_query(controller, csv)
        csv.write_bytes(b"Count,Name\n3,Anna\n4,Ben\n")
        controller.refresh_all_sources()
        self.assertEqual(len(controller._loaded_candidates[source_id].rows), 2)
        csv.write_bytes(b"PK\x03\x04 not a csv")  # a zip container is refused (FILE1 keeps the CSV container check)
        controller.refresh_all_sources()
        self.assertEqual(len(controller._loaded_candidates[source_id].rows), 2)
        self.assertEqual(controller._project["data_sources"][0]["files"][0]["path"], str(csv.resolve()))
        csv.unlink()
        controller.refresh_all_sources()
        self.assertEqual(len(controller._loaded_candidates[source_id].rows), 2)
        self.assertIn(source_id, controller._source_load_errors)


class DialogFlowTests(CsvFileTestCase):
    def test_blank_query_paste_choose_done_save_reopen_and_refresh(self) -> None:
        csv = self.write("dialog.csv", b"Count,Name\n3,Anna\n")
        controller = self.controller()
        from analytics_studio.power_query_m import BLANK_QUERY_TEMPLATE
        from analytics_studio.file_import import ImportCandidate

        empty = ImportCandidate(
            kind="m_query", headers=[], rows=[], options={"name": "Query1"}, notices=[],
            source_id="blank-query", column_types={},
        )
        dialog = PowerQueryMEditorDialog(empty, [], "Query1", initial_script=BLANK_QUERY_TEMPLATE, whole_query=True)
        script = head_script(str(csv))
        dialog.editor.setPlainText(script)
        dialog._preview_whole_query(script)
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertFalse(dialog.choose_file_button.isHidden())
        self.assertEqual(dialog.choose_file_button.text(), "Choose file...")
        self.assertEqual(dialog.choose_file_button.objectName(), "chooseQueryFileButton")
        with patch("analytics_studio.power_query_m.QFileDialog.getOpenFileName",
                   return_value=(str(csv), "CSV files (*.csv *.txt *.tsv)")) as chooser:
            dialog.choose_file_button.click()
        self.assertEqual(chooser.call_count, 1)
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertEqual(dialog.choose_file_button.text(), "Change file...")
        self.assertIn(str(csv), dialog.status_label.text())
        files = {script_path: mac for script_path, (mac, _) in dialog.query_files.items()}
        self.assertTrue(controller.create_query_from_script("Query1", script, candidate=dialog.candidate, files=files))
        source_id = str(controller.activeTableId)
        project_path = self.root / "dialog.aproj"
        self.assertTrue(controller._save_to(project_path))
        reopened = self.controller("dialog_reopen.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual(reopened._loaded_candidates[source_id].rows[0]["Name"], "Anna")
        csv.write_bytes(b"Count,Name\n3,Anna\n5,Eve\n")
        reopened.refresh_all_sources()
        self.assertEqual(len(reopened._loaded_candidates[source_id].rows), 2)


class Review2Tests(CsvFileTestCase):
    """Reviewer fixes: Change file, Refresh, help text, read errors, cell limit, unused entries, bad paths."""

    def make_query(self, controller: StudioController, csv: Path, name: str = "Sales") -> str:
        self.assertTrue(controller.create_query_from_script(name, head_script(str(csv)), files={str(csv): str(csv)}))
        return str(controller.activeTableId)

    def make_dialog(self, csv: Path) -> tuple[PowerQueryMEditorDialog, str]:
        from analytics_studio.file_import import ImportCandidate
        from analytics_studio.power_query_m import BLANK_QUERY_TEMPLATE

        empty = ImportCandidate(
            kind="m_query", headers=[], rows=[], options={"name": "Query1"}, notices=[],
            source_id="blank-query", column_types={},
        )
        dialog = PowerQueryMEditorDialog(empty, [], "Query1", initial_script=BLANK_QUERY_TEMPLATE, whole_query=True)
        script = head_script(str(csv))
        dialog.editor.setPlainText(script)
        dialog._preview_whole_query(script)
        return dialog, script

    def choose(self, dialog: PowerQueryMEditorDialog, path: Path | str) -> None:
        with patch("analytics_studio.power_query_m.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            dialog.choose_file_button.click()

    def test_change_file_to_a_refused_file_disables_done_and_keeps_no_old_rows(self) -> None:
        good = self.write("good.csv", b"Count,Name\n3,Anna\n")
        quoted = self.write("quoted.csv", b"PK\x03\x04 zip bytes")  # FILE1: a double quote is no longer a refusal
        dialog, _ = self.make_dialog(good)
        self.choose(dialog, good)
        self.assertTrue(dialog.done_button.isEnabled())
        self.choose(dialog, quoted)
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertIsNone(dialog._candidate)
        self.assertEqual(dialog.previewed_files, {})
        self.assertIn("Excel workbook", dialog.status_label.text())
        dialog._accept_query()  # Done cannot create the table from the old rows
        self.assertIsNone(dialog._candidate)

    def test_change_file_to_a_conversion_error_keeps_done_enabled(self) -> None:
        # FIX23: the unconvertible cell is an error cell that loads as blank; the file is accepted (no refusal)
        good = self.write("good2.csv", b"Count,Name\n3,Anna\n")
        bad = self.write("bad2.csv", b"Count,Name\nabc,Anna\n")
        dialog, _ = self.make_dialog(good)
        self.choose(dialog, good)
        self.choose(dialog, bad)
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertIsNotNone(dialog._candidate)
        self.assertNotIn("could not be converted", dialog.status_label.text())

    def test_cancelled_chooser_keeps_the_previous_good_preview(self) -> None:
        good = self.write("kept.csv", b"Count,Name\n3,Anna\n")
        dialog, _ = self.make_dialog(good)
        self.choose(dialog, good)
        before = dialog.previewed_files
        self.choose(dialog, "")
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertEqual(dialog.previewed_files, before)

    def test_done_saves_the_files_the_preview_was_built_from(self) -> None:
        first = self.write("first.csv", b"Count,Name\n3,Anna\n")
        second = self.write("second.csv", b"Count,Name\n5,Eve\n")
        dialog, script = self.make_dialog(first)
        self.choose(dialog, first)
        self.choose(dialog, second)
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertEqual(dialog.previewed_files, {str(first): str(second)})
        controller = self.controller()
        files = dialog.previewed_files
        self.assertTrue(controller.create_query_from_script("Query1", script, candidate=dialog.candidate, files=files))
        source_id = str(controller.activeTableId)
        self.assertEqual(controller._loaded_candidates[source_id].rows[0]["Name"], "Eve")
        self.assertEqual(self.source_files(controller, source_id), [str(second.resolve())])

    @staticmethod
    def source_files(controller: StudioController, source_id: str) -> list[str]:
        source = next(item for item in controller._project["data_sources"] if item.get("id") == source_id)
        return [entry["path"] for entry in source.get("files", [])]

    def test_help_label_says_csv_files_you_choose(self) -> None:
        good = self.write("help.csv", b"Count,Name\n3,Anna\n")
        dialog, _ = self.make_dialog(good)
        text = dialog.help_label.text()
        self.assertIn("can read CSV files you choose", text)
        self.assertIn("cannot read other queries yet", text)
        self.assertNotIn("cannot read files", text)
        self.assertIn("Choose file...", dialog.help_label.toolTip())

    def test_refresh_button_is_enabled_for_a_query_that_reads_a_file(self) -> None:
        csv = self.write("refresh.csv", b"Count,Name\n3,Anna\n")
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Sales", head_script(str(csv)), files={str(csv): str(csv)}))
        self.assertTrue(controller.canRefreshSource)
        csv.write_bytes(b"Count,Name\n3,Anna\n4,Ben\n")
        controller.refresh_source()
        self.assertNotIn("holds its own data", controller.statusMessage)
        source_id = str(controller.activeTableId)
        self.assertEqual(len(controller._loaded_candidates[source_id].rows), 2)

    def test_a_query_without_files_still_has_nothing_to_refresh(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Text", query_text_script()))
        self.assertFalse(controller.canRefreshSource)
        controller.refresh_source()
        self.assertIn("holds its own data", controller.statusMessage)

    def test_unreadable_file_names_the_file(self) -> None:
        csv = self.write("locked.csv", b"Count,Name\n3,Anna\n")
        with patch("builtins.open", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaisesRegex(TransformationError, "locked.csv"):
                read_query_file(str(csv))

    def test_nul_in_a_path_is_a_refusal_not_a_crash(self) -> None:
        with self.assertRaises(TransformationError):
            read_query_file("bad\x00name.csv")

    def test_cell_pre_check_accepts_exactly_the_limit_with_a_trailing_newline(self) -> None:
        script = 'let S = Csv.Document(File.Contents("{p}"),[Delimiter=",", Columns=5, Encoding=65001]) in S'
        # header and two rows with a trailing newline: three line breaks, 3 x 5 = 15 = MAX_CELLS + columns
        data = b"a,b,c,d,e\n1,2,3,4,5\n6,7,8,9,0\n"
        path = str(self.write("limit.csv", data))
        with patch.object(query_source, "MAX_DATA_ROWS", 4), patch.object(query_source, "MAX_CELLS", 10):
            candidate = evaluate_m_query(script.replace("{p}", path), "src", "Q", files={path: data})
            self.assertEqual(len(candidate.rows), 3)
            too_long = b"a,b,c,d,e\n1,2,3,4,5\n6,7,8,9,0\n1,1,1,1,1\n"
            long_path = str(self.write("limit2.csv", too_long))
            with self.assertRaisesRegex(TransformationError, "cell import limit"):
                evaluate_m_query(script.replace("{p}", long_path), "src", "Q", files={long_path: too_long})

    def test_only_files_the_script_reads_are_read_on_refresh(self) -> None:
        csv = self.write("used.csv", b"Count,Name\n3,Anna\n")
        controller = self.controller()
        source_id = self.make_query(controller, csv)
        source = next(item for item in controller._project["data_sources"] if item.get("id") == source_id)
        source["files"].append({"script_path": "C:\\unused.csv", "path": str(self.root / "unused-missing.csv")})
        controller.refresh_all_sources()
        self.assertEqual(len(controller._loaded_candidates[source_id].rows), 1)
        self.assertNotIn(source_id, controller._source_load_errors)

    def test_bad_stored_paths_refuse_only_their_query_on_open(self) -> None:
        csv = self.write("bad_paths/data.csv", b"Count,Name\n3,Anna\n")
        controller = self.controller()
        source_id = self.make_query(controller, csv, name="Bad")
        self.assertTrue(controller.create_query_from_script("Other", query_text_script()))
        other_id = str(controller.activeTableId)
        project_path = self.root / "bad.aproj"
        self.assertTrue(controller._save_to(project_path))
        document = json.loads(project_path.read_text(encoding="utf-8"))
        for source in document["data_sources"]:
            if source["id"] == source_id:
                source["files"][0]["path"] = "~nosuchuser_csv1/data.csv"
        project_path.write_text(json.dumps(document), encoding="utf-8")
        reopened = self.controller("bad_reopen.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertIn(source_id, reopened._source_load_errors)
        self.assertIn(other_id, reopened._loaded_candidates)
        resaved = self.root / "bad_resaved.aproj"
        self.assertTrue(reopened._save_to(resaved))
        self.assertIn("~nosuchuser_csv1", resaved.read_text(encoding="utf-8"))


def query_text_script() -> str:
    return 'let S = #table(type table [A = text], {{"x"}}) in S'


if __name__ == "__main__":
    unittest.main()
