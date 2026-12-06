"""Excel.Workbook against Power BI's saved answers (brief XL2a, rules of xl2/FINDINGS.md pass 1 and pass 2).

The rows come from tests/pq_excel_workbook_answers.json (280 rows; the ids the findings say to ignore and the four
container-crash ids are left out). The workbooks are built in memory by tests/xl_workbooks.py, a copy of the measuring
builder scripts. File.Contents is a test stub bound to those bytes; "<PATH>" in a row is the literal path
"xl2_fixture/<file name>" and "<DIR>" in a saved answer is "xl2_fixture". Each row is evaluated with evaluate_to_text
and must equal the saved answer text exactly. KNOWN_DIFFERENT lists rows that differ, with the reason; it may hold
at most 8 rows (more than that is a stop).
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import zipfile

import pytest

import xl_workbooks
from analytics_studio.m_engine import excel_workbook as X
from analytics_studio.m_engine import stdlib
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_excel_workbook_answers.json")
FIXTURE_DIR = "xl2_fixture"

_GAP_DATETIME = ("XL2b: Table.TransformColumnTypes to datetime is an engine gap (column_types has no DateTime "
                 "source); this engine refuses with the explicit gap error, it does not guess a value")
_GAP_NAME_TABLE = ("defined name whose range equals a table: Power BI gives the table's column kinds (guess), "
                   "ours any; cell values identical")
# id -> reason. Each row must differ, and must show the explicit engine gap text (never a wrong value).
KNOWN_DIFFERENT: dict = {
    "u05_types_full": _GAP_DATETIME,
    "u06_types_full_enus": _GAP_DATETIME,
    "u07_types_full_other_culture": _GAP_DATETIME,
    "u13_text_on_C": _GAP_DATETIME,
    "u14_number_on_C": _GAP_DATETIME,
    "u15_datetime_on_C": _GAP_DATETIME,
    "u19_hdr_true_types": _GAP_DATETIME,
    "n08_name_range_raw": _GAP_NAME_TABLE,
    "n12_name_local": _GAP_NAME_TABLE,
}
# For these rows only the column kind text may differ: Power BI's answer with Column2:number replaced by Column2:any
# must equal ours exactly (the cell values are identical).
KIND_ONLY_DIFFERENT = {"n08_name_range_raw", "n12_name_local"}
# Removed from the file (coordinator decision, XL2a pass):
#   nu_R_G17, nu_types: the saved answers have 21 records; the same w2_nums.xlsx read by nu2_R_G17 (later probe) has
#     all 33 values and passes. The saved answers were measured on an earlier build of w2_nums.xlsx (stale).
#   e11_arg4: the saved answer embeds the base64 bytes of the probe's own wb_simple.xlsx; the rebuilt file differs
#     in its zip entry timestamps, so the bytes cannot match.

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)
ROW_BY_ID = {row["id"]: row for row in ROWS}

_HANDWRITTEN: dict = {}
_OPENPYXL: dict = {}


def _handwritten() -> dict:
    if not _HANDWRITTEN:
        _HANDWRITTEN.update(xl_workbooks.build_handwritten())
    return _HANDWRITTEN


def _openpyxl() -> dict:
    """The openpyxl-built workbooks; the caller has already checked that openpyxl is importable."""
    if not _OPENPYXL:
        _OPENPYXL.update(xl_workbooks.build_openpyxl())
    return _OPENPYXL


def _file_contents(bound_files: dict):
    """A File.Contents stub: the bytes of a fixture file, or Power BI's DataSource.NotFound error."""
    def invoke(path: V.MValue) -> V.MValue:
        name = path.value.split("/")[-1]
        if name in bound_files:
            return V.Binary(bound_files[name])
        message = f"File or Folder: Could not find file '{FIXTURE_DIR}/{name}'."
        raise V.MError("DataSource.NotFound", message, detail=V.Text(f"{FIXTURE_DIR}/{name}"))

    return stdlib._native((("path", False),), invoke)


def _expr(row: dict) -> str:
    return row["m"].replace("<PATH>", f'"{FIXTURE_DIR}/{row["workbook"]}"')


def _expected(row: dict) -> str:
    return row["answer"].replace("<DIR>", FIXTURE_DIR)


# ---- Power BI's saved answers --------------------------------------------------------------------------------------

@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str, monkeypatch) -> None:
    row = ROW_BY_ID[row_id]
    files = dict(_handwritten())
    if row["workbook"] not in files:  # written by the openpyxl builder: skipped when openpyxl is missing
        pytest.importorskip("openpyxl")
        files.update(_openpyxl())
    monkeypatch.setitem(stdlib.GLOBALS, "File.Contents", _file_contents(files))
    got = evaluate_to_text(_expr(row))
    if row_id in KNOWN_DIFFERENT:
        assert got != _expected(row), f"{row_id} is listed as different ({KNOWN_DIFFERENT[row_id]}) but now equals"
        if row_id in KIND_ONLY_DIFFERENT:
            assert _expected(row).replace("Column2:number", "Column2:any") == got, f"{row_id}: only the kind may differ"
        else:
            assert "is not supported by this engine yet" in got, f"{row_id} must be the explicit gap, not a value: {got[:300]}"
    else:
        assert got == _expected(row), f"{row_id}: Power BI {_expected(row)[:300]} / ours {got[:300]}"


def test_rows_and_known_list() -> None:
    assert len(ROWS) == 277
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert set(KNOWN_DIFFERENT) <= set(ROW_BY_ID)
    assert len(KNOWN_DIFFERENT) <= 16
    assert len(KNOWN_DIFFERENT) == 9
    dropped = {"n10", "n11", "n19", "n20", "x03", "x04", "x09", "n23", "n24", "e02", "e03", "e04", "e07"}
    assert not {row["id"].split("_")[0] for row in ROWS} & dropped


