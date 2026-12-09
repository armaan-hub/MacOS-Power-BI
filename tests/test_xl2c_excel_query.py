"""XL2c: a query script can read an Excel workbook through Excel.Workbook(File.Contents("path"), ...).

The workbooks are built here with the standard library (zipfile), so no spreadsheet package is needed. The file chooser is
patched and never opens; every message box is patched. Files live in a temporary folder."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio import m_query_source as query_source
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_query_source import FileChoiceNeeded, evaluate_m_query, read_query_file
from analytics_studio.power_query_m import PowerQueryMEditorDialog
from analytics_studio.transformations import TransformationError

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SHAPE_TEXT = 'Reading an Excel workbook is only supported as Excel.Workbook(File.Contents("path"), ...).'


def _column_letters(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _cell(ref: str, value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, tuple) and value[0] == "date":  # an Excel serial with the date style
        return f'<c r="{ref}" s="1"><v>{value[1]}</v></c>'
    if isinstance(value, tuple) and value[0] == "error":
        return f'<c r="{ref}" t="e"><v>{value[1]}</v></c>'
    if isinstance(value, bool):
        return f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{ref}"><v>{value}</v></c>'
    return f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'


def make_xlsx(path: Path, sheets: list[tuple[str, list[list[object]]]]) -> Path:
    """A minimal .xlsx: one worksheet part per (name, rows). Rows hold text, numbers, booleans, None or
    ("date", serial) / ("error", text) tuples."""
    parts: dict[str, str] = {}
    overrides: list[str] = []
    sheet_entries: list[str] = []
    rels: list[str] = []
    for number, (name, rows) in enumerate(sheets, 1):
        body = "".join(
            f'<row r="{r}">' + "".join(_cell(f"{_column_letters(c)}{r}", v) for c, v in enumerate(row)) + "</row>"
            for r, row in enumerate(rows, 1)
        )
        parts[f"xl/worksheets/sheet{number}.xml"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet {NS}><sheetData>{body}</sheetData></worksheet>'
        )
        overrides.append(
            f'<Override PartName="/xl/worksheets/sheet{number}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
        sheet_entries.append(f'<sheet name="{escape(name)}" sheetId="{number}" r:id="rId{number}"/>')
        rels.append(f'<Relationship Id="rId{number}" Type="{RT}/worksheet" Target="worksheets/sheet{number}.xml"/>')
    rels.append(f'<Relationship Id="rId{len(sheets) + 1}" Type="{RT}/styles" Target="styles.xml"/>')
    parts["xl/workbook.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook {NS} {REL}><sheets>{"".join(sheet_entries)}</sheets></workbook>'
    )
    parts["xl/_rels/workbook.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{"".join(rels)}</Relationships>'
    )
    parts["xl/styles.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet {NS}><cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs></styleSheet>'
    )
    parts["_rels/.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{RT}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    )
    overrides.append('<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>')
    overrides.append('<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>')
    parts["[Content_Types].xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>' + "".join(overrides) + "</Types>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in parts:
            archive.writestr(name, parts[name])
    return path


def book_script(path: Path, body: str = "P", options: str = "null, false") -> str:
    """A query that reads Sheet1 of the workbook and promotes its first row to headers."""
    return (
        f'let Source = Excel.Workbook(File.Contents("{path}"), {options}), '
        'S1 = Source{[Item="Sheet1",Kind="Sheet"]}[Data], '
        "P = Table.PromoteHeaders(S1, [PromoteAllScalars=true]) "
        f"in {body}"
    )


ROWS = [
    ["Date", "Amount", "Name", "Flag", "Stamp", "Count"],
    [("date", 45292), 12, "a", True, 45292.5, 3],
    [("date", 45293), None, "b", False, None, 4],
]


class ExcelQueryTestCase(unittest.TestCase):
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

    def workbook(self, name: str = "Book.xlsx", rows: list | None = None) -> Path:
        return make_xlsx(self.root / name, [("Sheet1", ROWS if rows is None else rows)])

    def run_query(self, script: str, *paths: Path):
        files = {str(p): read_query_file(str(p), "excel") for p in paths}
        return evaluate_m_query(script, "src", "Q", files=files)

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))


class WorkbookReadTests(ExcelQueryTestCase):
    def test_promote_headers_gives_rows_and_types(self) -> None:
        path = self.workbook()
        candidate = self.run_query(book_script(path), path)
        self.assertEqual(candidate.headers, ["Date", "Amount", "Name", "Flag", "Stamp", "Count"])
        self.assertEqual(candidate.column_types["Date"], "any")  # no type step: never guessed from the values
        self.assertEqual(candidate.column_types["Name"], "text")
        self.assertEqual(candidate.column_types["Flag"], "any")
        self.assertEqual(candidate.rows[0]["Date"], date(2024, 1, 1))
        self.assertEqual(candidate.rows[0]["Name"], "a")
        self.assertIs(candidate.rows[0]["Flag"], True)
        self.assertIsNone(candidate.rows[1]["Amount"])

    def test_changed_type_steps_give_each_type(self) -> None:
        path = self.workbook()
        body = (
            'Table.TransformColumnTypes(P, {{"Date", type date}, {"Amount", Int64.Type}, {"Name", type text}, '
            '{"Flag", type logical}, {"Stamp", type datetime}, {"Count", type number}})'
        )
        candidate = self.run_query(book_script(path, body), path)
        self.assertEqual(
            candidate.column_types,
            {"Date": "date", "Amount": "whole_number", "Name": "text", "Flag": "boolean", "Stamp": "datetime",
             "Count": "decimal_number"},
        )
        self.assertEqual(candidate.rows[0]["Stamp"], datetime(2024, 1, 1, 12, 0))
        self.assertEqual(candidate.rows[0]["Amount"], 12)
        self.assertIsNone(candidate.rows[1]["Stamp"])

    def test_navigation_by_item_gives_the_sheet(self) -> None:
        path = self.workbook()
        script = f'let S = Excel.Workbook(File.Contents("{path}"), null, false) in S{{[Item="Sheet1",Kind="Sheet"]}}[Data]'
        candidate = self.run_query(script, path)
        self.assertEqual(candidate.headers, ["Column1", "Column2", "Column3", "Column4", "Column5", "Column6"])
        self.assertEqual(len(candidate.rows), 3)

    def test_two_workbooks_and_one_read_twice(self) -> None:
        first = self.workbook("A.xlsx", [["X"], [1]])
        second = make_xlsx(self.root / "B.xlsx", [("Sheet1", [["Y"], [2]])])
        script = (
            f'let A = Excel.Workbook(File.Contents("{first}"), null, false){{[Item="Sheet1",Kind="Sheet"]}}[Data], '
            f'B = Excel.Workbook(File.Contents("{second}"), null, false){{[Item="Sheet1",Kind="Sheet"]}}[Data], '
            f'C = Excel.Workbook(File.Contents("{first}"), null, false){{[Item="Sheet1",Kind="Sheet"]}}[Data] in A'
        )
        candidate = self.run_query(script, first, second)
        self.assertEqual(candidate.headers, ["Column1"])
        self.assertEqual(candidate.rows, [{"Column1": "X"}, {"Column1": 1}])
        self.assertEqual(query_source.script_file_reads(script), {str(first): "excel", str(second): "excel"})

    def test_other_arguments_are_left_to_the_engine(self) -> None:
        path = self.workbook()
        script = f'let S = Excel.Workbook(File.Contents("{path}"), [Foo=1]) in S'
        self.assertEqual(query_source.script_file_paths(script), (str(path),))
        with self.assertRaises(TransformationError) as caught:
            self.run_query(script, path)
        self.assertEqual(str(caught.exception), "The M script failed: The Excel.Workbook parameter 'Foo' is invalid.")


class WorkbookRefusalTests(ExcelQueryTestCase):
    def test_error_cell_loads_as_a_blank_in_the_model(self) -> None:  # FIX23: no refusal; the error cell is blank in the model
        from analytics_studio.controller import _model_candidate_with_format_errors_as_blank
        path = self.workbook(rows=[["Amount"], [("error", "#VALUE!")], [3]])
        script = book_script(path, 'Table.TransformColumnTypes(P, {{"Amount", type number}})')
        candidate = self.run_query(script, path)
        self.assertEqual(len(candidate.rows), 2)
        model = _model_candidate_with_format_errors_as_blank(candidate)
        self.assertIsNone(model.rows[0]["Amount"])
        self.assertEqual(model.rows[1]["Amount"], 3)

    def test_wrong_suffix_is_refused_and_names_the_right_ones(self) -> None:
        path = self.root / "Book.csv"
        make_xlsx(path, [("Sheet1", ROWS)])
        with self.assertRaises(TransformationError) as caught:
            read_query_file(str(path), "excel")
        self.assertEqual(str(caught.exception), "A query can only read an .xlsx or .xlsm workbook.")

    def test_xls_and_xlsb_are_refused_with_the_save_as_text(self) -> None:
        for name in ("Old.xls", "Binary.xlsb"):
            path = self.root / name
            make_xlsx(path, [("Sheet1", ROWS)])
            with self.subTest(name=name), self.assertRaises(TransformationError) as caught:
                read_query_file(str(path), "excel")
            self.assertEqual(str(caught.exception), ".xls and .xlsb cannot be read; save the workbook as .xlsx.")

    def test_csv_renamed_xlsx_is_refused_by_the_container_check(self) -> None:
        path = self.root / "Renamed.xlsx"
        path.write_bytes(b"Count,Name\n1,x\n")
        script = book_script(path)
        with self.assertRaises(TransformationError) as caught:
            self.run_query(script, path)
        self.assertEqual(str(caught.exception), "This file is not an .xlsx workbook.")

    def test_xlsx_given_to_a_csv_script_is_refused(self) -> None:
        path = self.workbook()
        script = f'let S = Csv.Document(File.Contents("{path}"), [Delimiter=",", Encoding=65001]) in S'
        with self.assertRaises(TransformationError) as caught:
            evaluate_m_query(script, "src", "Q", files={str(path): path.read_bytes()})
        self.assertEqual(str(caught.exception), query_source.CSV_IS_EXCEL_REFUSAL)

    def test_excel_shape_refusals(self) -> None:
        for script in (
            'let S = Excel.Workbook("x") in S',
            "let S = Excel.Workbook(#binary({})) in S",
            'let S = Excel.Workbook(File.Contents("x"), null, null, null) in S',
        ):
            with self.subTest(script=script), self.assertRaises(TransformationError) as caught:
                query_source.script_file_paths(script)
            self.assertEqual(str(caught.exception), SHAPE_TEXT)

    def test_oversize_workbook_is_refused_before_it_is_read(self) -> None:
        path = self.workbook()
        with patch.object(query_source, "MAX_SOURCE_BYTES", 64):
            with self.assertRaises(TransformationError) as caught:
                read_query_file(str(path), "excel")
        self.assertIn("larger than the", str(caught.exception))

    def test_same_file_read_as_csv_and_excel_is_refused(self) -> None:
        path = self.workbook()
        script = (
            f'let A = Excel.Workbook(File.Contents("{path}"), null, false), '
            f'B = Csv.Document(File.Contents("{path}"), [Delimiter=","]) in A'
        )
        with self.assertRaises(TransformationError) as caught:
            query_source.script_file_paths(script)
        self.assertIn("Read it one way", str(caught.exception))

    def test_unchosen_workbook_asks_for_the_file(self) -> None:
        path = self.workbook()
        with self.assertRaises(FileChoiceNeeded) as caught:
            evaluate_m_query(book_script(path), "src", "Q")
        self.assertEqual(caught.exception.script_paths, (str(path),))
        self.assertEqual(query_source.script_file_reads(book_script(path)), {str(path): "excel"})


class DialogTests(ExcelQueryTestCase):
    def dialog(self) -> PowerQueryMEditorDialog:
        from analytics_studio.power_query_m import BLANK_QUERY_TEMPLATE

        empty = ImportCandidate(
            kind="m_query", headers=[], rows=[], options={"name": "Query1"}, notices=[],
            source_id="blank-query", column_types={},
        )
        return PowerQueryMEditorDialog(empty, [], "Query1", initial_script=BLANK_QUERY_TEMPLATE, whole_query=True)

    def test_choose_file_prompt_offers_workbooks_and_previews_the_rows(self) -> None:
        path = self.workbook()
        dialog = self.dialog()
        script = book_script(path)
        dialog.editor.setPlainText(script)
        dialog._preview_whole_query(script)
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertFalse(dialog.choose_file_button.isHidden())
        self.assertEqual(dialog.choose_file_button.text(), "Choose file...")
        with patch("analytics_studio.power_query_m.QFileDialog.getOpenFileName",
                   return_value=(str(path), "")) as chooser:
            dialog.choose_file_button.click()
        self.assertEqual(chooser.call_args.args[3], "Excel workbooks (*.xlsx *.xlsm)")
        self.assertTrue(dialog.done_button.isEnabled())
        self.assertEqual(dialog.choose_file_button.text(), "Change file...")
        self.assertIn(str(path), dialog.status_label.text())

    def test_refused_workbook_keeps_done_disabled(self) -> None:
        path = self.workbook()
        dialog = self.dialog()
        script = book_script(path)
        dialog.editor.setPlainText(script)
        dialog._preview_whole_query(script)
        bad = self.root / "not_zip.xlsx"
        bad.write_bytes(b"Count,Name\n1,x\n")
        with patch("analytics_studio.power_query_m.QFileDialog.getOpenFileName", return_value=(str(bad), "")):
            dialog.choose_file_button.click()
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertIn("This file is not an .xlsx workbook.", dialog.status_label.text())

    def test_help_text_mentions_excel_workbooks(self) -> None:
        dialog = self.dialog()
        self.assertIn("Excel workbooks", dialog.help_label.text())

    def test_create_save_reopen_and_refresh_after_the_workbook_changes(self) -> None:
        path = self.workbook()
        controller = self.controller()
        dialog = self.dialog()
        script = book_script(path)
        dialog.editor.setPlainText(script)
        dialog._preview_whole_query(script)
        with patch("analytics_studio.power_query_m.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            dialog.choose_file_button.click()
        files = {script_path: mac for script_path, (mac, _) in dialog.query_files.items()}
        self.assertTrue(controller.create_query_from_script("Query1", script, candidate=dialog.candidate, files=files))
        source_id = str(controller.activeTableId)
        project_path = self.root / "excel.aproj"
        self.assertTrue(controller._save_to(project_path))
        reopened = self.controller("excel_reopen.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual(reopened._loaded_candidates[source_id].rows[0]["Name"], "a")
        make_xlsx(path, [("Sheet1", [["Date", "Amount", "Name", "Flag", "Stamp", "Count"], [("date", 45292), 1, "Eve", True, None, 5]])])
        reopened.refresh_all_sources()
        self.assertEqual(reopened._loaded_candidates[source_id].rows[0]["Name"], "Eve")


if __name__ == "__main__":
    unittest.main()
