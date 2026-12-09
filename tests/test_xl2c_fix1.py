"""XL2c fix 1: the Excel read limits, the bounded part read (zip bomb), the source-error wording, the corrupt-file wording,
the non-literal path sentence and the missing-sheet message. The workbooks are built with the helper in
test_xl2c_excel_query (standard library only); files live in a temporary folder and nothing opens a window."""

from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from analytics_studio import m_query_source as query_source
from analytics_studio.m_engine import excel_workbook as XL
from analytics_studio.m_query_source import evaluate_m_query, read_query_file
from analytics_studio.transformations import TransformationError
from tests.test_xl2c_excel_query import book_script, make_xlsx


class Fix1Base(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def run_query(self, script: str, path: Path):
        return evaluate_m_query(script, "src", "Q", files={str(path): read_query_file(str(path), "excel")})


class LimitTests(Fix1Base):
    def test_limits_are_the_measured_values(self) -> None:
        self.assertEqual(XL.MAX_WORKBOOK_EXPANDED_BYTES, 32 * 1024 * 1024)
        self.assertEqual(XL.MAX_WORKBOOK_PART_BYTES, 32 * 1024 * 1024)
        self.assertEqual(XL.MAX_CELLS, 350_000)

    def test_realistic_mixed_workbook_loads(self) -> None:
        rows = [["c%d" % c for c in range(15)]]
        for r in range(20_000):
            rows.append([
                ("date", 45_000 + r % 900), f"Customer {r % 500}", r * 2.5, r % 2 == 1, None if r % 11 == 0 else r % 97,
                f"Region {r % 7}", 1.0 * (r % 1000), f"SKU-{r:06d}", r % 13, "note text", 12.5, f"Cat {r % 30}",
                r % 5, ("date", 45_100 + r % 50), "end",
            ])
        path = make_xlsx(self.root / "mixed.xlsx", [("Sheet1", rows)])
        script = book_script(path, "P")
        candidate = self.run_query(script, path)
        self.assertEqual(len(candidate.rows), 20_000)
        self.assertEqual(len(candidate.headers), 15)

    def test_a_part_over_the_limit_is_refused_by_the_bounded_read(self) -> None:
        # a zip bomb: a valid workbook whose sheet part is 40 MiB of spaces (a few KB compressed); the limit is counted on
        # the bytes produced, not on the size the zip header declares
        good = make_xlsx(self.root / "good.xlsx", [("Sheet1", [["a"], [1]])])
        path = self.root / "bomb.xlsx"
        with zipfile.ZipFile(good) as source, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for info in source.infolist():
                data = source.read(info.filename)
                if info.filename == "xl/worksheets/sheet1.xml":
                    data = data.replace(b"</worksheet>", b" " * (40 * 1024 * 1024) + b"</worksheet>")
                archive.writestr(info.filename, data)
        with self.assertRaises(TransformationError) as caught:
            self.run_query(book_script(path), path)
        self.assertTrue(str(caught.exception).startswith("The file is larger than the"), str(caught.exception))

    def test_refusal_stops_the_read_at_the_limit(self) -> None:
        # the reader stops as soon as the limit is passed: the number of bytes produced is bounded by the limit and one chunk
        class Counting(io.BytesIO):
            produced = 0

            def read(self, size: int = -1) -> bytes:
                chunk = super().read(size)
                Counting.produced += len(chunk)
                return chunk

        payload = b"\0" * (4 * 1024 * 1024)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("xl/sharedStrings.xml", payload)
        book = XL._Book(zipfile.ZipFile(io.BytesIO(buffer.getvalue())))
        with patch.object(XL, "MAX_WORKBOOK_PART_BYTES", 1024 * 1024), patch.object(XL, "MAX_WORKBOOK_EXPANDED_BYTES", 2 * 1024 * 1024):
            with self.assertRaises(XL.V.MError) as caught:
                book.read("xl/sharedStrings.xml")
        self.assertIn("exceeds the", caught.exception.message)
        self.assertLess(book.total, 1024 * 1024 + XL._READ_CHUNK + 1)

    def test_cell_limit_message_uses_the_excel_limit(self) -> None:
        path = make_xlsx(self.root / "small.xlsx", [("Sheet1", [["a", "b"], [1, 2], [3, 4]])])
        with patch.object(XL, "MAX_CELLS", 3):
            with self.assertRaises(TransformationError) as caught:
                self.run_query(book_script(path), path)
        self.assertEqual(str(caught.exception), "The table exceeds the 3-cell import limit.")


class ErrorWordingTests(Fix1Base):
    def test_source_error_cells_load_as_blanks_in_the_model(self) -> None:  # FIX23 (Power BI measured): no refusal
        from analytics_studio.controller import _model_candidate_with_format_errors_as_blank
        path = make_xlsx(self.root / "err.xlsx", [("Sheet1", [["Amount"], [("error", "#VALUE!")], [("error", "#N/A")], [3]])])
        script = book_script(path, 'Table.TransformColumnTypes(P, {{"Amount", type number}})')
        candidate = self.run_query(script, path)
        self.assertEqual(len(candidate.rows), 3)
        model = _model_candidate_with_format_errors_as_blank(candidate)
        self.assertEqual([row["Amount"] for row in model.rows][:2], [None, None])
        self.assertEqual(model.rows[2]["Amount"], 3)

    def test_type_conversion_failures_load_as_blanks_in_the_model(self) -> None:  # FIX23: no refusal, the cell is blank
        from analytics_studio.controller import _model_candidate_with_format_errors_as_blank
        path = make_xlsx(self.root / "text.xlsx", [("Sheet1", [["Amount"], ["abc"], [3]])])
        script = book_script(path, 'Table.TransformColumnTypes(P, {{"Amount", type number}})')
        candidate = self.run_query(script, path)
        self.assertEqual(len(candidate.rows), 2)
        self.assertIsNone(_model_candidate_with_format_errors_as_blank(candidate).rows[0]["Amount"])


class CorruptFileTests(Fix1Base):
    def test_truncated_zip_gets_the_not_an_xlsx_text(self) -> None:
        good = make_xlsx(self.root / "good.xlsx", [("Sheet1", [["a"], [1]])]).read_bytes()
        path = self.root / "truncated.xlsx"
        path.write_bytes(good[: len(good) // 2])
        with self.assertRaises(TransformationError) as caught:
            self.run_query(book_script(path), path)
        self.assertEqual(str(caught.exception), "This file is not an .xlsx workbook.")

    def test_pk_followed_by_garbage_gets_the_not_an_xlsx_text(self) -> None:
        path = self.root / "garbage.xlsx"
        path.write_bytes(b"PK\x03\x04" + b"garbage" * 50)
        with self.assertRaises(TransformationError) as caught:
            self.run_query(book_script(path), path)
        self.assertEqual(str(caught.exception), "This file is not an .xlsx workbook.")


class ScriptTextTests(Fix1Base):
    def test_non_literal_path_gets_the_text_sentence(self) -> None:
        # FIX17: a name bound to a text literal is now a literal path; a name bound to a concatenation still refuses
        script = 'let P = "x" & "y", S = Excel.Workbook(File.Contents(P)) in S'
        with self.assertRaises(TransformationError) as caught:
            query_source.script_file_paths(script)
        self.assertEqual(
            str(caught.exception),
            'Reading an Excel workbook is only supported as Excel.Workbook(File.Contents("path"), ...). '
            "The path must be written as text in the query, not as a parameter or a name.",
        )

    def test_literal_shape_refusal_has_no_sentence(self) -> None:
        with self.assertRaises(TransformationError) as caught:
            query_source.script_file_paths('let S = Excel.Workbook("x") in S')
        self.assertEqual(
            str(caught.exception),
            'Reading an Excel workbook is only supported as Excel.Workbook(File.Contents("path"), ...).',
        )

    def test_missing_sheet_names_the_sheet_and_the_available_names(self) -> None:
        path = make_xlsx(self.root / "two.xlsx", [("Sheet1", [["a"], [1]]), ("Other", [["b"], [2]])])
        script = (
            f'let Source = Excel.Workbook(File.Contents("{path}"), null, false), '
            'S = Source{[Item="Nope",Kind="Sheet"]}[Data] in S'
        )
        with self.assertRaises(TransformationError) as caught:
            self.run_query(script, path)
        self.assertEqual(str(caught.exception), "The workbook has no sheet named Nope. It has: Sheet1, Other.")

    def test_present_sheet_is_not_reported_as_missing(self) -> None:
        path = make_xlsx(self.root / "one.xlsx", [("Sheet1", [["a"], [1]])])
        candidate = self.run_query(book_script(path), path)
        self.assertEqual(candidate.headers, ["a"])


if __name__ == "__main__":
    unittest.main()
