"""Excel.Workbook XL2b: DateTime column conversions, the 1904 date system, whitespace-only values, the header collision
rule and the empty-row budget. Expected texts are Power BI's (the measured cases in the brief). Workbooks are built in
memory with the helpers of test_excel_workbook_fix1; the budget tests patch the limit small.
"""
from __future__ import annotations

import datetime as dt
import io
import zipfile

import pytest

from analytics_studio.m_engine import column_types as C
from analytics_studio.m_engine import excel_workbook as X
from analytics_studio.m_engine import values as V
from test_excel_workbook_fix1 import NOHDR, WB, cell, make_xlsx, run, sheet_data
from test_excel_workbook_fix2 import STYLES_DATE

NOHDR_A = 'Excel.Workbook(File.Contents("x"))'


def _with_1904(data: bytes) -> bytes:
    """The same workbook with workbookPr date1904 = 1 (the 1904 date system)."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in src.namelist():
            body = src.read(name)
            if name == "xl/workbook.xml":
                text = body.decode("utf-8")
                head, rest = text.split(">", 1)
                body = (head + '><workbookPr date1904="1"/>' + rest).encode("utf-8")
            dst.writestr(name, body)
    return out.getvalue()


def _one_date_cell(serial: str, data_1904: bool) -> bytes:
    data = make_xlsx([("S", sheet_data({1: [cell("A1", serial, style=1)]}))], styles=STYLES_DATE)
    return _with_1904(data) if data_1904 else data


# ---- 1. the 1904 date system: negative serials use floor arithmetic from 1904-01-01 (measured)

@pytest.mark.parametrize("serial,expected", [
    ("-0.9999", "datetime:1903-12-31T00:00:08.6400000"),
    ("-0.5", "datetime:1903-12-31T12:00:00.0000000"),
    ("-1.0000001", "datetime:1903-12-30T23:59:59.9910000"),
    ("-31.5", "datetime:1903-11-30T12:00:00.0000000"),
    ("-366.25", "datetime:1902-12-30T18:00:00.0000000"),
])
def test_1904_negative_serial_is_floor_arithmetic(monkeypatch, serial, expected) -> None:
    out = run(monkeypatch, _one_date_cell(serial, True), f'{NOHDR_A}{{0}}[Data]{{0}}[Column1]')
    assert out == f"V:{expected}", out


# ---- 2. the 1904 date system: past 9999-12-31 the value is the number plus 1462 (measured)

def test_1904_limit_is_9999_12_31() -> None:
    assert X._LAST_1904_SERIAL == 2957003
    assert X._SERIAL_1904_SHIFT == 1462


@pytest.mark.parametrize("serial,expected", [
    ("2958464.99999999", "2959926.99999999"),
    ("2958465", "2959927"),
    ("2958466", "2959928"),
    ("2958465.5", "2959927.5"),
])
def test_1904_large_serial_is_number_plus_1462(monkeypatch, serial, expected) -> None:
    out = run(monkeypatch, _one_date_cell(serial, True), f'{NOHDR_A}{{0}}[Data]{{0}}[Column1]')
    assert out == f"V:number:{expected}", out


def test_1904_last_valid_serial_is_still_a_date(monkeypatch) -> None:
    out = run(monkeypatch, _one_date_cell("2957003", True), f'{NOHDR_A}{{0}}[Data]{{0}}[Column1]')
    assert out.startswith("V:datetime:9999-12-31"), out


# ---- 3. whitespace-only values are text "" (no t, and t="b")

def _raw_sheet(cells_xml: str) -> bytes:
    body = f'<sheetData><row r="1">{cells_xml}</row></sheetData>'
    return make_xlsx([("S", body)])


def test_whitespace_only_values_are_empty_text(monkeypatch) -> None:
    data = _raw_sheet('<c r="A1" t="b"><v> </v></c><c r="B1"><v> </v></c><c r="C1"><v>  </v></c>')
    out = run(monkeypatch, data, f'Table.ToRows({NOHDR_A}{{0}}[Data])')
    assert out == 'V:list:[list:[text:"",text:"",text:""]]', out


# ---- 4. header collision: a name is an error when either side of a clash is generated (left to right)

def _header_book(headers: list) -> bytes:
    cells_row = [cell(f"{chr(65 + i)}1", h) for i, h in enumerate(headers) if h is not None]
    data_row = [cell(f"{chr(65 + i)}2", 1) for i in range(len(headers))]
    return make_xlsx([("S", sheet_data({1: cells_row, 2: data_row}))])


@pytest.mark.parametrize("headers,clash", [
    ([None, "Column3", None, "Column1"], "Column3"),  # measured: Power BI names Column3, not Column1
    (["Column2", None], "Column2"),
    ([None, "Column1"], "Column1"),
    (["Column3", None, None], "Column3"),
    (["x", None, "Column2"], "Column2"),
    ([None, None, "Column2"], "Column2"),
])
def test_header_collision_names_the_later_field(monkeypatch, headers, clash) -> None:
    out = run(monkeypatch, _header_book(headers), f'Table.ColumnNames({WB}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == f"ERR:Expression.Error: The field '{clash}' already exists in the record.", out


def test_two_literal_duplicates_are_renamed_not_refused(monkeypatch) -> None:
    out = run(monkeypatch, _header_book(["Column2", "Column2"]),
              f'Table.ColumnNames({WB}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert "already exists" not in out, out


# ---- 5. empty rows count in the cell budget (a sheet may not declare more than MAX_CELLS rows and cells)

def _rows_book(empty_rows: int, cells: int) -> bytes:
    body = "".join(f'<row r="{r}"/>' for r in range(1, empty_rows + 1))
    body += "".join(f'<row r="{empty_rows + i + 1}"><c r="A{empty_rows + i + 1}"><v>1</v></c></row>' for i in range(cells))
    return make_xlsx([("S", f"<sheetData>{body}</sheetData>")])


def test_empty_rows_count_in_the_budget(monkeypatch) -> None:
    monkeypatch.setattr(X, "MAX_CELLS", 50)
    out = run(monkeypatch, _rows_book(60, 0), f'Table.RowCount({NOHDR_A}{{0}}[Data])')
    assert out == "ERR:Expression.Error: The Excel source exceeds the 50-cell limit.", out


def test_empty_rows_and_cells_together_within_the_budget(monkeypatch) -> None:
    monkeypatch.setattr(X, "MAX_CELLS", 50)
    out = run(monkeypatch, _rows_book(30, 20), f'Table.RowCount({NOHDR_A}{{0}}[Data])')
    assert out == "V:number:50", out


# ---- 6. DateTime sources: the conversions measured in the saved answers; every other pair is the engine gap

def test_datetime_to_text_and_number_measured_shapes() -> None:
    ticks = V.date_ticks(dt.date(2024, 3, 5)) + 13 * V.TICKS_PER_HOUR
    assert C.convert_cell(V.DateTime(ticks), "Text.Type").value == "3/5/2024 1:00:00 PM"
    assert C.convert_cell(V.DateTime(ticks), "Number.Type").value == 45356.541666666664
    assert C.convert_cell(V.DateTime(ticks), "Date.Type").value.isoformat() == "2024-03-05"


@pytest.mark.parametrize("type_name", ["Duration.Type", "Time.Type", "Logical.Type", "Int64.Type"])
def test_datetime_to_other_types_is_the_engine_gap(type_name) -> None:
    with pytest.raises(V.MError) as info:
        C.convert_cell(V.DateTime(V.date_ticks(dt.date(2024, 3, 5))), type_name)
    assert "is not supported by this engine yet" in str(info.value), str(info.value)


def test_datetime_with_fraction_of_a_second_as_text_is_the_engine_gap() -> None:
    with pytest.raises(V.MError) as info:
        C.convert_cell(V.DateTime(V.date_ticks(dt.date(2024, 3, 5)) + 1), "Text.Type")
    assert "is not supported by this engine yet" in str(info.value), str(info.value)
