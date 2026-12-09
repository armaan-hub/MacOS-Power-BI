"""FIX20 (CORP11): Excel Table (ListObject) body rows after the last sheet row that has a <row> element with a cell are
dropped. Power BI answers (measured 2026-12-09 on synthetic workbooks): U1 1 row, U2 1 row, U3 3 rows, U4 0 rows,
U6 2 rows, T1 3 rows, T2 2 rows, T6 4 rows, T8 4 rows, tblEmpty 0 rows. Workbooks are built with openpyxl in tmp_path.
"""
from __future__ import annotations

import pytest

openpyxl = pytest.importorskip("openpyxl")
from openpyxl.styles import PatternFill  # noqa: E402
from openpyxl.worksheet.table import Table as XlTable  # noqa: E402

from analytics_studio.m_engine import stdlib  # noqa: E402
from analytics_studio.m_engine import values as V  # noqa: E402
from analytics_studio.m_engine.evaluator import evaluate_to_text  # noqa: E402


def _file_contents(data: bytes):
    return stdlib._native((("path", False),), lambda p: V.Binary(data))


def _run(monkeypatch, data: bytes, expr: str) -> str:
    monkeypatch.setitem(stdlib.GLOBALS, "File.Contents", _file_contents(data))
    return evaluate_to_text(expr)


def _save(wb, tmp_path) -> bytes:
    path = tmp_path / "book.xlsx"
    wb.save(path)
    return path.read_bytes()


def _table(ws, name: str, ref: str) -> None:
    t = XlTable(displayName=name, ref=ref)
    ws.add_table(t)


def _rows_expr(item: str) -> str:
    return f'Table.ToRows(Excel.Workbook(File.Contents("x"), null, true){{[Item="{item}",Kind="Table"]}}[Data])'


def _count_expr(item: str) -> str:
    return f'Table.RowCount(Excel.Workbook(File.Contents("x"), null, true){{[Item="{item}",Kind="Table"]}}[Data])'


def _shape(monkeypatch, data: bytes, item: str) -> str:
    return _run(monkeypatch, data, _rows_expr(item))


FILL = PatternFill("solid", fgColor="FFFF00")


def test_table_with_one_blank_body_row_has_no_rows(monkeypatch, tmp_path) -> None:
    # tblEmpty: header plus one blank body row, A1:B2, nothing else on the sheet: Power BI 0 rows
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    _table(ws, "tblEmpty", "A1:B2")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("tblEmpty")) == "V:number:0"


def test_u1_rows_after_last_row_element_are_dropped(monkeypatch, tmp_path) -> None:
    # U1: A1:B4, data row 2 = (1,"x"), rows 3 and 4 have no cells, a far cell D20: 1 row
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["A2"], ws["B2"] = 1, "x"
    ws["D20"] = "far"
    _table(ws, "T", "A1:B4")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:1"


def test_u2_without_far_cell_has_one_row(monkeypatch, tmp_path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["A2"], ws["B2"] = 1, "x"
    _table(ws, "T", "A1:B4")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:1"


def test_u3_formatted_empty_rows_are_kept_as_nulls(monkeypatch, tmp_path) -> None:
    # U3: rows 3 and 4 hold formatted-empty cells (a fill, no value) in A and B: 3 rows
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["A2"], ws["B2"] = 1, "x"
    for ref in ("A3", "B3", "A4", "B4"):
        ws[ref].fill = FILL
    _table(ws, "T", "A1:B4")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:3"
    assert _shape(monkeypatch, data, "T").count("null") == 4


def test_u4_header_and_blank_row_with_far_cell_has_no_rows(monkeypatch, tmp_path) -> None:
    # U4: A1:B2 (header plus one body row with no cells), a cell E5 elsewhere: 0 rows
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["E5"] = "far"
    _table(ws, "T", "A1:B2")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:0"


def test_u6_rows_after_last_cell_row_are_dropped(monkeypatch, tmp_path) -> None:
    # U6: A1:B5, data rows 2 and 3 = (1,"x"),(2,"y"), rows 4 and 5 have no cells, a cell E8 elsewhere: 2 rows
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["A2"], ws["B2"] = 1, "x"
    ws["A3"], ws["B3"] = 2, "y"
    ws["E8"] = "far"
    _table(ws, "T", "A1:B5")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:2"


def test_t6_middle_blank_rows_kept_trailing_blank_dropped(monkeypatch, tmp_path) -> None:
    # T6: table over rows 2-6 (header row 1): (1,x), blank, blank, (5,e), blank with no row element: 4 rows
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["A2"], ws["B2"] = 1, "x"
    ws["A5"], ws["B5"] = 5, "e"
    _table(ws, "T", "A1:B6")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:4"
    text = _shape(monkeypatch, data, "T")
    assert text.count("null") == 4 and '"e"' in text


def test_t8_trailing_blank_rows_with_row_elements_are_kept(monkeypatch, tmp_path) -> None:
    # T8: three trailing blank body rows whose row elements exist because a second table has cells there: 4 rows
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["A2"], ws["B2"] = 1, "x"
    ws["D1"], ws["E1"] = "k", "v"
    for r in range(2, 6):
        ws[f"D{r}"], ws[f"E{r}"] = r, f"v{r}"
    _table(ws, "T", "A1:B5")
    _table(ws, "U", "D1:E5")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:4"


def test_t1_empty_string_cells_are_kept(monkeypatch, tmp_path) -> None:
    # T1: body (1,"x"), (None), ("","") where the empty-string cells are written: 3 rows
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["A2"], ws["B2"] = 1, "x"
    ws["A4"], ws["B4"] = "", ""
    _table(ws, "T", "A1:B4")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:3"


def test_t2_space_cells_are_text(monkeypatch, tmp_path) -> None:
    # T2: body (1,"x"), (" "," "): 2 rows, the second is [" "," "]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["A2"], ws["B2"] = 1, "x"
    ws["A3"], ws["B3"] = " ", " "
    _table(ws, "T", "A1:B3")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:2"
    assert _shape(monkeypatch, data, "T").count('" "') == 2


def test_normal_table_with_data_is_unchanged(monkeypatch, tmp_path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "a", "b"
    ws["A2"], ws["B2"] = 1, "x"
    ws["A3"], ws["B3"] = 2, "y"
    _table(ws, "T", "A1:B3")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("T")) == "V:number:2"


def test_table_rowcount_over_every_table_item(monkeypatch, tmp_path) -> None:
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "E"
    ws1["A1"], ws1["B1"] = "a", "b"
    _table(ws1, "tblEmpty", "A1:B2")
    ws2 = wb.create_sheet("U")
    ws2["A1"], ws2["B1"] = "a", "b"
    ws2["A2"], ws2["B2"] = 1, "x"
    ws2["D20"] = "far"
    _table(ws2, "tblU1", "A1:B4")
    ws3 = wb.create_sheet("N")
    ws3["A1"], ws3["B1"] = "a", "b"
    ws3["A2"], ws3["B2"] = 1, "x"
    ws3["A3"], ws3["B3"] = 2, "y"
    _table(ws3, "tblN", "A1:B3")
    data = _save(wb, tmp_path)
    assert _run(monkeypatch, data, _count_expr("tblEmpty")) == "V:number:0"
    assert _run(monkeypatch, data, _count_expr("tblU1")) == "V:number:1"
    assert _run(monkeypatch, data, _count_expr("tblN")) == "V:number:2"