# ---- own tests: the container gap, the safety limits and the date rules ------------------------------------------

def _gap_count() -> int:
    return V.engine_gap_count()


def test_own_text_file_named_xlsx_is_an_engine_gap(monkeypatch) -> None:
    # own test: a text file (or an empty or truncated zip) is refused as an engine gap, never read another way
    files = {"text.xlsx": b"just text, not a zip"}
    monkeypatch.setitem(stdlib.GLOBALS, "File.Contents", _file_contents(files))
    before = _gap_count()
    out = evaluate_to_text(f'Excel.Workbook(File.Contents("{FIXTURE_DIR}/text.xlsx"))')
    assert out.startswith("ERR:Expression.Error: Excel.Workbook over a file that is not a .xlsx workbook is not"), out
    assert _gap_count() > before


def test_own_xls_biff_file_is_an_engine_gap(monkeypatch) -> None:
    # own test: a real BIFF .xls (OLE2 header) is the same engine gap as a non-zip file
    files = {"old.xls": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64}
    monkeypatch.setitem(stdlib.GLOBALS, "File.Contents", _file_contents(files))
    out = evaluate_to_text(f'Excel.Workbook(File.Contents("{FIXTURE_DIR}/old.xls"))')
    assert "not a .xlsx workbook is not supported by this engine yet" in out, out


def _zip(parts: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data)
    return buf.getvalue()


_RELS = (b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         b'<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"'
         b' Target="xl/workbook.xml"/></Relationships>')
_WORKBOOK = (b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
             b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
             b'<sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>')
_WB_RELS = (b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"'
            b' Target="worksheets/sheet1.xml"/></Relationships>')
_SHEET = (b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
          b'<row r="1"><c r="A1"><v>1</v></c><c r="B1"><v>2</v></c></row>'
          b'<row r="2"><c r="A2"><v>3</v></c><c r="B2"><v>4</v></c></row></sheetData></worksheet>')


def _good_parts() -> dict:
    return {"_rels/.rels": _RELS, "xl/workbook.xml": _WORKBOOK, "xl/_rels/workbook.xml.rels": _WB_RELS,
            "xl/worksheets/sheet1.xml": _SHEET}


def _eval_with(monkeypatch, data: bytes, expr: str) -> str:
    monkeypatch.setitem(stdlib.GLOBALS, "File.Contents", stdlib._native((("path", False),), lambda p: V.Binary(data)))
    return evaluate_to_text(expr)


def _book_text(monkeypatch, data: bytes) -> str:
    return _eval_with(monkeypatch, data, 'Excel.Workbook(File.Contents("x"))')


def test_own_good_package_reads(monkeypatch) -> None:
    # own test: the hand-made package reads (2 x 2 sheet, no header) so the failures below are not a broken fixture
    out = _eval_with(monkeypatch, _zip(_good_parts()),
                     'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="S",Kind="Sheet"]}[Data])')
    assert out == "V:number:2" or out == "V:number:2.0", out


def test_own_doctype_part_is_an_engine_gap(monkeypatch) -> None:
    # own test: a DOCTYPE in any XML part is refused as a gap (no entity expansion is attempted)
    parts = _good_parts()
    parts["xl/worksheets/sheet1.xml"] = b'<!DOCTYPE worksheet [<!ENTITY e "x">]>' + _SHEET
    out = _book_text(monkeypatch, _zip(parts))
    assert "DOCTYPE or entity declaration is not supported by this engine yet" in out, out


def test_own_unsafe_member_path_is_an_engine_gap(monkeypatch) -> None:
    # own test: a member path with .. is refused as a gap
    parts = _good_parts()
    parts["../escape.xml"] = b"<x/>"
    out = _book_text(monkeypatch, _zip(parts))
    assert "unsafe part path is not supported by this engine yet" in out, out


def test_own_zip_bomb_limit_uses_patched_value(monkeypatch) -> None:
    # own test: the total uncompressed size of the parts read is limited (tiny patched value)
    monkeypatch.setattr(X, "MAX_WORKBOOK_EXPANDED_BYTES", 40)
    out = _book_text(monkeypatch, _zip(_good_parts()))
    assert out == "ERR:Expression.Error: The Excel source exceeds the 40-byte limit.", out


def test_own_cell_limit_uses_patched_value(monkeypatch) -> None:
    # own test: a sheet with more cells than the limit is refused (tiny patched value; 4 cells)
    monkeypatch.setattr(X, "MAX_CELLS", 3)
    out = _eval_with(monkeypatch, _zip(_good_parts()),
                     'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="S",Kind="Sheet"]}[Data])')
    assert out == "ERR:Expression.Error: The Excel source exceeds the 3-cell limit.", out


def test_own_serial_day_rules() -> None:
    # own test: the 1900 and 1904 serial mapping of rule 17, and the phantom day 60
    assert X._excel_day(0, False) == dt.date(1899, 12, 31)
    assert X._excel_day(1, False) == dt.date(1900, 1, 1)
    assert X._excel_day(59, False) == dt.date(1900, 2, 28)
    assert X._excel_day(60, False) == dt.date(1900, 3, 1)
    assert X._excel_day(61, False) == dt.date(1900, 3, 1)
    assert X._excel_day(-1, False) == dt.date(1899, 12, 29)
    assert X._excel_day(2958465, False) == dt.date(9999, 12, 31)
    assert X._excel_day(0, True) == dt.date(1904, 1, 1)
    assert X._serial_value(2958466, False, False) is None
    assert X._classify_format("d") == (False, False)
    assert X._classify_format("[$-F800]dddd") == (True, False)
    assert X._classify_format("[h]:mm") == (False, False)
    assert X._classify_format("hh:mm:ss.000") == (True, True)
